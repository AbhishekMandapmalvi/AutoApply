"""Ranking and referrals over the real stores (#256). Made-up people; no browser, no network."""
# ruff: noqa: F811

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest
from docx import Document
from flask import Flask

from answers import referral
from answers.learning import _can_keep
from answers.models import Category, Coverage, FieldType, NewAnswer, Option, Question
from answers.resume_file import read_text
from app_services import build_services
from applyflow import answer_sheet
from applyflow.models import ItemState, NewQueueItem
from applyflow.queue_service import QueueError
from config.settings import AppConfig, save_config
from db.connection import connect
from db.database import Database
from monitor.models import FeedResult, Platform, PostingRecord, Resolution, ScoreResult
from routes.answer_sheet import answer_sheet_bp
from routes.dashboard import dashboard_bp
from routes.helper import helper_bp
from routes.queue import queue_bp
from routes.referrals import referrals_bp

START = datetime(2027, 1, 4, 12, tzinfo=UTC)
GOOD = "Python, Kafka and PostgreSQL\n3+ years of software engineering experience"
POOR = "Kotlin, Android, Swift, Flutter and Unity\n15+ years of software engineering experience"
LINK = "https://jobs.example/refer/1"


def _docx(path, *lines):
    document = Document()
    for line in lines:
        document.add_paragraph(line)
    document.add_table(1, 1).cell(0, 0).text = "Docker"
    document.save(str(path))
    return path


@pytest.fixture
def world(mock_data_dir, monkeypatch):
    """Five companies with a good job each; the first also has a poor one, listed newest."""
    opened = []
    monkeypatch.setattr(answer_sheet.webbrowser, "open", lambda url: opened.append(url) or True)
    resume = _docx(mock_data_dir / "resume.docx", "Python, Kafka, PostgreSQL, AWS", "REST APIs")
    config = AppConfig(
        profile={"first_name": "Jane", "last_name": "Doe", "email": "jane@example.com",
                 "phone": "555-0100", "city": "Springfield", "state": "IL"},
        search_criteria={"job_titles": ["Engineer"], "locations": []})
    config.profile.fallback_resume_path = str(resume)
    save_config(config)
    Database(mock_data_dir / "autoapply.db")
    svc = build_services()
    clock = SimpleNamespace(now=START)
    svc.referrals.now = lambda: clock.now
    svc.ranking.now = lambda: clock.now
    svc.queue.limits.now = lambda: clock.now
    svc.answers.add(NewAnswer("standing", "Years", 5, "number", Category.GENERAL,
                              key="shared.years_software"))
    svc.answers.add(NewAnswer("standing", "School", "Example University", "text", Category.GENERAL,
                              key="shared.school"))
    svc.answers.add(NewAnswer("standing", "Companies", ["Old Corp", "Two"], "multi_choice",
                              Category.GENERAL, key="core.companies"))
    for number, name in enumerate(("One", "Two", "Three", "Four", "Five")):
        company = svc.watchlist.add(name)
        board = name.lower()
        svc.watchlist.apply_resolution(company.id, Resolution(Platform.GREENHOUSE, board, "supported"))
        jobs = [("good", GOOD, START - timedelta(days=number + 2))]
        if name == "One":
            jobs.append(("poor", POOR, START))
        svc.postings.apply_poll(company.id, FeedResult(tuple(PostingRecord(
            Platform.GREENHOUSE, board, f"{board}-{kind}", f"{kind} job at {name}",
            f"https://job-boards.greenhouse.io/{board}/jobs/{kind}",
            f"https://job-boards.greenhouse.io/{board}/jobs/{kind}",
            description_text=text, published_at=when.isoformat())
            for kind, text, when in jobs)),
            {f"{board}-{kind}": ScoreResult(100, True) for kind, _, _ in jobs}, "t1")
    for posting in svc.postings.list_actionable():
        svc.coverage_store.save(Coverage(posting.id, "complete"))
    svc.queue.refresh()
    app = Flask(__name__)
    app.extensions["autoapply"] = svc
    for blueprint in (answer_sheet_bp, queue_bp, helper_bp, referrals_bp, dashboard_bp):
        app.register_blueprint(blueprint)
    return SimpleNamespace(svc=svc, client=app.test_client(), clock=clock, opened=opened,
                           resume=resume, dir=mock_data_dir, config=config)


def _items(world):
    return {i["title"]: i for i in world.client.get("/api/queue?state=prepared").get_json()["items"]}


def _cards(world):
    return world.client.get("/api/referrals").get_json()["items"]


def _post(world, path, body=None, status=200):
    answer = world.client.post(path, json=body or {})
    assert answer.status_code == status, answer.get_json()
    return answer.get_json()


def _ask(world, title="good job at Two", name="Sam Example"):
    """Someone was found and written to. (referral id, person id, queue id)"""
    item = _items(world)[title]
    cards = _post(world, f"/api/queue/{item['id']}/referral")["items"]
    card = next(c for c in cards if c["queue_id"] == item["id"])
    cards = _post(world, f"/api/referrals/{card['id']}/people", {
        "name": name, "profile_url": "www.linkedin.com/in/sam", "relation": "colleague"})["items"]
    person = next(c for c in cards if c["id"] == card["id"])["people"][-1]
    _post(world, f"/api/referrals/{card['id']}/asked", {"person_id": person["id"]})
    return card["id"], person["id"], item["id"]


# -- ranking --------------------------------------------------------------------


def test_the_best_fit_comes_first_with_its_reasons(world):
    titles = list(_items(world))
    assert titles[-1] == "poor job at One"          # although it is the newest
    good = _items(world)["good job at Two"]["fit"]
    assert good["level"] == "strong" and {"Python", "Kafka"} <= set(good["have"])
    poor = _items(world)["poor job at One"]["fit"]
    assert poor["level"] == "weak" and (poor["years_asked"], poor["years_have"]) == (15, 5)
    assert world.svc.queue.store.next_prepared(rank=world.svc.queue.rank()).title != "poor job at One"


def test_the_last_place_of_a_company_goes_to_the_best_fit(world):
    company = next(c for c in world.svc.watchlist.list_all() if c.name == "One")
    with connect(world.dir / "autoapply.db") as conn:
        conn.execute("UPDATE watched_companies SET limit_count = 1 WHERE id = ?", (company.id,))
    items = _items(world)
    assert items["good job at One"]["hold"] is None and items["poor job at One"]["hold"]


def test_someone_was_asked_so_the_job_keeps_its_place(world):
    _ask(world, "poor job at One")
    with connect(world.dir / "autoapply.db") as conn:
        conn.execute("UPDATE watched_companies SET limit_count = 1 WHERE name = 'One'")
    items = _items(world)
    assert items["poor job at One"]["hold"] is None and items["good job at One"]["hold"]


def test_without_a_readable_resume_the_newest_comes_first(world):
    world.resume.write_bytes(b"not a document")
    assert read_text(world.resume) == ""
    items = _items(world)
    assert list(items)[0] == "poor job at One" and all(i["fit"] is None for i in items.values())
    assert world.svc.referrals.pick() == 0
    world.resume.unlink()
    assert _items(world)["good job at Two"]["fit"] is None


def test_a_new_resume_counts_at_once(world):
    assert _items(world)["poor job at One"]["fit"]["level"] == "weak"
    _docx(world.resume, "Kotlin, Android, Swift, Flutter, Unity and much more of the same")
    assert "Kotlin" in _items(world)["poor job at One"]["fit"]["have"]


# -- the daily suggestion ---------------------------------------------------------


def test_three_good_jobs_a_day_from_different_companies(world):
    assert world.svc.referrals.pick() == 3
    assert world.svc.referrals.pick() == 0
    cards = _cards(world)
    assert len({c["company"] for c in cards}) == 3 and all(c["stage"] == "find" for c in cards)
    assert not any("poor" in c["title"] for c in cards)
    assert _items(world)[cards[0]["title"]]["referral"]["state"] == "open"


def test_handled_ones_are_not_replaced_until_the_next_day_and_companies_rest(world):
    world.svc.referrals.pick()
    first = {c["company"] for c in _cards(world)}
    for card in _cards(world):
        _post(world, f"/api/referrals/{card['id']}/end", {"reason": "nobody"})
    assert world.svc.referrals.pick() == 0 and _cards(world) == []
    world.clock.now += timedelta(days=1)
    assert world.svc.referrals.pick() == 2
    assert not first & {c["company"] for c in _cards(world)}


def test_untouched_suggestions_do_not_pile_up(world):
    world.svc.referrals.pick()
    world.clock.now += timedelta(days=5)
    assert world.svc.referrals.pick() == 0 and len(_cards(world)) == 3


def test_a_suggestion_whose_job_left_the_queue_makes_room(world):
    world.svc.referrals.pick()
    gone = _cards(world)[0]
    world.svc.queue.dismiss(gone["queue_id"])
    assert world.svc.referrals.pick() == 1
    assert gone["id"] not in {c["id"] for c in _cards(world)}


# -- people and messages ------------------------------------------------------------


def test_search_links_are_built_from_stored_info_and_never_opened(world):
    item = _items(world)["good job at Two"]
    card = _post(world, f"/api/queue/{item['id']}/referral")["items"][0]
    searches = {(s["kind"], s["name"]): parse_qs(urlsplit(s["url"]).query) for s in card["searches"]}
    assert searches == {        # "Two" is also a past employer: no search for itself
        ("connections", "Two"): {"keywords": ["Two"], "network": ['["F"]']},
        ("school", "Example University"): {"keywords": ["Two Example University"]},
        ("employer", "Old Corp"): {"keywords": ["Two Old Corp"]}}
    assert all(s["url"].startswith("https://www.linkedin.com/search/results/people/?")
               for s in card["searches"])
    assert world.opened == []


def test_people_are_remembered_for_the_company_and_can_be_removed(world):
    referral_id, person_id, _ = _ask(world, "good job at One")
    other = _items(world)["poor job at One"]
    cards = _post(world, f"/api/queue/{other['id']}/referral")["items"]
    person = next(c for c in cards if c["queue_id"] == other["id"])["people"][0]
    assert person["name"] == "Sam Example" and not person["asked"]
    assert person["profile_url"] == "https://www.linkedin.com/in/sam"
    assert person["message"].startswith("Hi Sam,") and "poor job at One" in person["message"]
    assert "Jane" in person["message"] and "{" not in person["message"]
    assert world.client.delete(f"/api/referrals/people/{person_id}").status_code == 200
    assert all(not c["people"] for c in _cards(world))
    assert world.client.delete(f"/api/referrals/people/{person_id}").status_code == 404


def test_the_owners_own_message(world):
    referral_id, _, _ = _ask(world)
    answer = world.client.put("/api/referrals/texts", json={"message": "{name}/{company}/{odd}"})
    assert answer.get_json()["message"] == "{name}/{company}/{odd}"
    assert _cards(world)[0]["people"][0]["message"] == "Sam/Two/{odd}"
    for bad in ({}, {"message": " "}, {"message": 1}, {"other": "x"}, {"message": "x" * 2001}):
        assert world.client.put("/api/referrals/texts", json=bad).status_code == 400


@pytest.mark.parametrize("body", [
    {}, {"name": " ", "relation": "other"}, {"name": "x" * 101, "relation": "other"},
    {"name": "Sam", "relation": "boss"}, {"name": 5, "relation": "other"},
    {"name": "Sam", "relation": "other", "profile_url": "javascript:alert(1)"},
    {"name": "Sam", "relation": "other", "profile_url": "file:///c:/x"},
    {"name": "Sam", "relation": "other", "profile_url": 5},
])
def test_refused_people(world, body):
    item = _items(world)["good job at Two"]
    card = _post(world, f"/api/queue/{item['id']}/referral")["items"][0]
    _post(world, f"/api/referrals/{card['id']}/people", body, 400)
    assert not _cards(world)[0]["people"]


def test_names_are_not_logged(world, caplog):
    caplog.set_level(logging.DEBUG)
    referral_id, person_id, _ = _ask(world)
    _post(world, f"/api/referrals/{referral_id}/reply",
          {"kind": "referred", "person_id": person_id, "name_agreed": True, "link": LINK})
    assert "Sam" not in caplog.text and "refer/1" not in caplog.text


# -- waiting --------------------------------------------------------------------------


def test_a_job_someone_was_asked_about_waits(world):
    referral_id, _, item_id = _ask(world)
    assert _items(world)["good job at Two"]["referral"]["state"] == "waiting"
    for path in ("open", "answer-sheet/open", "helper/start"):
        assert _post(world, f"/api/queue/{item_id}/{path}", status=409)["code"] == "referral_waiting"
    assert item_id not in sum(world.svc.queue.approval_preview(), [])
    assert world.opened == []
    assert world.client.get("/api/dashboard").get_json()["ready"] == 5       # six jobs, one waits
    _post(world, f"/api/referrals/{referral_id}/end", {"reason": "without"})
    assert _items(world)["good job at Two"]["referral"] is None
    _post(world, f"/api/queue/{item_id}/answer-sheet/open")


def test_open_next_leaves_a_waiting_job_alone(world):
    for title in list(_items(world)):
        _ask(world, title)
    with pytest.raises(QueueError, match="queue_empty"):
        world.svc.queue.open_next()


def test_reminder_after_three_days_and_a_question_after_seven(world):
    referral_id, _, _ = _ask(world)
    stage = lambda: _cards(world)[0]["stage"]           # noqa: E731
    dashboard = lambda: world.client.get("/api/dashboard").get_json()["next_step"]  # noqa: E731
    assert stage() == "waiting" and dashboard() != "referral"
    world.clock.now = START + timedelta(days=3)
    assert stage() == "remind" and dashboard() == "referral"
    _post(world, f"/api/referrals/{referral_id}/reminded")
    assert stage() == "waiting"
    world.clock.now = START + timedelta(days=7)
    assert stage() == "decide"
    _post(world, f"/api/referrals/{referral_id}/wait")
    assert stage() == "waiting"
    world.clock.now = START + timedelta(days=14)
    assert stage() == "decide"


def test_a_closed_job_is_reported(world):
    referral_id, _, item_id = _ask(world)
    with connect(world.dir / "autoapply.db") as conn:
        conn.execute("UPDATE postings SET state = 'closed', closed_at = 't2' WHERE id ="
                     " (SELECT posting_id FROM application_queue WHERE id = ?)", (item_id,))
    world.svc.queue.refresh()
    card = _cards(world)[0]
    assert card["stage"] == "gone" and card["reason"] and not card["searches"]
    _post(world, f"/api/referrals/{referral_id}/end", {"reason": "seen"})
    assert _cards(world) == []


def test_at_most_two_people_are_asked(world):
    referral_id, first, _ = _ask(world)
    for name, status in (("Alex", 200), ("Kim", 409)):
        cards = _post(world, f"/api/referrals/{referral_id}/people",
                      {"name": name, "relation": "other"})["items"]
        person = cards[0]["people"][-1]
        _post(world, f"/api/referrals/{referral_id}/asked", {"person_id": person["id"]}, status)
    card = _cards(world)[0]
    assert not card["can_ask"] and sum(p["asked"] for p in card["people"]) == 2
    _post(world, f"/api/referrals/{referral_id}/reply", {"kind": "no", "person_id": first})
    assert _cards(world)[0]["stage"] == "waiting"            # the other may still answer
    second = card["people"][1]["id"]
    _post(world, f"/api/referrals/{referral_id}/reply", {"kind": "no", "person_id": second})
    assert _cards(world) == [] and _items(world)["good job at Two"]["referral"] is None


def test_a_person_of_another_company_is_refused(world):
    _, person_id, _ = _ask(world, "good job at One")
    other, _, _ = _ask(world, "good job at Two", "Alex")
    _post(world, f"/api/referrals/{other}/asked", {"person_id": person_id}, 404)


# -- answers ------------------------------------------------------------------------------


def _agree(world, **reply):
    referral_id, person_id, item_id = _ask(world)
    _post(world, f"/api/referrals/{referral_id}/reply",
          {"kind": "referred", "person_id": person_id, **reply})
    return referral_id, item_id


def test_a_referral_link_is_opened_instead_of_the_form(world):
    referral_id, item_id = _agree(world, link=LINK)
    item = _items(world)["good job at Two"]
    assert item["referral"]["link"] == LINK and item["referral"]["by"] == "Sam Example"
    assert item["app_can_fill"] is False and item["employer_hosted"] is False
    for path in ("open", "helper/start"):
        assert _post(world, f"/api/queue/{item_id}/{path}", status=409)["code"] == "referral_link"
    _post(world, f"/api/queue/{item_id}/answer-sheet/open")
    assert world.opened == [LINK]
    _post(world, f"/api/referrals/{referral_id}/end", {"reason": "without"})
    _post(world, f"/api/queue/{item_id}/answer-sheet/open")
    assert world.opened[-1].startswith("https://job-boards.greenhouse.io/two/")


def _question(label, kind=FieldType.TEXT, *options):
    return Question("question_1", label, kind, True, options=tuple(Option(o, f"v:{o}") for o in options))


WHO = _question("Who referred you?")


def test_the_name_is_used_only_after_the_person_agreed_and_only_for_that_job(world):
    referral_id, item_id = _agree(world, link=LINK)
    resolve = lambda i: world.svc.queue.resolve(world.svc.queue_store.get(i), WHO)  # noqa: E731
    assert resolve(item_id).value is None                    # a link alone is no permission
    _post(world, f"/api/referrals/{referral_id}/end", {"reason": "without"})
    _, item_id = _agree(world, name_agreed=True)
    assert resolve(item_id).value == "Sam Example"
    assert resolve(_items(world)["good job at Three"]["id"]).value is None
    person = world.svc.referrals.store.for_item(item_id).referrer_id
    world.client.delete(f"/api/referrals/people/{person}")
    assert resolve(item_id).value is None


@pytest.mark.parametrize("body", [
    {"kind": "referred"}, {"kind": "referred", "name_agreed": "yes"},
    {"kind": "referred", "link": "javascript:x"}, {"kind": "maybe"}, {"person_id": True},
])
def test_refused_replies(world, body):
    referral_id, person_id, _ = _ask(world)
    _post(world, f"/api/referrals/{referral_id}/reply", {"person_id": person_id, **body}, 400)
    assert _cards(world)[0]["stage"] == "waiting"


def test_an_application_the_person_submitted_is_recorded_once(world):
    referral_id, person_id, item_id = _ask(world)
    _post(world, f"/api/referrals/{referral_id}/reply", {"kind": "submitted", "person_id": person_id})
    item = world.svc.queue_store.get(item_id)
    assert item.state == ItemState.DISMISSED and item.reason_code == "applied_by_hand"
    assert world.svc.applications.is_applied(item.platform, item.external_id)
    assert world.svc.evidence.for_queue(item_id)[0].note
    assert _cards(world) == []
    _post(world, f"/api/referrals/{referral_id}/reply",
          {"kind": "submitted", "person_id": person_id}, 409)


@pytest.mark.parametrize(("question", "value"), [
    (WHO, "Sam"), (_question("Name of the employee who referred you"), "Sam"),
    (_question("If you were referred, please enter the employee's name"), "Sam"),
    (_question("If referred, what is the referrer's email?"), None),
    (_question("How did you hear about this job?"), "Referred by Sam"),
    (_question("How did you hear about us?", FieldType.SINGLE_SELECT, "LinkedIn", "Employee Referral"),
     "v:Employee Referral"),
    (_question("How did you hear about us?", FieldType.MULTI_SELECT, "LinkedIn", "Referral"), ["v:Referral"]),
    (_question("How did you hear about us?", FieldType.SINGLE_SELECT, "Advisor or Faculty referral",
               "Example Employee"), "v:Example Employee"),
    (_question("How did you hear about us?", FieldType.SINGLE_SELECT, "LinkedIn", "Other"), None),
    (_question("How did you hear about us?", FieldType.SINGLE_SELECT, "Referral", "Employee"), None),
    (_question("Were you referred by an employee?", FieldType.SINGLE_SELECT, "Yes", "No"), "v:Yes"),
    (_question("Were you referred by a government official?", FieldType.SINGLE_SELECT, "Yes", "No"), None),
    (_question("Were you referred by a recruiter?", FieldType.SINGLE_SELECT, "Yes", "No"), None),
    (_question("What is your name?"), None), (_question("Preferred name"), None),
    (_question("Do you have a referral code?"), None),
])
def test_referral_questions(question, value):
    result = referral.answer(question, "Sam")
    assert (result.value if result else None) == value


def test_a_referrers_name_typed_on_a_form_is_not_kept_for_other_jobs():
    assert not _can_keep(WHO) and _can_keep(_question("What is your favourite tool?"))


# -- states ---------------------------------------------------------------------------------


def test_steps_out_of_order_are_refused(world):
    item = _items(world)["good job at Two"]
    card = _post(world, f"/api/queue/{item['id']}/referral")["items"][0]
    for path in ("reminded", "wait"):
        _post(world, f"/api/referrals/{card['id']}/{path}", status=409)
    _post(world, f"/api/referrals/{card['id']}/end", {"reason": "whatever"}, 400)
    _post(world, "/api/referrals/999/end", {"reason": "nobody"}, 404)
    _post(world, "/api/queue/999/referral", status=404)
    world.svc.queue.dismiss(item["id"])
    _post(world, f"/api/queue/{item['id']}/referral", status=409)


def test_an_ended_one_can_be_started_again_from_scratch(world):
    referral_id, person_id, item_id = _ask(world)
    _post(world, f"/api/referrals/{referral_id}/reply", {"kind": "no", "person_id": person_id})
    card = _post(world, f"/api/queue/{item_id}/referral")["items"][0]
    assert card["stage"] == "find" and not card["people"][0]["asked"]


def test_an_older_database_gets_the_new_tables(mock_data_dir):
    path = mock_data_dir / "autoapply.db"
    Database(path)
    with connect(path) as conn:
        for table in ("referral_asks", "referrals", "referral_people"):
            conn.execute(f"DROP TABLE {table}")
    Database(path)
    svc = build_services()
    item, _ = svc.queue_store.enqueue(NewQueueItem(None, None, "ashby", "b", "1", "Co", "Job", "https://x.example"))
    assert svc.referrals.start(item.id).state == "open"
    assert svc.referrals.pick() == 0
