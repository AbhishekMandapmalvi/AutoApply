"""The one resume the owner uploaded, attached to every application (SAD-TASK-032, #239).

The file is kept byte for byte and under its own name, because that is what employers
receive. Nothing here writes, shortens or changes a resume, and no model is called.
"""

from __future__ import annotations

import hashlib
import io
import logging
import os
import re
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from core.i18n import t

logger = logging.getLogger(__name__)

ALLOWED_SUFFIXES = (".pdf", ".docx")
MAX_BYTES = 5 * 1024 * 1024
MAX_STEM = 100
FOLDER = "resumes"
# Characters no Windows, macOS or Linux file name may hold, and control characters.
_NOT_IN_A_NAME = re.compile(r'[<>:"/\\|?*\x00-\x1f\x7f]')
_DEVICE_NAME = re.compile(r"(con|prn|aux|nul|com\d|lpt\d)(\..*)?", re.IGNORECASE)


class ResumeError(Exception):
    code = "resume_invalid"


class ResumeNotSet(ResumeError):
    code = "resume_not_set"


class UploadRefused(Exception):
    """code: resume_type | resume_empty | resume_too_large | resume_unreadable"""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def clean_name(name: str) -> str:
    """The uploaded file's own name, without folders or characters a disk refuses."""
    path = Path(name.replace("\\", "/").rsplit("/", 1)[-1])
    stem = _NOT_IN_A_NAME.sub("", path.stem).strip(" .")[:MAX_STEM].strip(" .")
    if not stem or _DEVICE_NAME.fullmatch(stem):
        stem = f"resume {stem}".strip()
    return stem + path.suffix.lower()


def check_upload(name: str, data: bytes) -> None:
    """UploadRefused unless `data` is a PDF or DOCX that opens."""
    suffix = Path(name).suffix.lower()
    if suffix not in ALLOWED_SUFFIXES:
        raise UploadRefused("resume_type")
    if not data:
        raise UploadRefused("resume_empty")
    if len(data) > MAX_BYTES:
        raise UploadRefused("resume_too_large")
    try:
        opens = _pdf_opens(data) if suffix == ".pdf" else _docx_opens(data)
    except Exception as e:      # the libraries raise many types on damaged files
        logger.info("An uploaded resume could not be opened: %s", type(e).__name__)
        opens = False
    if not opens:
        raise UploadRefused("resume_unreadable")


def _pdf_opens(data: bytes) -> bool:
    from pypdf import PdfReader

    if b"%PDF-" not in data[:1024]:
        return False
    reader = PdfReader(io.BytesIO(data))
    # An empty password opens a file that only restricts editing or printing.
    if reader.is_encrypted and not reader.decrypt(""):
        return False
    return len(reader.pages) > 0


def _docx_opens(data: bytes) -> bool:
    from docx import Document

    Document(io.BytesIO(data))
    return True


def read_text(path: Path) -> str:
    """The words of a resume, only to compare them with a job. Empty if none can be read."""
    try:
        if path.suffix.lower() == ".pdf":
            from pypdf import PdfReader

            reader = PdfReader(path)
            if reader.is_encrypted:
                reader.decrypt("")
            return "\n".join(page.extract_text() or "" for page in reader.pages)
        from docx import Document

        document = Document(str(path))
        cells = (cell.text for table in document.tables for row in table.rows for cell in row.cells)
        return "\n".join([*(p.text for p in document.paragraphs), *cells])
    except Exception as e:      # the libraries raise many types on damaged files
        logger.info("The text of the resume could not be read: %s", type(e).__name__)
        return ""


def save_upload(data_dir: Path, name: str, data: bytes) -> Path:
    """Check and keep the file. Each different file has its own folder, so the resume an
    earlier application was sent with is never overwritten. UploadRefused, OSError."""
    check_upload(name, data)
    folder = data_dir / FOLDER / hashlib.sha256(data).hexdigest()[:16]
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / clean_name(name)
    partial = target.with_name(target.name + ".part")
    partial.write_bytes(data)
    os.replace(partial, target)
    return target


class ResumeFile:
    def __init__(self, config_loader: Callable[[], Any]) -> None:
        self.config_loader = config_loader

    def path(self) -> Path:
        """config.profile.fallback_resume_path, validated. ResumeNotSet, ResumeError."""
        config = self.config_loader()
        configured = config.profile.fallback_resume_path if config else None
        if not configured:
            raise ResumeNotSet(t(f"common.errors.{ResumeNotSet.code}"))

        path = Path(configured)
        if path.suffix.lower() not in ALLOWED_SUFFIXES:
            raise self._invalid("type not allowed")
        try:
            if not path.is_file():
                raise self._invalid("file missing")
            size = path.stat().st_size
        except OSError as e:
            raise self._invalid(f"file unreadable ({type(e).__name__})") from e
        if size == 0:
            raise self._invalid("file empty")
        if size > MAX_BYTES:
            raise self._invalid("file too large")
        return path

    def available(self) -> bool:
        """True when path() would succeed."""
        try:
            self.path()
        except ResumeError as e:
            logger.debug("No usable resume: %s", e.code)
            return False
        return True

    def describe(self) -> dict:
        """What the resume screen shows. ResumeNotSet, ResumeError."""
        path = self.path()
        stat = path.stat()
        added = datetime.fromtimestamp(stat.st_mtime, UTC)
        return {
            "name": path.name,
            "size": stat.st_size,
            "added_at": added.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "can_preview": path.suffix.lower() == ".pdf",
        }

    @staticmethod
    def _invalid(reason: str) -> ResumeError:
        logger.warning("The resume cannot be used: %s", reason)
        return ResumeError(t(f"common.errors.{ResumeError.code}"))
