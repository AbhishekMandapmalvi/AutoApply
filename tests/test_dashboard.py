"""The dashboard's numbers (#206)."""

# ruff: noqa: F401, F811  (file-level: imported fixtures are used as parameters)
from __future__ import annotations

from types import SimpleNamespace

import pytest
from flask import Flask

from applyflow.models import ItemState, NewQueueItem
from db.connection import connect
from db.database import Database
from db.postings_store import PostingsStore
from db.queue_store import QueueStore
from monitor.models import FeedResult, Platform, PostingRecord, ScoreResult
from routes.dashboard import dashboard_bp
from tests.ui_harness import emit, open_ui, show_screen, ui_browser, ui_page

AT = "2026-01-01T00:00:00Z"


def record(pid: str, published: str | None = None) -> PostingRecord:
    return PostingRecord(
        platform=Platform.LEVER, board_id="acme", posting_id=pid, title=f"Role {pid}",
        url=f"https://example.com/{pid}", apply_url=f"https://example.com/{pid}/apply",
        published_at=published,
    )


@pytest.fixture
def env(tmp_path):
    path = tmp_path / "t.db"
    Database(path)
    with connect(path) as conn:
        company = conn.execute(
            "INSERT INTO watched_companies (name, status, created_at, updated_at)"
            " VALUES ('Acme', 'supported', ?, ?)", (AT, AT)).lastrowid
    store = PostingsStore(path)

    def poll(at, *records):
        store.apply_poll(company, FeedResult(postings=records),
                         {r.posting_id: ScoreResult(90, True) for r in records}, at)

    return SimpleNamespace(path=path, company=company, store=store, poll=poll)


def queue_up(env, queue):
    for posting in env.store.list_page()[0]:
        queue.enqueue(NewQueueItem(
            posting_id=posting.id, company_id=env.company, platform="lever",
            board_id="acme", external_id=posting.record.posting_id, company="Acme",
            title=posting.record.title, apply_url=posting.record.apply_url))
    return {i.external_id: i for i in queue.list_items()}


@pytest.fixture
def app_db(tmp_path, env):
    return Database(env.path)


def test_applied_this_week_counts_what_the_filtered_list_shows(env, app_db):
    def add(external_id, status, age_days):
        app_db.save_application(
            external_id=external_id, platform="lever", job_title="Role", company="Acme",
            location="", salary=None, apply_url="https://example.com", match_score=1,
            resume_path=None, cover_letter_path=None, cover_letter_text=None,
            status=status, error_message=None)
        with connect(env.path) as conn:
            conn.execute("UPDATE applications SET applied_at = datetime('now', ?)"
                         " WHERE external_id = ?", (f"-{age_days} days", external_id))

    add("1", "applied", 1)
    add("2", "interview", 6)
    add("3", "applied", 8)
    add("4", "failed", 1)
    add("5", "manual_required", 1)

    listed = app_db.get_all_applications(this_week=True)
    assert [a.external_id for a in listed] == ["1", "2"]
    assert app_db.count_applications_this_week() == 2
    assert len(app_db.get_all_applications()) == 5


def test_dashboard_numbers_and_next_step(env, app_db, monkeypatch):
    env.poll("2026-01-01T00:00:00Z", record("a"))
    env.poll("2026-01-02T00:00:00Z", record("a"), record("b"), record("c"))
    queue = QueueStore(env.path)
    items = queue_up(env, queue)
    queue.transition(items["a"].id, ItemState.NEEDS_SIGNIN)
    companies, resume = [], [False]
    held: dict = {}
    svc = SimpleNamespace(
        postings=env.store, queue_store=queue,
        queue=SimpleNamespace(limits=SimpleNamespace(holds=lambda: held)),
        coverage_store=SimpleNamespace(open_gaps=lambda: [{}, {}]),
        legal=SimpleNamespace(list_needed=lambda status: [1] if status == "pending" else []),
        watchlist=SimpleNamespace(list_all=lambda: companies),
        resume=SimpleNamespace(available=lambda: resume[0]))
    app = Flask(__name__)
    app.register_blueprint(dashboard_bp)
    app.extensions["autoapply"] = svc
    monkeypatch.setattr("app_state.db", app_db)
    get = lambda: app.test_client().get("/api/dashboard").get_json()  # noqa: E731

    assert get() == {
        "new_postings": 2, "questions": 2, "legal_texts": 1, "ready": 2,
        "needs_signin": 1, "applied_week": 0, "next_step": "add_company"}
    held.update({items["b"].id: None, items["a"].id: None})     # "a" waits for a sign-in
    assert (get()["ready"], get()["needs_signin"]) == (1, 1)
    companies.append("Acme")
    assert get()["next_step"] == "add_resume"
    resume[0] = True
    assert get()["next_step"] == "answer_questions"


SUMMARY = {
    "new_postings": 3, "questions": 4, "legal_texts": 1, "ready": 2, "needs_signin": 0,
    "applied_week": 5, "next_step": "add_company",
}


def test_dashboard_cards_open_their_screens(ui_page):
    api = {"GET /api/dashboard": dict(SUMMARY),
           "GET /api/postings": {"items": [], "total": 0, "new_count": 0}}
    calls = open_ui(ui_page, api)
    ui_page.wait_for_function(
        "document.querySelector('[data-field=applied_week] .dashboard-value').textContent === '5'")
    assert ui_page.inner_text("[data-field=questions]").split("\n")[0] == "4"

    ui_page.click(".dashboard-next button")
    ui_page.wait_for_selector("#screen-watchlist:not(.hidden)")
    show_screen(ui_page, "dashboard")
    ui_page.click("[data-field=applied_week]")
    ui_page.wait_for_selector("#screen-applications:not(.hidden)")
    ui_page.wait_for_function("document.getElementById('filter-period').value === 'week'")
    assert any(m == "GET" and "period=week" in path for m, path, _ in calls)

    show_screen(ui_page, "dashboard")
    ui_page.click("[data-field=new_postings]")
    ui_page.wait_for_selector("#screen-postings:not(.hidden)")
    assert ui_page.is_checked(".postings-new-only input")
    ui_page.wait_for_function("window.__uiSocket !== undefined")
    assert any("state=new" in path for _, path, _ in calls)


def test_dashboard_refreshes_on_events_and_hides_the_next_step(ui_page):
    api = {"GET /api/dashboard": dict(SUMMARY)}
    open_ui(ui_page, api, locale="es")
    ui_page.wait_for_selector(".dashboard-next:not(.hidden)")
    api["GET /api/dashboard"] = {**SUMMARY, "questions": 0, "next_step": None}
    emit(ui_page, "answers_changed", {})
    ui_page.wait_for_selector(".dashboard-next", state="hidden")
    assert "Preguntas sin responder" in ui_page.inner_text("#dashboard-root")


def test_more_menu_works_by_keyboard(ui_page):
    open_ui(ui_page, {})
    assert ui_page.locator("#navbar .nav-tabs a").count() == 9
    button = ui_page.locator("#nav-more-btn")
    button.focus()
    ui_page.keyboard.press("Enter")
    assert button.get_attribute("aria-expanded") == "true"
    ui_page.keyboard.press("Escape")
    assert button.get_attribute("aria-expanded") == "false"
    ui_page.keyboard.press("ArrowDown")
    ui_page.keyboard.press("ArrowDown")          # Sign-ins, then Analytics
    ui_page.keyboard.press("Enter")
    ui_page.wait_for_selector("#screen-analytics:not(.hidden)")
    assert button.get_attribute("aria-expanded") == "false"
    assert "active" in button.get_attribute("class")
    link = ui_page.locator('#nav-more-list a[data-screen="analytics"]')
    assert link.get_attribute("aria-current") == "page"
    assert ui_page.locator('#navbar .nav-tabs a[tabindex="0"]').count() == 1


@pytest.mark.parametrize(("width", "locale"), [(1280, "en"), (1280, "es"), (480, "es")])
def test_navigation_fits(ui_page, width, locale):
    ui_page.set_viewport_size({"width": width, "height": 800})
    open_ui(ui_page, {}, locale=locale)
    boxes = [ui_page.locator(s).bounding_box() for s in
             ("#navbar .nav-tabs li:first-child", "#nav-more-btn")]
    if width == 1280:
        assert abs(boxes[0]["y"] - boxes[1]["y"]) < 10          # one row
    ui_page.click("#nav-more-btn")
    menu = ui_page.locator("#nav-more-list").bounding_box()
    assert menu["x"] >= 0 and menu["x"] + menu["width"] <= width
    assert ui_page.evaluate("document.documentElement.scrollWidth") <= width


def test_no_leftovers_of_the_old_bot(ui_page):
    open_ui(ui_page, {"GET /api/setup/status": {"is_first_run": True}})
    ui_page.wait_for_selector("#wizard-overlay:not(.hidden)")
    assert ui_page.locator(".wizard-step").count() == 6
    assert ui_page.locator("#wizard-progress .step-dot").count() == 6
    assert "experiences" not in ui_page.content().split('id="wizard-box"')[1].split("</nav>")[0]
    platforms = ui_page.eval_on_selector_all(
        "#filter-platform option", "options => options.map(o => o.value)")
    assert platforms == [
        "", "greenhouse", "ashby", "lever", "workday", "linkedin", "indeed", "manual"]
    for _ in range(5):
        ui_page.click(".wizard-step.active .btn-primary")
    assert ui_page.is_visible('.wizard-step.active[data-step="5"] #wizard-summary')
