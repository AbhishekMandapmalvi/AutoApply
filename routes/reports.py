"""Read-only reports. Endpoints: SAD-TASK-032 6.2."""

from __future__ import annotations

from flask import Blueprint, jsonify

from routes.common import services

reports_bp = Blueprint("reports", __name__)

_NO_PLATFORM = "other"
_COUNTED_STATUSES = ("supported", "not_yet_supported")


@reports_bp.route("/api/reports/platform-split", methods=["GET"])
def platform_split():
    """Watched companies per platform, by support status and sign-in need.

    Companies still being checked, or not monitored because of site rules, are in
    the totals and counts but in neither status column.
    """
    rows: dict[str, dict] = {}
    totals = {"total": 0, "supported": 0, "not_yet_supported": 0, "needs_sign_in": 0}
    for company in services().watchlist.list_all():
        name = str(company.platform) if company.platform else _NO_PLATFORM
        row = rows.setdefault(name, {
            "platform": name, "count": 0, "supported": 0,
            "not_yet_supported": 0, "needs_sign_in": 0,
        })
        row["count"] += 1
        totals["total"] += 1
        for key, counted in (
            (company.status, company.status in _COUNTED_STATUSES),
            ("needs_sign_in", company.needs_sign_in),
        ):
            if counted:
                row[key] += 1
                totals[key] += 1
    # Largest platform first, "other" always last.
    platforms = sorted(
        rows.values(),
        key=lambda r: (r["platform"] == _NO_PLATFORM, -r["count"], r["platform"]),
    )
    return jsonify({**totals, "platforms": platforms})
