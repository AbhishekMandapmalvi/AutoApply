"""answers/resume_file.py: the one resume attached to every application (#155)."""

from __future__ import annotations

import io
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from flask import Flask

import routes.config
from answers.resume_file import MAX_BYTES, ResumeError, ResumeFile, ResumeNotSet
from config import settings
from core.i18n import get_locale, set_locale, t

ROOT = Path(__file__).resolve().parent.parent


def _resume(configured: object) -> ResumeFile:
    value = None if configured is None else str(configured)
    config = SimpleNamespace(profile=SimpleNamespace(fallback_resume_path=value))
    return ResumeFile(lambda: config)


def _file(tmp_path: Path, name: str, size: int = 10) -> Path:
    path = tmp_path / name
    path.write_bytes(b"x" * size)
    return path


@pytest.mark.parametrize("name", ["cv.pdf", "cv.docx", "CV.PDF"])
def test_valid_file_is_returned(tmp_path, name):
    path = _file(tmp_path, name)
    assert _resume(path).path() == path
    assert _resume(path).available() is True


def test_size_limit_is_inclusive(tmp_path):
    path = _file(tmp_path, "cv.pdf", MAX_BYTES)
    assert _resume(path).path() == path


@pytest.mark.parametrize("loader", [lambda: None, _resume(None).config_loader,
                                    _resume("").config_loader])
def test_not_set(loader):
    resume = ResumeFile(loader)
    with pytest.raises(ResumeNotSet) as err:
        resume.path()
    assert err.value.code == "resume_not_set"
    assert str(err.value) == t("common.errors.resume_not_set") != "common.errors.resume_not_set"
    assert resume.available() is False


@pytest.mark.parametrize("name,size", [("cv.txt", 10), ("cv", 10), ("cv.pdf", 0),
                                       ("cv.pdf", MAX_BYTES + 1)])
def test_invalid_file(tmp_path, name, size):
    resume = _resume(_file(tmp_path, name, size))
    with pytest.raises(ResumeError) as err:
        resume.path()
    assert err.value.code == "resume_invalid"
    assert not isinstance(err.value, ResumeNotSet)
    assert str(err.value) == t("common.errors.resume_invalid") != "common.errors.resume_invalid"
    assert resume.available() is False


def test_missing_file_and_directory_are_invalid(tmp_path):
    (tmp_path / "dir.pdf").mkdir()
    for path in (tmp_path / "gone.pdf", tmp_path / "dir.pdf"):
        with pytest.raises(ResumeError):
            _resume(path).path()


def test_unreadable_file_is_invalid(tmp_path, monkeypatch):
    path = _file(tmp_path, "cv.pdf")

    def deny(self):
        raise PermissionError("denied")

    monkeypatch.setattr(Path, "is_file", deny)
    with pytest.raises(ResumeError):
        _resume(path).path()


def test_error_is_translated(tmp_path):
    previous = get_locale()
    set_locale("es")
    try:
        with pytest.raises(ResumeNotSet, match="Elige primero"):
            _resume(None).path()
    finally:
        set_locale(previous)


@pytest.fixture
def upload_client(tmp_path, monkeypatch):
    """The real default-resume upload route, writing to a temporary data directory."""
    monkeypatch.setattr(settings, "get_data_dir", lambda: tmp_path)
    monkeypatch.setattr(routes.config, "get_data_dir", lambda: tmp_path)
    monkeypatch.setattr(settings, "_check_keyring", lambda: False)
    settings.save_config(settings.AppConfig(
        profile={"first_name": "A", "last_name": "B", "email": "a@example.com",
                 "phone": "0", "city": "C", "state": "S", "bio": "bio"},
        search_criteria={"job_titles": ["x"], "locations": ["y"]},
    ))
    app = Flask(__name__)
    app.register_blueprint(routes.config.config_bp)
    return app.test_client()


def test_finds_the_file_saved_by_the_default_resume_upload(upload_client, tmp_path):
    resume = ResumeFile(settings.load_config)
    assert resume.available() is False

    for name in ("first.pdf", "second.docx"):
        response = upload_client.post(
            "/api/config/default-resume",
            data={"file": (io.BytesIO(b"content"), name)},
        )
        assert response.status_code == 200
        assert resume.path() == tmp_path / f"default_resume{Path(name).suffix}"

    upload_client.delete("/api/config/default-resume")
    with pytest.raises(ResumeNotSet):
        resume.path()


def test_setup_wizard_uploads_to_the_default_resume_route():
    source = (ROOT / "static" / "js" / "wizard.js").read_text(encoding="utf-8")
    posted = re.findall(r"fetch\('([^']+)', \{ method: 'POST', body: fd \}\)", source)
    assert posted == ["/api/config/default-resume"]
