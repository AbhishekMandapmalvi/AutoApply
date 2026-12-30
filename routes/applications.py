"""Application CRUD, export, cover letter, resume, and job description routes.

Implements: FR-007 (application CRUD), FR-008 (CSV export), FR-065 (application detail),
TASK-032 #145 (applications recorded by hand).
"""

from __future__ import annotations

import csv
import io
import logging
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

from flask import Blueprint, jsonify, request, send_file

import app_state
from config.settings import get_data_dir
from core.i18n import t
from db.applications_store import MANUAL_STATUSES, AlreadyApplied
from db.connection import connect
from db.errors import NotFound
from routes.common import api_error, json_body, services
from routes.resume import MIME_TYPES

logger = logging.getLogger(__name__)

applications_bp = Blueprint("applications", __name__)

# Longest accepted value of each free-text field (SAD 12).
MAX_LENGTHS = {"job_title": 200, "company": 200, "location": 200, "platform": 200,
               "apply_url": 2000, "notes": 10_000}
# A spreadsheet reads a cell starting with one of these as a formula.
FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def _is_safe_path(file_path: str | Path) -> bool:
    """Verify file_path is within the autoapply data directory (no traversal)."""
    try:
        resolved = Path(file_path).resolve()
        allowed = get_data_dir().resolve()
        return resolved.is_relative_to(allowed) and resolved.exists()
    except (ValueError, OSError):
        return False


def _get_db():
    """Return the database instance or abort 503 if not initialized."""
    db = app_state.db
    if db is None:
        from flask import abort
        abort(503, description="Database not initialized")
    return db


# ---------------------------------------------------------------------------
# Applications
# ---------------------------------------------------------------------------

@applications_bp.route("/api/applications", methods=["GET"])
def get_applications():
    status = request.args.get("status")
    platform_filter = request.args.get("platform")
    search = request.args.get("search")
    limit = request.args.get("limit", 50, type=int)
    offset = request.args.get("offset", 0, type=int)
    applications = _get_db().get_all_applications(
        status=status,
        platform=platform_filter,
        search=search,
        limit=limit,
        offset=offset,
        this_week=request.args.get("period") == "week",
    )
    return jsonify([a.model_dump() for a in applications])


def _valid_url(url: str) -> bool:
    try:
        parts = urlsplit(url)
        return (parts.scheme in ("http", "https") and bool(parts.hostname)
                and parts.username is None and not any(c.isspace() for c in url))
    except ValueError:
        return False


def _utc_timestamp(value: object) -> str | None:
    """ISO date or date-time as 'YYYY-MM-DDTHH:MM:SSZ'; None if it is neither."""
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.strip())
        if len(value.strip()) == 10:  # a bare date: noon keeps the day in any time zone
            parsed = parsed.replace(hour=12)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=UTC)
        return parsed.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (ValueError, OverflowError):
        return None


def _text_fields(data: dict) -> dict[str, str] | None:
    """The free-text fields, stripped ('' when absent); None if one is unusable."""
    fields = {}
    for name, limit in MAX_LENGTHS.items():
        value = data.get(name)
        if value is None:
            value = ""
        if not isinstance(value, str) or len(value) > limit:
            return None
        fields[name] = value.strip()
    return fields


def _mark_posting_applied(posting_id: int) -> None:
    svc = services()
    try:
        posting = svc.postings.set_decision(posting_id, "applied")
    except NotFound:
        logger.info("Posting %d is gone; decision not recorded", posting_id)
        return
    svc.bus.publish("postings_updated", {
        "company_id": posting.company_id, "new": 0, "updated": 1, "closed": 0})


@applications_bp.route("/api/applications", methods=["POST"])
def create_application():
    """Record a hand-entered application, from a posting or free-form."""
    data = json_body()
    if data is None:
        return api_error("request_body_json", 400)
    db = _get_db()

    status = data.get("status", "applied")
    if status not in MANUAL_STATUSES:
        return api_error("invalid_status", 400)
    applied_at = None
    if data.get("applied_at") not in (None, ""):
        applied_at = _utc_timestamp(data["applied_at"])
        if applied_at is None:
            return api_error("invalid_date", 400)
    fields = _text_fields(data)
    if fields is None:
        return api_error("invalid_value", 400)
    entry: dict = {"status": status, "applied_at": applied_at,
                   "notes": fields["notes"] or None}

    posting_id = data.get("posting_id")
    if posting_id is None:
        if not fields["job_title"] or not fields["company"]:
            return api_error("missing_fields", 400)
        if fields["apply_url"] and not _valid_url(fields["apply_url"]):
            return api_error("invalid_url", 400)
        entry.update(
            job_title=fields["job_title"], company=fields["company"],
            apply_url=fields["apply_url"], location=fields["location"] or None,
            platform=fields["platform"] or "manual",
        )
    else:
        # bool is an int in Python; the upper bound is SQLite's largest id.
        if type(posting_id) is not int or not 0 < posting_id < 2**63:
            return api_error("posting_not_found", 404)
        try:
            posting = services().postings.get(posting_id)
        except NotFound:
            return api_error("posting_not_found", 404)
        record = posting.record
        entry.update(
            job_title=record.title, company=posting.company_name,
            apply_url=record.apply_url, location=record.location or None,
            platform=str(record.platform), external_id=record.posting_id,
            posting_id=posting.id, match_score=posting.score,
        )

    try:
        app_id = services().applications.create_manual(**entry)
    except AlreadyApplied:
        return api_error("already_applied", 409)
    if posting_id is not None and status == "applied":
        _mark_posting_applied(posting_id)
    return jsonify(db.get_application(app_id).model_dump()), 201


@applications_bp.route("/api/applications/<int:app_id>", methods=["GET"])
def get_application_detail(app_id: int):
    application = _get_db().get_application(app_id)
    if not application:
        return jsonify({"error": t("errors.application_not_found")}), 404
    return jsonify(application.model_dump())


@applications_bp.route("/api/applications/<int:app_id>/events", methods=["GET"])
def get_application_events(app_id: int):
    application = _get_db().get_application(app_id)
    if not application:
        return jsonify({"error": t("errors.application_not_found")}), 404
    events = _get_db().get_feed_events_for_job(application.job_title, application.company)
    return jsonify([e.model_dump() for e in events])


def _csv_cell(value: object) -> object:
    """Company names, titles and notes come from outside: keep them as text."""
    if isinstance(value, str) and value.startswith(FORMULA_PREFIXES):
        return "'" + value
    return value


@applications_bp.route("/api/applications/export", methods=["GET"])
def export_applications():
    with connect(_get_db().db_path) as conn:
        rows = conn.execute("SELECT * FROM applications ORDER BY applied_at DESC").fetchall()
    out = io.StringIO(newline="")
    if rows:
        writer = csv.writer(out)
        writer.writerow(rows[0].keys())
        writer.writerows([_csv_cell(value) for value in row] for row in rows)

    return send_file(
        io.BytesIO(out.getvalue().encode("utf-8")),
        mimetype="text/csv",
        as_attachment=True,
        download_name=f"applications_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv",
    )


@applications_bp.route("/api/applications/<int:app_id>", methods=["PATCH"])
def update_application(app_id: int):
    data = request.get_json()
    if not data or not isinstance(data, dict):
        return jsonify({"error": t("errors.request_body_required")}), 400
    application = _get_db().get_application(app_id)
    if not application:
        return jsonify({"error": t("errors.application_not_found")}), 404
    status = data.get("status", application.status)
    if not isinstance(status, str) or status not in app_state.VALID_APP_STATUSES:
        return jsonify({"error": t("errors.invalid_status", valid_statuses=", ".join(sorted(app_state.VALID_APP_STATUSES)))}), 400
    notes = data.get("notes", application.notes)
    if "notes" in data and notes is not None and (
            not isinstance(notes, str) or len(notes) > MAX_LENGTHS["notes"]):
        return api_error("invalid_value", 400)
    try:
        if status == "applied" and application.status != "applied":
            # The owner is stating they applied: that statement is stored as evidence.
            services().applications.set_status(app_id, status, notes)
            if application.posting_id is not None:
                _mark_posting_applied(application.posting_id)
        else:
            _get_db().update_status(app_id, status=status, notes=notes)
    except (AlreadyApplied, sqlite3.IntegrityError) as e:
        logger.info("Status change refused for application %d: %s", app_id, e)
        return api_error("already_applied", 409)
    return jsonify({"success": True})


@applications_bp.route("/api/applications/<int:app_id>/cover_letter", methods=["GET"])
def get_cover_letter(app_id: int):
    application = _get_db().get_application(app_id)
    if not application:
        return jsonify({"error": t("errors.application_not_found")}), 404
    return jsonify({
        "cover_letter_text": application.cover_letter_text,
        "file_path": application.cover_letter_path,
    })


@applications_bp.route("/api/applications/<int:app_id>/resume", methods=["GET"])
def get_resume(app_id: int):
    application = _get_db().get_application(app_id)
    if not application:
        return jsonify({"error": t("errors.application_not_found")}), 404
    resume_path = application.resume_path
    if not resume_path or not _is_safe_path(resume_path):
        return jsonify({"error": t("errors.resume_not_found")}), 404
    path = Path(resume_path)
    return send_file(path, mimetype=MIME_TYPES.get(path.suffix.lower()),
                     download_name=path.name)


@applications_bp.route("/api/applications/<int:app_id>/description", methods=["GET"])
def get_job_description(app_id: int):
    application = _get_db().get_application(app_id)
    if not application:
        return jsonify({"error": t("errors.application_not_found")}), 404
    desc_path = application.description_path
    if not desc_path or not _is_safe_path(desc_path):
        return jsonify({"error": t("errors.description_not_found")}), 404
    response = send_file(desc_path, mimetype="text/html")
    # The saved page comes from outside: never run it as part of the app.
    response.headers["Content-Security-Policy"] = "sandbox"
    return response
