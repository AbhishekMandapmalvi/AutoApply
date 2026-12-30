"""Postings screen (TASK-032, #144) against a fake API with the SAD section 6 shapes."""

# ruff: noqa: F401, F811  (file-level: imported fixtures are used as parameters)
from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.ui_harness import emit, open_ui, show_screen, ui_browser, ui_page

ROOT = Path(__file__).resolve().parent.parent


def posting(pid: int, **changes) -> dict:
    item = {
        "id": pid, "company_id": 1, "company_name": f"Company {pid}", "title": f"Role {pid}",
        "location": "Remote", "apply_url": f"https://jobs.example.com/{pid}/apply",
        "url": f"https://jobs.example.com/{pid}", "published_at": "2026-01-02T10:00:00Z",
        "first_seen_at": f"2026-01-0{min(pid, 9)}T00:00:00Z", "closed_at": None,
        "state": "seen", "decision": "none", "score": 80,
    }
    item.update(changes)
    return item


class FakeApi(dict):
    """The postings and applications endpoints over an in-memory list."""

    def __init__(self, postings: list[dict]):
        super().__init__()
        self.postings = postings
        for state in ("open", "new"):
            for limit in (50, 100):
                self[f"GET /api/postings?matching=true&decision=none&state={state}"
                     f"&limit={limit}&offset=0"] = self._list(state, limit)
        self["POST /api/postings/seen"] = self._seen
        self["POST /api/applications"] = self._apply
        for p in postings:
            self[f"POST /api/postings/{p['id']}/dismiss"] = self._decide(p, "dismissed")
            self[f"POST /api/postings/{p['id']}/restore"] = self._decide(p, "none")

    def _list(self, state, limit):
        def answer(_body):
            found = [p for p in self.postings
                     if p["state"] in (["new", "seen"] if state == "open" else [state])
                     and p["decision"] == "none"]
            found.sort(key=lambda p: p["first_seen_at"], reverse=True)
            return {"items": found[:limit], "total": len(found), "new_count": 0}
        return answer

    def _seen(self, body):
        for p in self.postings:
            if p["id"] in body["ids"]:
                p["state"] = "seen"
        return {"updated": len(body["ids"])}

    def _apply(self, body):
        for p in self.postings:
            if p["id"] == body["posting_id"]:
                p["decision"] = "applied"
        return (201, {"id": 1})

    def _decide(self, p, decision):
        def answer(_body):
            p["decision"] = decision
            return dict(p)
        return answer


def start(page, postings, **kwargs):
    api = FakeApi(postings)
    calls = open_ui(page, api, **kwargs)
    show_screen(page, "postings")
    if postings:
        page.wait_for_selector(".postings-item")
    return api, calls


def row(page, pid):
    return page.locator(f'.postings-item[data-posting-id="{pid}"]')


def focused_label(page):
    return page.evaluate("document.activeElement.getAttribute('aria-label')")


def test_lists_fields_newest_first_with_safe_apply_link(ui_page):
    start(ui_page, [posting(1), posting(2, state="new", published_at=None)])
    ids = ui_page.locator(".postings-item").evaluate_all(
        "els => els.map(e => e.dataset.postingId)")
    assert ids == ["2", "1"]
    text = row(ui_page, 1).inner_text()
    for expected in ("Company 1", "Role 1", "Remote", "Published", "2026", "80 of 100"):
        assert expected in text
    assert "Publish time not given" in row(ui_page, 2).inner_text()
    link = row(ui_page, 1).locator("a.postings-apply")
    assert link.get_attribute("href") == "https://jobs.example.com/1/apply"
    assert link.get_attribute("target") == "_blank"
    assert link.get_attribute("rel") == "noopener noreferrer"


def test_text_is_not_markup_and_non_web_links_are_hidden(ui_page):
    start(ui_page, [posting(1, title="<img src=x onerror=alert(1)>",
                            apply_url="javascript:alert(1)", url="")])
    assert row(ui_page, 1).locator("img").count() == 0
    assert row(ui_page, 1).locator(".postings-title").inner_text().startswith("<img")
    assert row(ui_page, 1).locator("a.postings-apply").is_hidden()


def test_new_postings_are_marked_seen_once_and_keep_their_badge(ui_page):
    api, calls = start(ui_page, [posting(1), posting(2, state="new")])
    ui_page.wait_for_function("!document.querySelector('.postings-summary.hidden')")
    emit(ui_page, "postings_updated", {"company_id": 1, "new": 0, "updated": 0, "closed": 0})
    ui_page.wait_for_timeout(300)
    assert [c[2] for c in calls if c[1] == "/api/postings/seen"] == [{"ids": [2]}]
    assert row(ui_page, 2).locator(".postings-badge").is_visible()
    assert row(ui_page, 1).locator(".postings-badge").is_hidden()


def test_socket_event_updates_list_and_keeps_focus(ui_page):
    api, _ = start(ui_page, [posting(1)])
    row(ui_page, 1).locator('[data-role="dismiss"]').focus()
    api.postings.append(posting(2))
    emit(ui_page, "postings_updated", {"company_id": 1, "new": 1, "updated": 0, "closed": 0})
    row(ui_page, 2).wait_for()
    assert focused_label(ui_page) == "Dismiss: Role 1 at Company 1"


def test_polling_updates_list_without_socket_events(ui_page):
    ui_page.clock.install()
    api, _ = start(ui_page, [posting(1)])
    api.postings.append(posting(2))
    ui_page.clock.run_for(10_500)
    row(ui_page, 2).wait_for()
    api.postings[0]["state"] = "closed"
    ui_page.clock.run_for(10_500)
    row(ui_page, 1).wait_for(state="detached")


def test_mark_applied_by_keyboard(ui_page):
    api, calls = start(ui_page, [posting(1), posting(2)])
    ui_page.once("dialog", lambda dialog: dialog.accept())
    row(ui_page, 2).locator('[data-role="applied"]').focus()
    ui_page.keyboard.press("Enter")
    row(ui_page, 2).wait_for(state="detached")
    assert ("POST", "/api/applications", {"posting_id": 2}) in calls
    assert focused_label(ui_page) == "Mark applied: Role 1 at Company 1"
    assert "Marked as applied" in ui_page.inner_text("#screen-postings-status")


def test_mark_applied_cancelled_sends_nothing(ui_page):
    _, calls = start(ui_page, [posting(1)])
    ui_page.once("dialog", lambda dialog: dialog.dismiss())
    row(ui_page, 1).locator('[data-role="applied"]').click()
    assert not [c for c in calls if c[1] == "/api/applications"]
    assert row(ui_page, 1).count() == 1


def test_dismiss_then_undo(ui_page):
    _, calls = start(ui_page, [posting(1)])
    row(ui_page, 1).locator('[data-role="dismiss"]').focus()
    ui_page.keyboard.press("Space")
    row(ui_page, 1).wait_for(state="detached")
    assert ui_page.locator(".postings-empty").is_visible()
    ui_page.locator(".postings-notice button").click()
    row(ui_page, 1).wait_for()
    assert ("POST", "/api/postings/1/restore", None) in calls


def test_server_error_is_shown_and_row_stays(ui_page):
    api, _ = start(ui_page, [posting(1)])
    api["POST /api/postings/1/dismiss"] = (404, {"error": "Not found.", "code": "not_found"})
    row(ui_page, 1).locator('[data-role="dismiss"]').click()
    ui_page.wait_for_selector(".postings-notice.postings-error")
    assert "Not found." in ui_page.inner_text(".postings-notice")
    assert row(ui_page, 1).count() == 1


def test_show_more(ui_page):
    start(ui_page, [posting(i) for i in range(1, 61)])
    assert ui_page.locator(".postings-item").count() == 50
    ui_page.locator(".postings-more").click()
    ui_page.wait_for_function("document.querySelectorAll('.postings-item').length === 60")
    assert ui_page.locator(".postings-more").is_hidden()


def test_empty_list_in_spanish(ui_page):
    start(ui_page, [], locale="es")
    ui_page.wait_for_selector(".postings-empty:not(.hidden)")
    assert "No hay ofertas" in ui_page.inner_text("#postings-root")


@pytest.mark.parametrize("locale", ["en", "es"])
def test_every_key_used_exists(locale):
    import re

    strings = json.loads(
        (ROOT / "static/locales" / locale / "postings.json").read_text(encoding="utf-8"))
    source = (ROOT / "static/js/postings.js").read_text(encoding="utf-8")
    prefs = strings.pop("prefs")                     # of the section above the filters
    page = Path("templates/index.html").read_text(encoding="utf-8")
    assert '"postings.intro"' in page
    assert set(re.findall(r"'postings\.([a-z_]+)'", source)) | {"intro"} == set(strings)
    script = Path("static/js/job-preferences.js").read_text(encoding="utf-8")
    assert set(re.findall(r"postings\.prefs\.([a-z_]+)", page + script)) == set(prefs)
