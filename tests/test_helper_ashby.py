"""Ashby forms filled in by the helper extension (#258), on pages with Ashby's real markup."""
# ruff: noqa: F401, F811

from __future__ import annotations

from dataclasses import replace

import pytest

from applyflow.employer_page import is_employer_page
from applyflow.helper import HelperService, clean_field
from tests import ashby_pages as ashby
from tests.test_helper_extension import App, Queue, helper_context, resume
from tests.test_preparer_greenhouse import Stored

JOB = "https://jobs.ashbyhq.com/example/11111111-2222"
URL = JOB + "/application"
PLACES = ["Springfield, Illinois, United States", "Springfield, Missouri, United States"]
STATES = [f"State {n}" for n in range(12)]
TERMS = "I agree to the terms"


def _queue(resume, answers, **more):
    queue = Queue(resume, Stored(answers), **more)
    queue.item = replace(queue.item, platform="ashby", board_id="example",
                         external_id="11111111-2222", apply_url=URL)
    return queue


def _field(path, kind="text", label="Question", **more):
    return clean_field({"id": path, "kind": kind, "label": label, **more})


# -- the rules --------------------------------------------------------------------------


@pytest.mark.parametrize("url", [URL, JOB, URL + "?utm=x", "https://jobs.ashbyhq.com/EXAMPLE/11111111-2222"])
def test_the_posting_s_own_pages(url, resume):
    assert is_employer_page(url, _queue(resume, {}).item)


@pytest.mark.parametrize("url", [
    "https://jobs.ashbyhq.com/other/11111111-2222/application",
    "https://jobs.ashbyhq.com/example/9/application", "https://jobs.ashbyhq.com/example",
    URL + "/more", "https://ashbyhq.com/example/11111111-2222", "https://evil.test/",
])
def test_no_answers_for_any_other_page(url, resume):
    helper = HelperService(_queue(resume, {"email": "a@example.test"}))
    with pytest.raises(ValueError):
        helper.answers(1, url, [_field("_systemfield_email", label="Email")])
    with pytest.raises(ValueError):
        helper.finished(1, url, "Success", [], True)
    assert helper.queue.applied == []


def test_only_ashby_s_success_message_counts(resume):
    helper = HelperService(_queue(resume, {}))
    assert helper.finished(1, URL, "Thank you for applying.", []) is False   # just some text
    assert helper.finished(1, URL, " ", [], True) is False
    assert helper.queue.applied == []
    assert helper.finished(1, URL, "Bis bald!", [], True) is True
    assert helper.queue.applied == [("Bis bald!", URL)]


def test_ashby_s_success_mark_means_nothing_for_greenhouse(resume):
    queue = Queue(resume, Stored({}))
    assert HelperService(queue).finished(1, queue.item.apply_url, "Hello", [], True) is False


def test_a_single_box_needs_the_owner_s_approval(resume):
    box = _field("q1", "checkbox_group", "Privacy", options=[TERMS], required=True)
    plan = HelperService(_queue(resume, {"q1": [TERMS]})).answers(1, URL, [box])
    assert plan["actions"] == [] and plan["left"] == [{"id": "q1", "label": "Privacy"}]


def test_what_is_kept_for_the_company_s_other_jobs(resume):
    learned = []
    helper = HelperService(_queue(resume, {}), lambda company, e: learned.extend(e))
    fields = [_field("q1", label="Favourite tool"), _field("_systemfield_name", label="Name"),
              _field("q2", label="Phone", type="tel"), _field("q3", "select", "City", type="place"),
              _field("q4", "select", "Gender", options=["A", "B"], demographic=True),
              _field("q5", "unsupported", "Start date"), _field("q6", "file", "Cover letter")]
    assert helper.answers(1, URL, fields)["keep"] == ["q1"]
    helper.finished(1, URL, "Success", [(f, "x") for f in fields[:5]], True)
    assert [(q.label, v) for q, v in learned] == [("Favourite tool", "x")]


# -- in a browser -----------------------------------------------------------------------


class AshbyApp(App):
    url, headers = URL, ashby.HEADERS

    def open_form(self):
        frame = self.open()
        assert self.outside == []
        return frame


def _form(**more):
    return ashby.page(
        ashby.text("_systemfield_name", "Name"),
        ashby.text("_systemfield_email", "Email", kind="email"), ashby.resume(),
        ashby.text("q-phone", "Phone Number", kind="tel"),
        ashby.long_text("q-why", "Why us?", description="Short is fine"),
        ashby.yes_no("q-right", "Can you work here?"), ashby.yes_no("q-visa", "Need a visa?"),
        ashby.choices("q-one", "Pick one", ["Red", "Green", "Blue"]),
        ashby.combobox("q-state", "Pick a state", STATES),
        ashby.choices("q-many", "Pick several", ["C", "Go", "Rust"], several=True),
        ashby.combobox("_systemfield_location", "Location", PLACES, lookup=True),
        ashby.date("q-start", "Start date"),
        ashby.choices("q-terms", "Terms", [TERMS], several=True),
        ashby.text("q-extra", "Anything else?", required=False), **more)


ANSWERS = {
    "_systemfield_name": "Ada Example", "email": "ada@example.test", "phone": "+1 217 555 0100",
    "q-why": "Because.", "q-right": True, "q-visa": False, "q-one": "Green", "q-state": "State 7",
    "q-many": ["C", "Rust"], "location": "Springfield, IL", "q-terms": [TERMS],
}


def _pressed(frame, path):
    return frame.evaluate("""p => [...document.querySelectorAll(`[data-field-path="${p}"] button`)]
        .filter(b => b.getAttribute('aria-pressed') === 'true').map(b => b.textContent)""", path)


def _ticked(frame, path):
    return frame.evaluate("""p => [...document.querySelectorAll(`[data-field-path="${p}"] input`)]
        .filter(i => i.checked).map(i => i.nextElementSibling.textContent)""", path)


def test_an_ashby_form_is_filled_in_inside_the_page(helper_context, resume):
    app = AshbyApp(helper_context, _queue(resume, ANSWERS), _form(
        survey=ashby.choices("_systemfield_eeoc_gender", "Gender", ["A", "B"], required=False)))
    frame = app.open_form()
    assert frame.input_value("#_systemfield_name") == "Ada Example"
    assert frame.input_value("#_systemfield_email") == "ada@example.test"
    assert frame.input_value("#q-phone") == "+1 217 555 0100"
    assert frame.input_value("#q-why") == "Because."
    assert frame.evaluate("window.__saved['q-why']") == "Because."       # the page took it over
    assert _pressed(frame, "q-right") == ["Yes"] and _pressed(frame, "q-visa") == ["No"]
    assert _ticked(frame, "q-one") == ["Green"] and _ticked(frame, "q-many") == ["C", "Rust"]
    combo = '[data-field-path="{}"] input'
    assert frame.input_value(combo.format("q-state")) == "State 7"
    assert frame.input_value(combo.format("_systemfield_location")) == PLACES[0]
    assert frame.locator(".ashby-application-form-input-file-item-name").inner_text() == "resume.pdf"
    assert app.queue.given == resume
    assert frame.evaluate("document.getElementById('autofill').files.length") == 0
    # Dates and unapproved terms stay with the owner; a voluntary question stays empty.
    assert app.page.locator(".helper-view-left li").all_inner_texts() == ["Start date", "Terms"]
    assert _ticked(frame, "_systemfield_eeoc_gender") == _ticked(frame, "q-terms") == []
    clicked = frame.evaluate("window.__clicks.map(c => c[0])")
    assert not [c for c in clicked if "submit" in c or "Upload" in c]
    assert app.queue.applied == [] and not any(p.endswith("finished") for p in app.posted)


def _submit(app, frame, status):
    frame.click(".ashby-application-form-submit-button")
    app.page.wait_for_function("""text => (document.querySelector('.helper-view-status')
        ?.textContent || '').includes(text)""", arg=status)


def test_the_owner_submits_and_ashby_s_success_message_is_recorded(helper_context, resume):
    learned = []
    app = AshbyApp(helper_context, _queue(resume, {"_systemfield_name": "Ada Example"}), _form(),
                   learn=lambda company, e: learned.extend(e))
    frame = app.open_form()
    frame.fill("#q-why", "Typed by the owner")
    frame.click('[data-field-path="q-visa"] [data-option="no"]')
    assert app.queue.applied == []
    _submit(app, frame, "confirmed")
    assert app.queue.applied == [("Success. Speak soon!", URL)]
    assert [(q.label, v) for q, v in learned] == [("Why us?", "Typed by the owner"),
                                                  ("Need a visa?", "No")]


def test_a_refusal_is_shown_and_never_recorded(helper_context, resume):
    app = AshbyApp(helper_context, _queue(resume, {}), _form(refuse=True))
    frame = app.open_form()
    _submit(app, frame, "did not accept")
    assert "possible spam" in app.page.locator(".helper-view-left").inner_text()
    assert app.queue.applied == [] and not any(p.endswith("finished") for p in app.posted)
    assert app.page.evaluate("JSON.parse(localStorage.autoapply_own_browser_asked)") == {}
