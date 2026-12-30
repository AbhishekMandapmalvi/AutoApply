"""Apply in the owner's own browser (#203): real stores, a fake browser.

No test opens a real browser or file manager: both are replaced for every test.
"""

from __future__ import annotations

import json
import logging
from types import SimpleNamespace

import pytest
from flask import Flask

from answers.models import (
    Category,
    Coverage,
    FieldType,
    LegalText,
    NewAnswer,
    Option,
    Question,
    QuestionSet,
)
from answers.shared import standard_questions
from app_services import build_services
from applyflow import answer_sheet
from applyflow.models import ItemState
from applyflow.queue_service import QueueError
from config import settings
from config.settings import (
    AppConfig,
    app_can_fill,
    apply_method,
    helper_can_fill,
    load_config,
    save_config,
)
from db.connection import connect
from db.database import Database
from monitor.models import FeedResult, Platform, PostingRecord, Resolution, ScoreResult
from routes.answer_sheet import answer_sheet_bp
from routes.queue import queue_bp

S = ItemState
QUALIFIER = " (job location: Berlin)"
PROFILE = {
    "profile": {"first_name": "Jane", "last_name": "Doe", "email": "jane@example.com",
                "phone": "555-0100", "city": "Springfield", "state": "IL", "bio": "x"},
    "search_criteria": {"job_titles": ["Role"], "locations": ["Berlin"]},
}
GREENHOUSE_URL = "https://job-boards.greenhouse.io/figma/jobs/figma-1"
ASHBY_URL = "https://example.com/acme/apply"
_YES_NO = (Option("Yes", "101"), Option("No", "102"))


@pytest.fixture(autouse=True)
def fakes(monkeypatch):
    """Records what would have been opened."""
    seen = SimpleNamespace(urls=[], folders=[])

    def open_url(url):
        seen.urls.append(url)
        return True

    monkeypatch.setattr(answer_sheet.webbrowser, "open", open_url)
    monkeypatch.setattr(answer_sheet.subprocess, "Popen",
                        lambda command: seen.folders.append(command))
    return seen


@pytest.fixture
def world(mock_data_dir):
    resume = mock_data_dir / "resume.pdf"
    resume.write_bytes(b"%PDF-1.4\n%%EOF\n")
    config = AppConfig(**PROFILE)
    config.profile.fallback_resume_path = str(resume)
    save_config(config)
    Database(mock_data_dir / "autoapply.db")
    services = build_services()

    for platform, board in ((Platform.GREENHOUSE, "figma"), (Platform.ASHBY, "acme")):
        company = services.watchlist.add(board)
        services.watchlist.apply_resolution(
            company.id, Resolution(platform, board, "supported"))
        url = GREENHOUSE_URL if platform == Platform.GREENHOUSE else ASHBY_URL
        record = PostingRecord(platform, board, f"{board}-1", f"Role at {board}",
                               url, url, location="Berlin")
        services.postings.apply_poll(company.id, FeedResult((record,)),
                                     {f"{board}-1": ScoreResult(90, True)}, "t1")
    ids = {str(p.record.platform): p.id for p in services.postings.list_actionable()}
    services.coverage_store.save(Coverage(ids["greenhouse"], "complete"))
    services.coverage_store.save(Coverage(ids["ashby"], "unknown"))

    app = Flask(__name__)
    app.extensions["autoapply"] = services
    app.register_blueprint(answer_sheet_bp)
    app.register_blueprint(queue_bp)
    return SimpleNamespace(svc=services, client=app.test_client(), ids=ids, resume=resume)


def item(world, platform):
    return next(i for i in world.svc.queue_store.list_items() if i.platform == platform)


def answer(world, question, value, *, kind="standing", category=Category.GENERAL,
           value_type="text", key=None, company=None):
    world.svc.answers.add(NewAnswer(kind, question, value, value_type, category,
                                    key=key, company=company))


def save_questions(world, *questions, legal=()):
    posting = world.svc.postings.get(world.ids["greenhouse"])
    world.svc.coverage_store.save_questions(
        posting.id, posting.record.updated_at or posting.first_seen_at,
        QuestionSet("greenhouse", "figma", "figma-1", questions, legal))


def sheet(world, platform):
    world.svc.queue.refresh()
    return world.client.get(f"/api/queue/{item(world, platform).id}/answer-sheet").get_json()


def by_label(data):
    return {e["label"]: e for e in data["entries"]}


def test_defaults_and_existing_configs():
    config = AppConfig(**PROFILE)        # saved before these settings existed
    assert config.apply_methods == {} and config.app_browser_explained == []
    assert apply_method(config) == "app_browser" == apply_method(None)


def test_saved_choices_for_other_platforms_are_ignored(world):
    path = settings.get_data_dir() / "config.json"
    saved = json.loads(path.read_text(encoding="utf-8"))
    saved["apply_methods"] = {"ashby": "app_browser", "lever": "app_browser",
                              "workday": "app_browser"}
    saved["app_browser_explained"] = ["ashby", "workday"]
    path.write_text(json.dumps(saved), encoding="utf-8")

    assert world.client.get("/api/apply-method").get_json() == {
        "method": "app_browser", "explained": False}
    world.svc.queue.refresh()
    target = item(world, "ashby")
    listed = {i["platform"]: i for i in world.client.get("/api/queue").get_json()["items"]}
    assert listed["ashby"]["app_can_fill"] is False
    assert listed["ashby"]["employer_hosted"] is False
    assert listed["ashby"]["helper_can_fill"] is helper_can_fill("ashby", target.apply_url)
    assert listed["greenhouse"]["app_can_fill"] is True
    with pytest.raises(QueueError, match="unsupported_platform"):
        world.svc.queue.open(target.id)
    assert world.svc.queue.open_next().platform == "greenhouse"

    # Another change keeps what an older version saved.
    world.client.put("/api/apply-method", json={"method": "own_browser"})
    config = load_config()
    assert config.apply_methods["ashby"] == "app_browser"
    assert apply_method(config) == "own_browser"


def test_items_an_older_version_left_waiting_for_a_sign_in_return_on_start(world):
    world.svc.queue.refresh()
    target = item(world, "ashby")
    with connect(settings.get_data_dir() / "autoapply.db") as conn:
        conn.execute("UPDATE application_queue SET state = 'needs_signin',"
                     " reason_code = 'sign_in_required' WHERE id = ?", (target.id,))
        conn.execute("INSERT INTO account_sessions (company_id, state, checked_at,"
                     " history_json) VALUES (?, 'signed_in', 't', '[]')", (target.company_id,))
    # Readable before the start as well.
    assert world.client.get("/api/queue").status_code == 200

    world.svc.queue.start()
    world.svc.queue.stop()

    after = world.svc.queue_store.get(target.id)
    assert (after.state, after.reason_code) == (S.PREPARED, None)
    assert world.svc.queue_store.counts()["needs_signin"] == 0
    reply = world.client.post(f"/api/queue/{target.id}/answer-sheet/open")
    assert reply.status_code == 200
    with connect(settings.get_data_dir() / "autoapply.db") as conn:
        assert conn.execute("SELECT COUNT(*) FROM account_sessions").fetchone()[0] == 1


def test_refresh_queues_own_browser_platforms_without_questions(world):
    assert world.svc.queue.refresh() == 2
    assert item(world, "ashby").state == S.PREPARED


def test_app_browser_wants_complete_coverage(world):
    world.svc.coverage_store.save(Coverage(world.ids["greenhouse"], "unknown"))
    world.svc.queue.refresh()
    assert [i.platform for i in world.svc.queue_store.list_items()] == ["ashby"]


def test_own_browser_still_leaves_gaps_to_needs_your_answer(world):
    world.svc.coverage_store.save(Coverage(world.ids["ashby"], "gaps", 1, 0))
    assert world.svc.queue.refresh() == 1


def test_open_next_passes_over_own_browser_items(world, monkeypatch):
    world.svc.queue.refresh()
    assert world.svc.queue.open_next().platform == "greenhouse"
    world.svc.queue_store.transition(item(world, "greenhouse").id, S.PREPARED)
    world.client.put("/api/apply-method", json={"method": "own_browser"})
    with pytest.raises(Exception, match="queue_empty"):
        world.svc.queue.open_next()
    assert world.svc.queue.approval_preview()[0] == []


def test_the_setting_is_saved(world):
    reply = world.client.put("/api/apply-method", json={"method": "own_browser"})
    assert reply.status_code == 200
    world.client.post("/api/apply-method/explained")
    world.client.post("/api/apply-method/explained")
    config = load_config()               # as after a restart
    assert config.apply_methods == {"greenhouse": "own_browser"}
    assert config.app_browser_explained == ["greenhouse"]
    assert world.client.get("/api/apply-method").get_json() == {
        "method": "own_browser", "explained": True}


@pytest.mark.parametrize(("method", "path", "body", "status"), [
    ("put", "/api/apply-method", {"method": "robot"}, 400),
    ("put", "/api/apply-method", None, 400),
    ("get", "/api/queue/99/answer-sheet", None, 404),
    ("post", "/api/queue/99/answer-sheet/open", None, 404),
])
def test_bad_requests(world, fakes, method, path, body, status):
    assert getattr(world.client, method)(path, json=body).status_code == status
    assert fakes.urls == []


def test_opens_only_the_items_own_page(world, fakes):
    world.svc.queue.refresh()
    target = item(world, "ashby")
    # Whatever the request says, the address comes from the item.
    reply = world.client.post(f"/api/queue/{target.id}/answer-sheet/open",
                              json={"url": "https://elsewhere.test/"})
    assert reply.status_code == 200
    assert fakes.urls == [ASHBY_URL]
    assert item(world, "ashby").state == S.PREPARED      # nothing is recorded
    assert world.svc.evidence.for_queue(target.id) == []


@pytest.mark.parametrize("url", ["javascript:alert(1)", "file:///etc/passwd", "https://",
                                 "https://a b.test/", "", "http://[bad"])
def test_only_web_addresses(url):
    assert answer_sheet.web_url(url) is None


def test_nothing_is_opened_without_an_owner_action(world, fakes):
    sheet(world, "ashby")
    world.client.get("/api/apply-method")
    assert fakes.urls == []


def test_a_dismissed_item_is_not_opened(world, fakes):
    world.svc.queue.refresh()
    target = item(world, "ashby")
    world.svc.queue.dismiss(target.id)
    reply = world.client.post(f"/api/queue/{target.id}/answer-sheet/open")
    assert (reply.status_code, reply.get_json()["code"]) == (409, "invalid_transition")
    assert fakes.urls == []


def test_a_browser_that_will_not_open(world, monkeypatch):
    world.svc.queue.refresh()
    monkeypatch.setattr(answer_sheet.webbrowser, "open", lambda url: False)
    reply = world.client.post(f"/api/queue/{item(world, 'ashby').id}/answer-sheet/open")
    assert reply.get_json()["code"] == "browser_not_opened"


def test_applied_is_the_owners_statement(world):
    world.svc.queue.refresh()
    target = item(world, "ashby")
    reply = world.client.post(f"/api/queue/{target.id}/answer-sheet/applied")
    assert reply.get_json() == {"id": target.id, "state": "dismissed"}
    assert item(world, "ashby").reason_code == "applied_by_hand"
    assert [str(p.kind) for p in world.svc.evidence.for_queue(target.id)] == [
        "owner_statement"]
    assert world.svc.applications.is_applied("ashby", "acme-1")
    assert world.svc.queue.refresh() == 0
    again = world.client.post(f"/api/queue/{target.id}/answer-sheet/applied")
    assert again.status_code == 409


def test_applied_after_the_app_window_failed(world):
    world.svc.queue.refresh()
    target = item(world, "greenhouse")
    world.svc.queue_store.transition(target.id, S.PREPARING)
    world.svc.queue_store.transition(target.id, S.FAILED, reason_code="human_check")
    world.client.post(f"/api/queue/{target.id}/answer-sheet/applied")
    assert item(world, "greenhouse").state == S.APPLIED
    assert world.svc.evidence.for_queue(target.id)[-1].kind == "owner_statement"


def test_sheet_from_saved_questions(world):
    answer(world, "First name", "Jane", kind="profile", key="profile.first_name")
    answer(world, "Will you require sponsorship in Canada?", "No",
           category=Category.ELIGIBILITY, value_type="choice")
    answer(world, "Are you legally authorized to work in this country?", "Yes",
           category=Category.ELIGIBILITY, value_type="choice")
    answer(world, "Favourite tool", "Spanner")
    save_questions(
        world,
        Question("first_name", "First name", FieldType.TEXT, True),
        Question("q1", "Will you require sponsorship in Canada?", FieldType.SINGLE_SELECT,
                 True, options=_YES_NO),
        # Unnamed place and no location in the label: resolve() refuses it.
        Question("q2", "Are you legally authorized to work in this country?",
                 FieldType.SINGLE_SELECT, True, options=_YES_NO),
        Question("q3", "Favourite toolz", FieldType.TEXT, False),       # near match only
        Question("q4", "Why us?", FieldType.LONG_TEXT, True),
        Question("resume", "Resume/CV", FieldType.FILE, True),
        Question("cover_letter", "Cover letter", FieldType.FILE, False),
        Question("agree", "I agree to the privacy policy", FieldType.BOOLEAN, True),
        legal=(LegalText("gdpr", "We keep your data.", True),),
    )
    data = sheet(world, "greenhouse")
    entries = by_label(data)
    assert data["questions_known"] and len(entries) == 8
    assert entries["First name"]["value"] == "Jane"
    sponsorship = entries["Will you require sponsorship in Canada?"]
    assert (sponsorship["value"], sponsorship["sensitive"]) == ("No", True)
    for label in ("Are you legally authorized to work in this country?", "Favourite toolz",
                  "Why us?", "Cover letter", "I agree to the privacy policy"):
        assert entries[label]["value"] is None and not entries[label]["answered"], label
    assert entries["Resume/CV"]["value"] == "resume.pdf"
    assert entries["I agree to the privacy policy"]["approval"] == "pending"
    assert data["legal_texts"] == [
        {"text": "We keep your data.", "required": True, "status": "pending"}]
    assert data["resume"]["path"] == str(world.resume)

    for record in world.svc.legal.list_all("pending"):
        world.svc.legal.approve(record.id, record.text_hash)
    data = sheet(world, "greenhouse")
    assert by_label(data)["I agree to the privacy policy"]["value"] == "Tick this box"
    assert data["legal_texts"][0]["status"] == "approved"


def test_questions_saved_for_another_location_are_not_used(world):
    stale = "Where are you located? (job location: Paris)"
    answer(world, stale, "Paris area")
    save_questions(world, Question("q", stale, FieldType.TEXT, True))
    data = sheet(world, "greenhouse")
    assert not data["questions_known"]
    assert stale not in by_label(data)


def test_sheet_without_questions_lists_stored_answers_under_the_same_rules(world):
    unnamed = "Are you legally authorized to work in this country?"
    answer(world, "Email", "jane@example.com", kind="profile", key="profile.email")
    answer(world, "Salary expectation", "a lot", key="standing.salary_expectation")
    answer(world, unnamed, "Yes", category=Category.ELIGIBILITY)
    answer(world, unnamed + QUALIFIER, "Yes, here", category=Category.ELIGIBILITY)
    answer(world, unnamed + " (job location: Paris)", "Yes, there",
           category=Category.ELIGIBILITY)
    answer(world, "I accept the terms", "yes", category=Category.LEGAL)
    answer(world, "Why us?", "An essay", kind="essay")
    answer(world, "Notice period", "Two weeks", company="Someone Else")
    data = sheet(world, "ashby")
    entries = by_label(data)
    assert not data["questions_known"] and data["legal_texts"] == []
    assert set(entries) == {"Email", "Salary expectation", unnamed, unnamed + QUALIFIER}
    assert entries["Email"] == {"label": "Email", "value": "jane@example.com",
                                "answered": True, "required": False, "sensitive": False}
    assert entries["Salary expectation"]["sensitive"]
    assert entries[unnamed]["value"] is None
    assert entries[unnamed + QUALIFIER]["value"] == "Yes, here"


def test_sheet_lists_what_follows_from_the_owner_s_facts(world):
    general = "Have you worked before at a company you are applying to with this app?"
    answer(world, general, "No", key="shared.worked_before", value_type="choice")
    answer(world, "Companies", ["Acme"], key="core.companies", value_type="multi_choice")
    answer(world, "Ticks", ["None of these"], key="core.exceptions", value_type="multi_choice")
    entries = by_label(sheet(world, "ashby"))
    assert "Ticks" not in entries
    wording = {q.key: q.question for q in standard_questions()}
    assert entries[wording["shared.worked_before"]]["value"] == "Yes"
    assert entries[wording["shared.relatives"]]["value"] == "No"


@pytest.mark.parametrize(("listed", "expected"), [("figma", "101"), ("Globex", "102"),
                                                    ("Figma Labs", None)])
def test_the_company_list_goes_before_a_general_no_in_the_same_words(world, listed, expected):
    label = "Have you ever worked at Figma?"
    answer(world, label, "No", key="shared.worked_before", value_type="choice")
    answer(world, "Companies", [listed], key="core.companies", value_type="multi_choice")
    asked = Question("f", label, FieldType.SINGLE_SELECT, True, Category.GENERAL, _YES_NO)
    assert world.svc.coverage.resolve(asked, "figma").value == expected


def test_values_are_neither_logged_nor_published(world, caplog):
    answer(world, "Salary expectation", "sentinel-value", key="standing.salary_expectation")
    world.svc.bus.drain()
    caplog.set_level(logging.DEBUG)
    assert "sentinel-value" in str(sheet(world, "ashby"))
    target = item(world, "ashby").id
    world.client.post(f"/api/queue/{target}/answer-sheet/open")
    world.client.post(f"/api/queue/{target}/answer-sheet/applied")
    assert "sentinel-value" not in caplog.text
    assert "sentinel-value" not in str(world.svc.bus.drain())


def test_show_resume_in_its_folder(world, fakes, monkeypatch):
    assert world.client.post("/api/answer-sheet/resume/show",
                             json={"path": "C:/elsewhere"}).status_code == 200
    assert str(world.resume) in " ".join(fakes.folders[0]) or (
        str(world.resume.parent) in fakes.folders[0])
    world.resume.unlink()
    reply = world.client.post("/api/answer-sheet/resume/show")
    assert (reply.status_code, reply.get_json()["code"]) == (409, "resume_invalid")
    assert len(fakes.folders) == 1


@pytest.mark.parametrize(("platform", "program"), [
    ("win32", "explorer"), ("darwin", "open"), ("linux", "xdg-open")])
def test_the_file_manager_of_each_system(fakes, monkeypatch, tmp_path, platform, program):
    monkeypatch.setattr(answer_sheet.sys, "platform", platform)
    answer_sheet.reveal_in_folder(tmp_path / "resume.pdf")
    assert fakes.folders[0][0] == program


@pytest.mark.parametrize(("url", "hosted"), [
    ("https://job-boards.greenhouse.io/figma/jobs/1", True),
    ("https://boards.greenhouse.io/figma/jobs/1", True),
    ("https://job-boards.eu.greenhouse.io/figma/jobs/1", True),
    ("https://boards.eu.greenhouse.io/figma/jobs/1", True),
    ("https://stripe.com/jobs/listing/1?gh_jid=1", False),
    ("https://job-boards.greenhouse.io.example.test/1", False),
    ("http://[bad", False),
])
def test_only_greenhouse_hosted_pages_are_filled_by_the_app(url, hosted):
    assert app_can_fill("greenhouse", url) is hosted
    assert not app_can_fill("ashby", url)
    assert helper_can_fill("greenhouse", url) is hosted
    assert not helper_can_fill("ashby", url)


def test_the_helper_also_fills_ashby_s_own_pages():
    assert helper_can_fill("ashby", "https://jobs.ashbyhq.com/example/1/application")
    for url in ("https://example.com/jobs/1", "http://[bad", ""):
        assert not helper_can_fill("ashby", url)
    assert not helper_can_fill("lever", "https://jobs.lever.co/example/1")


def test_an_employer_hosted_posting_goes_to_the_owners_browser(world, fakes):
    company = next(c.id for c in world.svc.watchlist.list_all() if c.name == "figma")
    records = tuple(
        PostingRecord(Platform.GREENHOUSE, "figma", ext, ext, url, url, location="Berlin")
        for ext, url in (("figma-1", GREENHOUSE_URL),
                         ("figma-2", "https://careers.example.com/jobs/2")))
    world.svc.postings.apply_poll(company, FeedResult(records),
                                  {r.posting_id: ScoreResult(90, True) for r in records}, "t2")
    for posting in world.svc.postings.list_actionable():
        if posting.record.posting_id == "figma-2":
            world.svc.coverage_store.save(Coverage(posting.id, "complete"))
    world.svc.queue.refresh()
    items = {i.external_id: i for i in world.svc.queue_store.list_items()}
    own = items["figma-2"]
    with pytest.raises(QueueError, match="employer_hosted"):
        world.svc.queue.open(own.id)
    assert world.svc.queue.open_next().external_id == "figma-1"
    assert world.client.post(f"/api/queue/{own.id}/answer-sheet/open").status_code == 200
    assert fakes.urls == ["https://careers.example.com/jobs/2"]
    assert world.client.get(f"/api/queue/{own.id}/answer-sheet").status_code == 200


@pytest.mark.parametrize(("code", "detail", "suggested"), [
    ("disallowed_by_rules", "redirected", True),
    ("prepare_failed", "form_not_found", True),
    ("prepare_failed", "TimeoutError", False),
])
def test_a_page_the_app_cannot_use_offers_the_owners_browser(world, code, detail, suggested):
    world.svc.queue.refresh()
    target = item(world, "greenhouse").id
    world.svc.queue_store.transition(target, S.PREPARING)
    world.svc.queue_store.transition(target, S.FAILED, reason_code=code, reason_detail=detail)
    listed = world.client.get("/api/queue").get_json()["items"]
    shown = next(i for i in listed if i["id"] == target)
    assert shown["own_browser_suggested"] is suggested and not shown["employer_hosted"]


# -- answers kept for the company (#236) ----------------------------------------

def remember(world, platform, **body):
    world.svc.queue.refresh()
    return world.client.post(
        f"/api/queue/{item(world, platform).id}/answer-sheet/answer", json=body)


def stored(world):
    return {a.question: a for a in world.svc.answers.list_all()}


def test_an_answer_given_on_the_sheet_is_kept_for_the_company(world):
    save_questions(
        world,
        Question("q1", "Python or Go?", FieldType.SINGLE_SELECT, True,
                 options=(Option("Python", "1"), Option("Go", "2"))),
        Question("q2", "Why us?", FieldType.LONG_TEXT, True),
        Question("agree", "I agree to the privacy policy", FieldType.BOOLEAN, True),
        Question("code", "Job code", FieldType.TEXT, True))
    entries = by_label(sheet(world, "greenhouse"))
    assert entries["Python or Go?"]["options"][1] == {"label": "Go", "value": "2"}
    assert "field_name" not in entries["I agree to the privacy policy"]
    assert "field_name" not in entries["Job code"]

    saved = remember(world, "greenhouse", field_name="q1", value="2").get_json()
    assert (saved["value"], saved["answered"]) == ("Go", True)
    answer = stored(world)["Python or Go?"]
    assert (answer.value, answer.company) == ("Go", item(world, "greenhouse").company)
    assert by_label(sheet(world, "greenhouse"))["Python or Go?"]["value"] == "Go"

    remember(world, "greenhouse", field_name="q1", value="1")       # changed, not added
    assert stored(world)["Python or Go?"].value == "Python"
    assert len(stored(world)) == 1

    for bad in ({"field_name": "agree", "value": True}, {"field_name": "code", "value": "R1"},
                {"field_name": "q1", "value": "9"}, {"field_name": "zz", "value": "x"},
                {"question": " ", "value": "x"}, {"question": "Job code", "value": "R1"}):
        assert remember(world, "greenhouse", **bad).status_code == 400, bad


def test_a_question_copied_from_an_unread_form_is_kept(world):
    saved = remember(world, "ashby", question="Favourite tool?", value="Spanner").get_json()
    assert (saved["label"], saved["value"]) == ("Favourite tool?", "Spanner")
    assert stored(world)["Favourite tool?"].company == item(world, "ashby").company
    # The company's next form lists it, too.
    assert by_label(sheet(world, "ashby"))["Favourite tool?"]["value"] == "Spanner"
    # An answer that holds for one place is kept for that place.
    asked = "Are you legally authorized to work in this country?"
    remember(world, "ashby", question=asked, value="Yes")
    label = next(q for q in stored(world) if q.startswith(asked))
    assert label != asked and "location" in label


def test_what_was_filled_in_serves_the_company_once_it_was_sent(world, caplog):
    choice = (Option("Red", "1"), Option("Blue", "2"))
    typed = [
        (Question("q1", "Why us?", FieldType.LONG_TEXT, True), "Hush because"),
        (Question("q2", "Team?", FieldType.SINGLE_SELECT, True, options=choice), "Blue"),
        (Question("q3", "Known already?", FieldType.TEXT, True), "new"),
        (Question("q4", "Kept already?", FieldType.TEXT, True), "new"),
        (Question("email", "Email", FieldType.TEXT, True), "a@example.com"),
        (Question("q5", "I agree to the arbitration agreement", FieldType.SINGLE_SELECT, True,
                  Category.LEGAL, (Option("I agree", "1"),)), "I agree"),
        (Question("q6", "Job code", FieldType.TEXT, True), "R1"),
        (Question("q7", "Too long?", FieldType.TEXT, True), "x" * 10_001),
        (Question("q8", "Are you legally authorized to work in this country?",
                  FieldType.SINGLE_SELECT, True, options=_YES_NO), "Yes"),
        (Question("q9", "Security code", FieldType.TEXT, True), "A"),
        (Question("security-input-1", "security-input-1", FieldType.TEXT, True), "B"),
        (Question("q10", "Enter the one-time passcode", FieldType.TEXT, True), "C"),
    ]
    answer(world, "Known already?", "old")
    answer(world, "Kept already?", "old", company="figma")

    with caplog.at_level(logging.DEBUG):
        assert world.svc.queue.learn("figma", typed) == 2

    kept = stored(world)
    assert set(kept) == {"Why us?", "Team?", "Known already?", "Kept already?"}
    assert (kept["Why us?"].company, kept["Why us?"].kind) == ("figma", "essay")
    assert (kept["Team?"].value, kept["Team?"].value_type) == ("Blue", "choice")
    assert kept["Kept already?"].value == kept["Known already?"].value == "old"
    assert "Hush" not in caplog.text
    # The company's next form gets them, another company's does not.
    asked = typed[1][0]
    assert world.svc.coverage.resolve(asked, "figma").value == "2"
    assert world.svc.coverage.resolve(asked, "acme").value is None


def test_a_company_is_started_with_open_questions(world):
    world.svc.coverage_store.save(Coverage(world.ids["greenhouse"], "gaps", 1, 0))
    added = world.client.post("/api/queue/first-application", json={"company": "figma"})
    assert (added.status_code, added.get_json()["state"]) == (200, "prepared")
    assert world.client.post(
        "/api/queue/first-application", json={"company": "acme"}).status_code == 409
    assert world.client.post("/api/queue/first-application", json={}).status_code == 400
