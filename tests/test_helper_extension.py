"""The helper extension (#254): the real extension in a real Chromium, on forms written for
the preparer's tests. Every outside request is answered here; nothing can be sent."""
# ruff: noqa: F401, F811

from __future__ import annotations

import json
import os
from dataclasses import replace
from types import SimpleNamespace

import pytest

from answers.models import MatchResult, MatchStatus
from applyflow.helper import EXTENSION_DIR, HelperService, clean_field, clean_fields
from applyflow.models import ItemState
from applyflow.preparers.greenhouse import _SCAN_JS
from tests.test_preparer_greenhouse import (
    FIGMA_ANSWERS,
    SPY,
    URL,
    Stored,
    _fake_classifier,
    _item,
    _listed,
    built_page,
    scripted_page,
)
from tests.ui_harness import _SOCKET_STUB, _serve_static, render_index

APP = "http://localhost:5000"
CONFIRMED = "<!DOCTYPE html><h1>Thank you for applying.</h1><p>We received it.</p>"
SENDS = """<script>document.querySelector('form').addEventListener('submit', e => {
  e.preventDefault(); window.__sent = true;
  setTimeout(() => { location.href = location.pathname + '/confirmation'; }, 100); });</script>"""

REPLACED = """<script>document.querySelector('form').addEventListener('submit', e => {
  e.preventDefault(); document.body.textContent = 'Something went wrong.'; });</script>"""


class Queue:
    """What HelperService uses of the queue."""

    def __init__(self, resume, stored, questions=None, approved=()):
        self.item = replace(_item(state=ItemState.PREPARED), apply_url=URL)
        self.applied: list = []
        self.given = None
        self.store = SimpleNamespace(get=lambda item_id: self.item)
        self.resume = SimpleNamespace(path=lambda: resume)
        self.applications = SimpleNamespace(is_applied=lambda p, e: bool(self.applied))
        self.coverage = SimpleNamespace(resolve=lambda q, company, form: stored.resolve(q))
        self.legal = SimpleNamespace(require=lambda company, text: SimpleNamespace(
            status="approved" if stored.is_approved(text) else "pending"))
        self._questions = lambda item: questions
        self.referrals = None

    def resolve(self, item, question, form=()):
        return self.coverage.resolve(question, item.company, form)

    def check_limit(self, item_id):
        pass

    def attached(self, item_id, resume):
        self.given = resume

    def confirmed_in_own_browser(self, item_id, text, url):
        self.applied.append((text, url))


def test_the_extension_asks_for_nothing_more_than_it_needs():
    manifest = json.loads((EXTENSION_DIR / "manifest.json").read_text(encoding="utf-8"))
    assert not {"permissions", "host_permissions", "externally_connectable"} & manifest.keys()
    app, form, ashby = manifest["content_scripts"]
    assert all(m.startswith(("http://localhost:50", "http://127.0.0.1:50"))
               for m in app["matches"])
    assert all(m.split("/")[2].endswith("greenhouse.io") for m in form["matches"])
    assert ashby["matches"] == ["https://jobs.ashbyhq.com/*"]
    code = "".join(p.read_text(encoding="utf-8") for p in EXTENSION_DIR.glob("*.js"))
    for forbidden in ("requestSubmit", ".submit(", "'Enter'", "chrome.storage", "fetch(",
                      "XMLHttpRequest", "innerHTML", "eval("):
        assert forbidden not in code


def test_both_browsers_read_a_form_the_same_way():
    assert _SCAN_JS.strip() in (EXTENSION_DIR / "scan.js").read_text(encoding="utf-8")


@pytest.mark.parametrize("raw", [
    None, [], {"id": "a"}, {"id": "a", "kind": "button"}, {"id": "", "kind": "text"},
    {"id": "a", "kind": "text", "label": 5}, {"id": "a", "kind": "select", "options": [1]},
    {"id": "a", "kind": "text", "label": "x" * 20_001},
])
def test_a_malformed_field_is_refused(raw):
    with pytest.raises(ValueError):
        clean_field(raw)


def test_too_many_fields_are_refused():
    with pytest.raises(ValueError):
        clean_fields([{"id": "a", "kind": "text"}] * 201)


@pytest.fixture
def resume(tmp_path):
    path = tmp_path / "resume.pdf"
    path.write_bytes(b"%PDF-1.4\n%%EOF\n")
    return path


def test_answers_go_only_to_the_posting_s_own_form(resume):
    helper = HelperService(Queue(resume, Stored({"first_name": "Ada"})))
    fields = clean_fields([{"id": "first_name", "kind": "text", "label": "First Name"}])
    assert helper.answers(1, URL, fields)["actions"] == [
        {"id": "first_name", "do": "text", "value": "Ada"}]
    for other in ("https://job-boards.greenhouse.io/other/jobs/6238015004",
                  "https://job-boards.greenhouse.io/figma/jobs/1", "https://evil.test/", ""):
        with pytest.raises(ValueError):
            helper.answers(1, other, fields)
        with pytest.raises(ValueError):
            helper.finished(1, other, "Thank you for applying", [])
    assert helper.queue.applied == []


def test_only_a_recognised_confirmation_is_recorded(resume):
    helper = HelperService(Queue(resume, Stored({})))
    assert helper.finished(1, URL, "This job is no longer open.", []) is False
    assert helper.finished(1, URL + "/confirmation", "  ", []) is False
    assert helper.queue.applied == []
    assert helper.finished(1, URL + "/confirmation", "Thank you for applying.", []) is True
    assert helper.queue.applied == [("Thank you for applying.", URL + "/confirmation")]


def test_a_code_field_is_neither_kept_nor_learned(resume):
    learned = []
    helper = HelperService(Queue(resume, Stored({})), lambda company, e: learned.extend(e))
    code = clean_field({"id": "security-input-0", "kind": "text", "label": "Security code",
                        "required": True})
    own = clean_field({"id": "question_1", "kind": "text", "label": "Favourite tool"})
    plan = helper.answers(1, URL, [code, own])
    assert plan["keep"] == ["question_1"] and plan["left"][0]["id"] == "security-input-0"
    helper.finished(1, URL, "Thank you for applying.", [(code, "1234"), (own, "Pen")])
    assert [(q.field_name, value) for q, value in learned] == [("question_1", "Pen")]


# -- in a browser -------------------------------------------------------------------


@pytest.fixture
def helper_context(tmp_path):
    sync_api = pytest.importorskip("playwright.sync_api")
    with sync_api.sync_playwright() as playwright:
        try:
            # The full Chromium: its small headless build has no extensions.
            context = playwright.chromium.launch_persistent_context(
                str(tmp_path / "profile"), channel="chromium", headless=True,
                viewport={"width": 1280, "height": 900},
                args=[f"--disable-extensions-except={EXTENSION_DIR}",
                      f"--load-extension={EXTENSION_DIR}"])
        except Exception as e:
            if os.environ.get("CI"):         # installed there: a skip would hide a fault
                raise
            pytest.skip(f"No browser with extensions: {str(e).splitlines()[0]}")
        yield context
        context.close()


class App:
    """The real page and the real HelperService around made-up data."""

    url, headers = URL, {}

    def __init__(self, context, queue, form, *, after=CONFIRMED, learn=None):
        self.queue, self.form, self.after = queue, form, after
        self.helper = HelperService(queue, learn)
        self.posted: list[str] = []
        self.outside: list[str] = []
        context.route("**/*", self.handle)
        self.page = context.new_page()
        self.page.set_default_timeout(20_000)

    def entry(self):
        state = "applied" if self.queue.applied else "prepared"
        return {"id": 1, "company": "Example", "title": "Role", "state": state,
                "platform": self.queue.item.platform, "app_can_fill": self.url == URL,
                "helper_can_fill": True, "unfilled": [], "hold": None,
                "reason": None, "reason_code": None, "human_check": None, "apply_url": self.url}

    def handle(self, route):
        url = route.request.url
        if url.startswith(APP):
            return self.app(route, url.removeprefix(APP).split("?")[0])
        if "socket.io" in url:
            return route.fulfill(body=_SOCKET_STUB, content_type="application/javascript")
        return self.site(route, url)

    def site(self, route, url):
        page = {self.url: self.form, self.url + "/confirmation": self.after}.get(url)
        if page is None:
            self.outside.append(url)
            return route.abort()
        return route.fulfill(body=page, headers={
            "Content-Type": "text/html; charset=utf-8", **self.headers})

    def app(self, route, path):
        if path == "/":
            return route.fulfill(body=render_index(), content_type="text/html; charset=utf-8")
        if path.startswith("/static/"):
            return _serve_static(route, path)
        body = {}
        if route.request.method == "POST":
            self.posted.append(path)
            body = route.request.post_data_json or {}
        if path == "/api/resume/file":
            return route.fulfill(body=self.queue.resume.path().read_bytes(),
                                 content_type="application/pdf")
        answer: object = {}
        if path == "/api/queue":
            entry = self.entry()
            answer = {"items": [entry], "total": 1, "counts": {entry["state"]: 1}}
        elif path == "/api/apply-method":
            answer = {"method": "helper", "explained": True}
        elif path == "/api/applications":
            answer = []
        elif path == "/api/helper":
            answer = {"folder": str(EXTENSION_DIR)}
        elif path.endswith("/helper/start"):
            answer = self.helper.start(1)
        elif path.endswith("/helper/answers"):
            answer = self.helper.answers(1, body["url"], clean_fields(body["fields"]))
        elif path.endswith("/helper/place"):
            answer = {"label": self.helper.place(1, clean_field(body["field"]), body["labels"])}
        elif path.endswith("/helper/finished"):
            answer = {"applied": self.helper.finished(1, body["url"], body["text"], [
                (clean_field(t["field"]), t["value"]) for t in body["typed"]], body["confirmed"])}
        return route.fulfill(body=json.dumps(answer), content_type="application/json")

    def load(self):
        """Open AutoApply once the browser has started the extension."""
        for _ in range(10):
            self.page.goto(APP + "/")
            if self.page.evaluate("""() => new Promise(done => {
                    addEventListener('message', e => {
                        if (e.data && e.data.type === 'pong') done(true); });
                    postMessage({autoapply: 'page', type: 'ping'}, location.origin);
                    setTimeout(() => done(false), 1000); })"""):
                return
        raise AssertionError("the extension did not start")

    def open(self):
        page = self.page
        page.add_init_script(SPY.replace("e.preventDefault();", ""))
        page.add_init_script("localStorage.setItem('autoapply_locale', 'en')")
        self.load()
        page.wait_for_selector("html[data-screens-ready]")
        page.click('#navbar [data-screen="queue"]')
        page.click('.ready-queue-item [data-action="helper"]')
        page.wait_for_function("""() => /Filled in|could not be/.test(
            document.querySelector('.helper-view-status')?.textContent || '')""", timeout=90_000)
        return next(f for f in page.frames if f.url.startswith(self.url))

    def status(self):
        return self.page.locator(".helper-view-status").inner_text()


def _single(frame, field):
    return frame.evaluate("""id => document.getElementById(id)
        .closest('.select__value-container').querySelector('.select__single-value')
        ?.textContent.trim() || null""", field)


def test_the_form_is_filled_in_like_in_the_app_s_browser(helper_context, resume):
    stored = Stored(FIGMA_ANSWERS)
    app = App(helper_context, Queue(resume, stored, _listed("job_questions_figma")),
              scripted_page())
    frame = app.open()
    assert "Filled in" in app.status()
    values = FIGMA_ANSWERS
    for name in ("first_name", "last_name", "email"):
        assert frame.input_value(f"#{name}") == values[name]
    assert frame.evaluate("document.getElementById('resume').files[0]?.name") == "resume.pdf"
    assert app.queue.given == resume
    if "location" in values:
        assert _single(frame, "candidate-location") == "Springfield, Illinois, United States"
    chosen = [q.field_name for q in _listed("job_questions_figma").questions
              if q.options and q.field_name in values and frame.locator(f"#{q.field_name}").count()]
    assert len(chosen) >= 6
    for name in chosen:
        wanted = "Yes" if values[name] is True else values[name]
        assert _single(frame, name) == wanted, name
    assert frame.evaluate("window.__submits") == []
    assert app.queue.applied == [] and not any(p.endswith("finished") for p in app.posted)


def test_boxes_lists_and_what_is_left(helper_context, resume):
    questions = _listed("job_questions_figma")
    app = App(helper_context, Queue(resume, Stored({"first_name": "Ada"}), questions),
              built_page(questions))
    frame = app.open()
    left = app.page.locator(".helper-view-left li").all_inner_texts()
    required = [q for q in questions.questions if q.required
                and q.field_name not in ("first_name", "resume")]
    assert frame.input_value("#first_name") == "Ada"
    assert len(left) == len(required) and "left for you" in app.status()
    assert frame.evaluate("window.__submits") == []


def test_the_owner_submits_and_the_confirmation_is_recorded(helper_context, resume):
    learned = []
    questions = _listed("job_questions_figma")
    app = App(helper_context, Queue(resume, Stored({"first_name": "Ada"}), questions),
              built_page(questions) + SENDS, learn=lambda company, e: learned.extend(e))
    frame = app.open()
    own = next(q for q in questions.questions if q.field_name.startswith("question_")
               and str(q.field_type) in ("text", "long_text"))
    frame.fill(f"#{own.field_name}", "Typed by the owner")
    assert app.queue.applied == []
    frame.click('button[type="submit"]')
    app.page.wait_for_function("""() => /confirmed/.test(
        document.querySelector('.helper-view-status')?.textContent || '')""")
    assert app.queue.applied[0][0].startswith("Thank you for applying.")
    assert [(q.field_name, v) for q, v in learned] == [(own.field_name, "Typed by the owner")]
    assert app.page.evaluate("JSON.parse(localStorage.autoapply_own_browser_asked)") == {}


def test_an_unknown_page_after_submit_is_left_to_the_owner(helper_context, resume):
    questions = _listed("job_questions_figma")
    app = App(helper_context, Queue(resume, Stored({}), questions),
              built_page(questions) + REPLACED)
    frame = app.open()
    frame.click('button[type="submit"]')
    app.page.wait_for_function("""() => /No confirmation/.test(
        document.querySelector('.helper-view-status')?.textContent || '')""")
    assert app.queue.applied == []
    app.page.wait_for_selector('[data-action="did-apply"]')


def test_a_form_in_its_own_tab_is_left_alone(helper_context, resume):
    questions = _listed("job_questions_figma")
    app = App(helper_context, Queue(resume, Stored({"first_name": "Ada"})), built_page(questions))
    app.load()
    app.page.goto(URL)
    app.page.wait_for_timeout(3500)
    assert app.page.input_value("#first_name") == "" and app.posted == []


def test_the_form_cannot_speak_for_the_extension(helper_context, resume):
    questions = _listed("job_questions_figma")
    forged = """<script>parent.postMessage({autoapply: 'helper', type: 'sent', values: []}, '*');
        parent.postMessage({autoapply: 'helper', type: 'gone', text: 'Thank you for applying.',
          url: location.href + '/confirmation'}, '*');</script>"""
    app = App(helper_context, Queue(resume, Stored({}), questions), built_page(questions) + forged)
    app.open()
    assert app.queue.applied == [] and "Filled in" in app.status()
