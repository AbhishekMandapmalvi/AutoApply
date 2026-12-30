"""Fit and referrals on the Apply page (#256)."""
# ruff: noqa: F401, F811

from __future__ import annotations

import pytest

from tests.ui_harness import open_ui, show_screen, ui_browser, ui_page

FIT = {"score": 82, "level": "strong", "have": ["Python", "Kafka"], "missing": ["Go"],
       "years_asked": 7, "years_have": 5, "years_of": "software", "age_days": 3,
       "sponsorship": "offered"}
PERSON = {"id": 4, "name": "Sam Example", "profile_url": "https://www.linkedin.com/in/sam",
          "relation": "colleague", "asked": False, "asked_at": None, "declined": False,
          "message": "Hi Sam", "follow_up": "Hi again"}


def _item(**change):
    return {"id": 7, "company": "Example", "title": "Engineer", "state": "prepared",
            "platform": "greenhouse", "app_can_fill": True, "helper_can_fill": True, "unfilled": [], "hold": None,
            "reason": None, "reason_code": None, "human_check": None, "fit": FIT, "referral": None,
            "apply_url": "https://x.example/1", **change}


def _card(**change):
    return {"id": 2, "queue_id": 7, "company": "Example", "title": "Engineer", "state": "open",
            "stage": "find", "suggested": True, "asked_at": None, "reason": None, "can_ask": True,
            "url": "https://x.example/1", "people": [], "searches": [
                {"kind": "connections", "name": "Example", "url": "https://www.linkedin.com/search/1"},
                {"kind": "school", "name": "Example University",
                 "url": "https://www.linkedin.com/search/2"}], **change}


def _start(page, items, cards, locale="en", **more):
    texts = {"message": "Hi {name}", "follow_up": "Again {name}"}
    api = {"GET /api/queue": {"items": items, "total": len(items),
                              "counts": {"prepared": len(items)}},
           "GET /api/apply-method": {"method": "app_browser", "explained": True},
           "GET /api/referrals": {"items": cards, "texts": texts, "per_day": 3}, **more}
    calls = open_ui(page, api, locale=locale)
    show_screen(page, "queue")
    page.wait_for_selector(".ready-queue-item, .referral")
    return api, calls


def _sent(calls, path):
    return [c[2] for c in calls if c[1] == path and c[0] != "GET"]


def _waiting(stage="waiting", **change):
    return _card(state="waiting", stage=stage, asked_at="2027-01-04T12:00:00Z", people=[
        {**PERSON, "asked": True, "asked_at": "2027-01-04T12:00:00Z"}], **change)


def test_a_row_says_how_well_the_job_fits_and_why(ui_page):
    _start(ui_page, [_item(), _item(id=8, fit=None)], [])
    text = ui_page.locator('.ready-queue-item[data-id="7"]').inner_text()
    for part in ("Strong fit (82).", "Python, Kafka", "Not on your resume: Go", "7 years",
                 "you have 5", "Offers visa sponsorship", "3 days ago"):
        assert part in text
    assert ui_page.locator('.ready-queue-item[data-id="8"] .ready-queue-fit').count() == 0
    assert ui_page.locator(".referrals").is_hidden()


def test_find_someone_and_send_the_message(ui_page):
    card = _card()
    api, calls = _start(ui_page, [_item()], [card])
    ui_page.click(".referral summary")
    links = ui_page.locator(".referral-search a")
    assert links.count() == 2 and links.first.get_attribute("target") == "_blank"
    assert "noopener" in links.first.get_attribute("rel")
    assert not [c for c in calls if "linkedin" in c[1]]

    ui_page.click('[data-referral="add"]')
    assert "Enter a name." in ui_page.locator(".ready-queue-error").inner_text()
    after = {"items": [_card(people=[PERSON])], "texts": {}}
    api["POST /api/referrals/2/people"] = api["GET /api/referrals"] = after
    ui_page.fill("#referral-name-2", "Sam Example")
    ui_page.fill("#referral-url-2", "linkedin.com/in/sam")
    ui_page.click('[data-referral="add"]')
    ui_page.wait_for_selector(".referral-row")
    assert _sent(calls, "/api/referrals/2/people") == [
        {"name": "Sam Example", "profile_url": "linkedin.com/in/sam", "relation": "colleague"}]
    assert ui_page.locator(".referral").get_attribute("open") is not None

    assert ui_page.input_value("#referral-message-2-4") == "Hi Sam"
    ui_page.fill("#referral-message-2-4", "Hello Sam, my own words")
    api["GET /api/referrals"] = {"items": [_card(people=[PERSON], can_ask=True, url="https://y.example")],
                                 "texts": {}}
    ui_page.evaluate("window.__uiSocket.fire('queue_updated', {})")
    ui_page.wait_for_timeout(400)
    assert ui_page.input_value("#referral-message-2-4") == "Hello Sam, my own words"

    api["POST /api/referrals/2/asked"] = api["GET /api/referrals"] = {"items": [_waiting()], "texts": {}}
    ui_page.click('[data-referral="sent"]')
    ui_page.wait_for_selector(".referral-waiting")
    assert _sent(calls, "/api/referrals/2/asked") == [{"person_id": 4}]


def test_nobody_here_sends_the_job_back(ui_page):
    api, calls = _start(ui_page, [_item()], [_card()])
    ui_page.click(".referral summary")
    api["POST /api/referrals/2/end"] = api["GET /api/referrals"] = {"items": [], "texts": {}}
    ui_page.click('[data-referral="nobody"]')
    ui_page.wait_for_selector(".referrals", state="hidden")
    assert _sent(calls, "/api/referrals/2/end") == [{"reason": "nobody"}]


def test_a_waiting_job_is_not_offered_in_the_queue(ui_page):
    waiting = {"id": 2, "state": "waiting", "link": None, "by": None, "name_agreed": False}
    _, calls = _start(ui_page, [_item(referral=waiting), _item(id=8, title="Other")], [_waiting()],
                      **{"POST /api/queue/open-next": (202, {})})
    assert ui_page.locator('.ready-queue-item[data-id="7"]').count() == 0
    assert ui_page.locator('[data-section="prepared"] .ready-queue-more').is_hidden()
    ui_page.click('[data-action="open-next"]')
    ui_page.wait_for_timeout(300)
    assert _sent(calls, "/api/queue/open-next")


def test_reply_needs_a_link_or_the_persons_agreement(ui_page):
    api, calls = _start(ui_page, [], [_waiting()])
    ui_page.click(".referral summary")
    form = ui_page.locator(".referral-reply form")
    assert form.is_hidden()
    ui_page.click('[data-referral="yes"]')
    assert form.is_visible()
    assert ui_page.evaluate("document.activeElement.id") == "referral-link-2-4"
    ui_page.click('.referral-reply [data-referral="save"]')
    assert "tick that they agreed" in ui_page.locator(".ready-queue-error").inner_text()
    assert not _sent(calls, "/api/referrals/2/reply")
    ui_page.check(".referral-agreed input")
    api["POST /api/referrals/2/reply"] = {"items": [], "texts": {}}
    ui_page.click('.referral-reply [data-referral="save"]')
    ui_page.wait_for_timeout(300)
    assert _sent(calls, "/api/referrals/2/reply") == [
        {"person_id": 4, "kind": "referred", "link": None, "name_agreed": True}]


@pytest.mark.parametrize("accept", [True, False])
def test_already_submitted_asks_first(ui_page, accept):
    _, calls = _start(ui_page, [], [_waiting()], **{"POST /api/referrals/2/reply": {"items": []}})
    ui_page.on("dialog", lambda d: d.accept() if accept else d.dismiss())
    ui_page.click(".referral summary")
    ui_page.click('[data-referral="submitted"]')
    ui_page.wait_for_timeout(300)
    assert bool(_sent(calls, "/api/referrals/2/reply")) is accept


def test_reminder_question_and_closed_job(ui_page):
    cards = [{**_waiting("decide"), "id": 1}, {**_waiting("remind"), "id": 2},
             {**_waiting("gone"), "id": 3, "reason": "The posting is closed."}]
    _, calls = _start(ui_page, [], cards)
    for summary in ui_page.locator(".referral summary").all():
        summary.click()
    assert ui_page.locator(".referral-decide [data-referral=wait]").is_visible()
    assert ui_page.input_value("#referral-follow_up-2-4") == "Hi again"
    assert "The posting is closed." in ui_page.locator(".referral-gone").inner_text()
    ui_page.click(".referral-remind [data-referral=reminded]")
    ui_page.wait_for_timeout(300)
    assert _sent(calls, "/api/referrals/2/reminded")


def test_a_referred_job_opens_through_the_link_and_can_be_undone(ui_page):
    referral = {"id": 2, "state": "referred", "link": "https://x.example/r", "by": "Sam",
                "name_agreed": True}
    _, calls = _start(ui_page, [_item(referral=referral, app_can_fill=False)], [])
    row = ui_page.locator(".ready-queue-item")
    assert "Referral link from Sam" in row.inner_text() and "agreed to be named" in row.inner_text()
    assert row.locator('[data-action="own"]').is_visible()
    assert row.locator('[data-action="open"], [data-action="referral"]').count() == 0
    ui_page.on("dialog", lambda d: d.accept())
    row.locator('[data-action="drop-referral"]').click()
    ui_page.wait_for_timeout(300)
    assert _sent(calls, "/api/referrals/2/end") == [{"reason": "without"}]


def test_ask_for_any_job_from_its_row(ui_page):
    api, calls = _start(ui_page, [_item()], [])
    api["POST /api/queue/7/referral"] = api["GET /api/referrals"] = {"items": [_card()], "texts": {}}
    ui_page.click('[data-action="referral"]')
    ui_page.wait_for_selector(".referral[open]")
    assert _sent(calls, "/api/queue/7/referral")


def test_own_messages_in_spanish(ui_page):
    _, calls = _start(ui_page, [_item()], [_card()], locale="es",
                      **{"PUT /api/referrals/texts": {"message": "x", "follow_up": "y"}})
    assert "Pide primero" in ui_page.locator("#referrals-title").inner_text()
    ui_page.click(".referral-texts summary")
    assert ui_page.input_value("#referral-text-message") == "Hi {name}"
    ui_page.fill("#referral-text-message", "Hola {name}")
    ui_page.click('[data-referral="save_texts"]')
    ui_page.wait_for_timeout(300)
    assert _sent(calls, "/api/referrals/texts") == [
        {"message": "Hola {name}", "follow_up": "Again {name}"}]
    shown = ui_page.locator("#ready-queue-root").inner_text()
    assert "referrals." not in shown and "ready-queue." not in shown
