"""The one resume attached to every application (#239)."""

from __future__ import annotations

import logging
from pathlib import Path

from flask import Blueprint, jsonify, request, send_file

from answers.resume_file import ResumeError, ResumeNotSet, UploadRefused, save_upload
from config.settings import get_data_dir, load_config, save_config
from routes.common import api_error, services

logger = logging.getLogger(__name__)

resume_bp = Blueprint("resume", __name__)

MIME_TYPES = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}


@resume_bp.errorhandler(UploadRefused)
def _refused(error: UploadRefused):
    return api_error(error.code, 400)


def _current():
    """`problem` is set when a resume was chosen but its file cannot be used."""
    try:
        return jsonify({"resume": services().resume.describe(), "problem": None})
    except ResumeNotSet:
        return jsonify({"resume": None, "problem": None})
    except (ResumeError, OSError) as e:
        logger.info("The resume cannot be shown: %s", type(e).__name__)
        return jsonify({"resume": None, "problem": ResumeError.code})


def _choose(path: Path | None) -> bool:
    """Save the choice and drop the file it replaces. False before the setup is done."""
    config = load_config()
    if config is None:
        return False
    previous = config.profile.fallback_resume_path
    config.profile.fallback_resume_path = str(path) if path else None
    save_config(config)
    if previous and (path is None or Path(previous) != path):
        _drop(Path(previous))
    # Questions that ask for a resume are answered, or open again.
    services().bus.publish("answers_changed", {})
    return True


def _drop(path: Path) -> None:
    """Delete a resume no longer used, unless an application was sent with it, a form is
    open that may still read it, or it is the owner's own file outside the data folder."""
    svc = services()
    try:
        if (not path.resolve().is_relative_to(get_data_dir().resolve())
                or svc.applications.uses_resume(str(path)) or svc.queue_store.active()):
            return
        path.unlink(missing_ok=True)
    except OSError as e:
        logger.warning("An unused resume was not deleted: %s", type(e).__name__)


@resume_bp.route("/api/resume", methods=["GET"])
def get_resume():
    return _current()


@resume_bp.route("/api/resume", methods=["POST"])
def upload_resume():
    file = request.files.get("file")
    if file is None or not file.filename:
        return api_error("resume_empty", 400)
    if load_config() is None:
        return api_error("config_not_found", 409)
    try:
        path = save_upload(get_data_dir(), file.filename, file.read())
    except OSError as e:
        logger.error("The resume was not saved: %s", type(e).__name__)
        return api_error("resume_not_saved", 500)
    _choose(path)
    logger.info("A new resume was saved")
    return _current()


@resume_bp.route("/api/resume", methods=["DELETE"])
def remove_resume():
    _choose(None)
    return _current()


@resume_bp.route("/api/resume/file", methods=["GET"])
def resume_file():
    """The very bytes that are attached to applications."""
    try:
        path = services().resume.path()
    except ResumeError as e:
        return api_error(e.code, 404)
    return send_file(path, mimetype=MIME_TYPES[path.suffix.lower()],
                     download_name=path.name, max_age=0)
