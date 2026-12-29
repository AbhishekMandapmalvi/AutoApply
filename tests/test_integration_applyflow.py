"""#174: a saved Greenhouse posting -> answers -> queue -> real browser -> evidence.

The posting's saved question list and saved application page are used. The page's
own scripts were not saved, so its selects are imitated by the script of the
preparer's tests, and a few lines here stand in for what the site does on Submit.
"""

# ruff: noqa: F401, F811  (imported fixtures are used as parameters)

from __future__ import annotations

import webbrowser

from tests.integration_harness import no_network, world
from tests.real_fixtures import load_fixture
from tests.test_preparer_greenhouse import scripted_page
from tests.ui_harness import show_screen, ui_browser, ui_page

GH = "https://boards-api.greenhouse.io/v1/boards"
QUESTIONS = load_fixture("greenhouse", "job_questions_figma")
JOB = QUESTIONS["id"]
FORM_URL = f"https://job-boards.greenhouse.io/figma/jobs/{JOB}"
CONFIRMED_URL = f"{FORM_URL}/confirmation"
LOCATION = "Springfield, Illinois, United States"
CONFIRMATION = "<!doctype html><title>Sent</title><body><h1>Thank you for applying.</h1>"
LISTING_URL = "https://job-boards.greenhouse.io/figma"
LISTING = "<!doctype html><title>Jobs</title><body><h1>Open positions</h1>"

# Every way the form could be sent is recorded; the site then moves on.
SITE_SUBMIT = """
window.__submits = [];
document.addEventListener('click', e => {
  if (e.target.closest('button[type=submit], input[type=submit]')) window.__submits.push('click');
}, true);
document.addEventListener('keydown', e => {
  if (e.key === 'Enter') window.__submits.push('enter'); }, true);
const send = how => { window.__submits.push(how);
  location.assign(window.__after || location.pathname + '/confirmation'); };
document.addEventListener('submit', e => { e.preventDefault(); send('submit'); }, true);
HTMLFormElement.prototype.submit = () => send('submit()');
HTMLFormElement.prototype.requestSubmit = () => send('requestSubmit()');
// The imitated selects do not fill the hidden inputs the real ones are checked by.
document.getElementById('application-form').noValidate = true;
"""
SUBMIT = 'form#application-form button[type="submit"]'


def _serve(world, *, anthropic: bool = False) -> None:
    lists = {"figma": QUESTIONS}
    if anthropic:
        lists["anthropic"] = load_fixture("greenhouse", "job_questions_anthropic")
    for board, questions in lists.items():
        job = {
            "id": questions["id"], "title": "Software Engineer",
            "location": {"name": "San Francisco, CA"}, "updated_at": questions["updated_at"],
            "absolute_url": f"https://job-boards.greenhouse.io/{board}/jobs/{questions['id']}",
        }
        world.web.serve(f"{GH}/{board}/jobs", {"jobs": [job]})
        world.web.serve(f"{GH}/{board}/jobs?content=true", {"jobs": [job]})
        world.web.serve(f"{GH}/{board}/jobs/{questions['id']}?questions=true", questions)
    world.site.pages[FORM_URL] = scripted_page(SITE_SUBMIT)
    world.site.pages[CONFIRMED_URL] = CONFIRMATION


def _start(world, **serve) -> None:
    _serve(world, **serve)
    world.configure(["Software Engineer"])
    world.start()
    world.add_company("Figma", "https://job-boards.greenhouse.io/figma")
    if serve.get("anthropic"):
        world.add_company("Anthropic", "https://job-boards.greenhouse.io/anthropic")
    count = 2 if serve.get("anthropic") else 1
    world.until(lambda: len([c for c in world.coverage().values() if c]) == count, "coverage")


def _value(item: dict):
    options = {o["label"]: o["value"] for o in item["options"]}
    if options:
        for label in ("Open to Either", "Yes", "By October 2027 or sooner"):
            if label in options:
                return options[label]
        value = next(iter(options.values()))
        return [value] if item["field_type"] == "multi_select" else value
    if item["field_type"] == "number":
        return 6
    known = {"First Name": "Jane", "Last Name": "Doe", "Email": "jane@example.com",
             "Phone": "5550100", "Location": LOCATION,
             "LinkedIn Profile": "https://linkedin.com/in/example"}
    return known.get(item["question"], "A written answer")


def _answer_rest(world) -> None:
    for _ in range(100):
        items = world.get("/api/needs-answer?limit=200")["items"]
        item = next((i for i in items if i["field_type"] not in ("file", "unsupported")), None)
        if item is None:
            break
        body = {"question_key": item["question_key"], "value": _value(item)}
        if item["category"] == "legal":
            body["company"] = item["postings"][0]["company_name"]
        world.post("/api/needs-answer/answer", body)
    else:
        raise AssertionError("questions keep coming back")
    # The page also asks for the phone's country, which the question list leaves
    # out: the owner's saved profile has it. Importing adds only what is missing.
    world.post("/api/answers/import", {})


def _items(world) -> dict[str, dict]:
    return {i["company"]: i for i in world.get("/api/queue")["items"]}


def _queued(world, company: str = "Figma") -> dict:
    return world.until(lambda: _items(world).get(company), f"{company} in the queue")


def _wait_state(world, state: str, *, tick: float = 0.0) -> dict:
    def reached():
        world.clock.advance(tick)
        item = _items(world)["Figma"]
        return item if item["state"] == state else None

    return world.until(reached, f"state {state}")


def _in_page(world, script: str):
    return world.services.browser.run(lambda page: page.evaluate(script), reopen=False)


def _owner_submits(world) -> None:
    world.services.browser.run(lambda page: page.click(SUBMIT), reopen=False)


def _applications(world) -> list[dict]:
    return world.get("/api/applications")


def _open_and_fill(world, item: dict) -> dict:
    world.post(f"/api/queue/{item['id']}/open", {"auto_advance": False}, 202)
    return _wait_state(world, "ready")


def _ready_to_open(world) -> dict:
    _start(world)
    _answer_rest(world)
    return _queued(world)


def test_posting_to_evidence(world, ui_page):
    _start(world, anthropic=True)
    assert world.get("/api/queue")["total"] == 0          # gaps: nothing is ready

    # The owner answers two questions on the screen ...
    seen = world.open_dashboard(ui_page)
    show_screen(ui_page, "needs-answer")
    rows = ui_page.locator("li.needs-answer-item")
    authorized = rows.filter(has_text="Are you legally authorized to work in the United States?")
    authorized.locator("select").first.select_option(label="Yes")
    authorized.locator('button[type="submit"]').click()
    authorized.wait_for(state="detached")
    why = rows.filter(has_text="Why do you want to join Figma?")
    why.locator("textarea").fill("Because of the work.\nAnd the people.")
    why.locator('button[type="submit"]').click()
    why.wait_for(state="detached")
    # ... and the rest through the same endpoints.
    _answer_rest(world)

    # A legal text that is not approved keeps its posting out of the queue.
    _queued(world)
    pending = world.get("/api/legal?status=pending")
    assert pending and {a["employer"] for a in pending} == {"Anthropic"}
    world.post("/api/queue/refresh")
    assert set(_items(world)) == {"Figma"}
    for approval in pending:
        world.post(f"/api/legal/{approval['id']}/approve", {"text_hash": approval["text_hash"]})
    _queued(world, "Anthropic")

    item = _open_and_fill(world, _items(world)["Figma"])
    assert (item["reason_code"], item["unfilled"], item["human_check"]) == (None, [], None), \
        item["unfilled"]

    # The form holds the stored answers, and nobody has sent it.
    values = _in_page(world, """() => ({
        first: document.getElementById('first_name').value,
        email: document.getElementById('email').value,
        resume: [...document.getElementById('resume').files].map(f => f.name),
        chosen: [...document.querySelectorAll('.select__single-value')].map(n => n.textContent),
        why: [...document.querySelectorAll('textarea')].map(t => t.value),
        submits: window.__submits })""")
    assert (values["first"], values["email"]) == ("Jane", "jane@example.com")
    assert values["resume"] in (["resume.pdf"], [])       # the page may replace the input
    assert "Because of the work.\nAnd the people." in values["why"]
    assert {"Yes", "Open to Either"} <= set(values["chosen"])
    assert values["submits"] == []
    for _ in range(3):
        world.socketio.sleep(1.1)                          # the watcher keeps looking
    assert _in_page(world, "window.__submits") == []
    assert ("GET", CONFIRMED_URL) not in world.site.visits
    assert _applications(world) == []

    _owner_submits(world)
    applied = _wait_state(world, "applied")
    assert applied["submitted_by"] == "owner" and applied["application_id"]

    proof = world.get(f"/api/queue/{item['id']}/evidence")["items"]
    assert [(e["kind"], e["has_screenshot"], e["url"]) for e in proof] == [
        ("confirmation", True, CONFIRMED_URL)]
    assert "Thank you for applying" in proof[0]["confirmation_text"]
    shot = world.api.get(f"/api/queue/{item['id']}/evidence/{proof[0]['id']}/screenshot")
    assert shot.status_code == 200 and shot.data.startswith(b"\x89PNG")

    records = _applications(world)
    assert [(a["company"], a["status"]) for a in records] == [("Figma", "applied")]
    postings = world.get("/api/postings")["items"]
    assert {p["company_name"]: p["decision"] for p in postings}["Figma"] == "applied"
    world.until(lambda: any(name == "queue_updated" and data["state"] == "applied"
                            for name, data in world.received()), "the applied event")

    # The screens show it.
    show_screen(ui_page, "queue")
    ui_page.locator('[data-section="applied"] li').first.wait_for()
    show_screen(ui_page, "applications")
    ui_page.locator("#screen-applications").get_by_text("Figma").first.wait_for()
    assert seen["console"] == [] and seen["failed"] == [], seen
    assert all(url.startswith("https://job-boards.greenhouse.io/")
               for _, url in world.site.visits if url not in world.site.blocked)


def test_no_confirmation_is_unknown_and_a_retry_can_succeed(world):
    item = _ready_to_open(world)
    del world.site.pages[FORM_URL]                        # the site cannot be reached
    world.post(f"/api/queue/{item['id']}/open", {"auto_advance": False}, 202)
    failed = _wait_state(world, "failed")
    assert failed["reason_code"] == "prepare_failed" and failed["reason"]
    # Recorded just after the state changes.
    world.until(lambda: [a["status"] for a in _applications(world)] == ["failed"],
                "the record of the failure")

    world.site.pages[FORM_URL] = scripted_page(SITE_SUBMIT)
    # Submit leads back to the job list: no confirmation.
    world.site.pages[FORM_URL] = scripted_page(f"window.__after = '{LISTING_URL}';" + SITE_SUBMIT)
    world.site.pages[LISTING_URL] = LISTING
    world.post(f"/api/queue/{item['id']}/retry")
    _open_and_fill(world, item)
    _owner_submits(world)
    unknown = _wait_state(world, "unknown", tick=5.0)
    assert unknown["reason_code"] == "no_confirmation" and unknown["reason"]
    assert world.get(f"/api/queue/{item['id']}/evidence")["items"] == []
    assert [a["status"] for a in _applications(world)] == ["unknown"]
    assert world.services.applications.is_applied("greenhouse", str(JOB)) is False

    world.site.pages[FORM_URL] = scripted_page(SITE_SUBMIT)
    world.post(f"/api/queue/{item['id']}/retry")
    _open_and_fill(world, item)
    _owner_submits(world)
    _wait_state(world, "applied")
    assert [a["status"] for a in _applications(world)] == ["applied"]   # one row, not three


def test_restart_while_the_form_waits_for_the_owner(world):
    item = _ready_to_open(world)
    _open_and_fill(world, item)

    world.stop()
    world.start()

    after = _wait_state(world, "unknown")
    assert after["reason_code"] == "restarted" and after["reason"]
    assert [a["status"] for a in _applications(world)] == ["unknown"]

    world.post(f"/api/queue/{item['id']}/retry")
    _open_and_fill(world, item)
    _owner_submits(world)
    _wait_state(world, "applied")
    assert [a["status"] for a in _applications(world)] == ["applied"]


def test_own_browser_route_for_a_platform_the_app_leaves_to_the_owner(world, monkeypatch):
    feed = load_fixture("ashby", "jobs_linear")
    world.web.serve("https://api.ashbyhq.com/posting-api/job-board/linear", feed)
    opened: list[str] = []
    monkeypatch.setattr(webbrowser, "open", lambda url, *a, **k: opened.append(url) or True)
    world.configure([job["title"] for job in feed["jobs"][:1]])
    world.start()
    world.add_company("Linear", "https://jobs.ashbyhq.com/linear")
    world.post("/api/answers", {"kind": "standing", "question": "Work Authorization",
                                "value": "Yes", "value_type": "text",
                                "category": "eligibility"}, 201)

    item = _queued(world, "Linear")
    assert item["state"] == "prepared"
    world.post("/api/queue/open-next", None, 409)          # never opened in the app's window

    sheet = world.get(f"/api/queue/{item['id']}/answer-sheet")
    assert sheet["questions_known"] is False and sheet["apply_url"] == item["apply_url"]
    assert sheet["resume"]["name"] == "resume.pdf"
    assert opened == []                                    # only the owner opens the page
    world.post(f"/api/queue/{item['id']}/answer-sheet/open")
    assert opened == [item["apply_url"]]
    assert _applications(world) == []                      # opening is not applying

    world.post(f"/api/queue/{item['id']}/answer-sheet/applied")
    records = _applications(world)
    assert [(a["company"], a["platform"], a["status"]) for a in records] == [
        ("Linear", "ashby", "applied")]
    proof = world.get(f"/api/queue/{item['id']}/evidence")["items"]
    assert [e["kind"] for e in proof] == ["owner_statement"]
    decided = [p for p in world.get("/api/postings")["items"] if p["decision"] == "applied"]
    assert len(decided) == 1
    assert world.site.visits == []                         # the app's browser never started
