"""The dashboard's numbers, all from one request (#206).

Each number is counted the same way as the screen it links to counts it.
Handlers only read the local database and the settings file.
"""

from __future__ import annotations

from flask import Blueprint, jsonify

import app_state
from applyflow.models import ItemState
from routes.common import services

dashboard_bp = Blueprint("dashboard", __name__)


def _next_step(svc, waiting: int) -> str | None:
    """What a new owner should do next, or None."""
    if not svc.watchlist.list_all():
        return "add_company"
    if not svc.resume.available():
        return "add_resume"
    return "answer_questions" if waiting else None


@dashboard_bp.route("/api/dashboard", methods=["GET"])
def dashboard():
    svc = services()
    _, new = svc.postings.list_page(state="new", decision="none", matching=True, fits=True,
                                   limit=0)
    questions = len(svc.coverage_store.open_gaps())
    legal = len(svc.legal.list_needed("pending"))
    queue = svc.queue_store.counts()
    # Applications held by a company's limit have their own section on the queue screen.
    limits = svc.queue.limits
    held = svc.queue_store.prepared_ids() & set(limits.holds()) if limits else set()
    return jsonify({
        "new_postings": new,
        "questions": questions,
        "legal_texts": legal,
        "ready": queue[ItemState.PREPARED.value] - len(held),
        "needs_signin": queue[ItemState.NEEDS_SIGNIN.value],
        "applied_week": app_state.db.count_applications_this_week() if app_state.db else 0,
        "next_step": _next_step(svc, questions + legal),
    })
