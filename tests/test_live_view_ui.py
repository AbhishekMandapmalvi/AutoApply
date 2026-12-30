"""Live view on the Apply page (#252)."""
# ruff: noqa: F401, F811

from __future__ import annotations

from tests.ui_harness import emit, open_ui, show_screen, ui_browser, ui_page

_ITEM = {"id": 7, "company": "Example", "title": "Engineer", "state": "ready",
         "platform": "greenhouse", "app_can_fill": True, "helper_can_fill": True, "unfilled": [], "hold": None,
         "reason": None, "reason_code": None, "human_check": None, "apply_url": "https://x.example/1"}
_FRAME = {"seq": 3, "image": "", "width": 500, "height": 400, "links": [],
          "file_asked": False, "window": False}


def _start(page, state="ready", **more):
    item = {**_ITEM, "state": state, **more}
    api = {"GET /api/queue": {"items": [item], "total": 1, "counts": {state: 1}, "active_id": 7},
           "GET /api/apply-method": {"method": "app_browser", "explained": True},
           "POST /api/queue/window": lambda body: {"shown": body["shown"]}}
    calls = open_ui(page, api)
    show_screen(page, "queue")
    page.wait_for_function("document.querySelectorAll('.ready-queue-item').length > 0")
    return api, calls


def _sent(page, name):
    return [data for n, data in page.evaluate("window.__uiSent || []") if n == name]


def _events(page):
    return [event for batch in _sent(page, "live_input") for event in batch]


def test_mouse_and_keyboard_go_to_the_form(ui_page):
    _start(ui_page)
    box = ui_page.locator(".live-view-stage")
    assert box.is_visible() and _sent(ui_page, "live_watch")[0]["w"] > 300
    ui_page.locator("#live-view-keys").click(position={"x": 5, "y": 5})
    assert _events(ui_page) == []                       # nothing to click on yet
    emit(ui_page, "live_frame", _FRAME)
    assert _sent(ui_page, "live_seen") == [3]

    size = box.bounding_box()
    ui_page.mouse.click(size["x"] + size["width"] / 2, size["y"] + size["height"] / 4)
    ui_page.keyboard.type("Hi")
    ui_page.keyboard.press("Tab")                       # stays in the form
    ui_page.keyboard.press("Control+a")
    down = next(e for e in _events(ui_page) if e["t"] == "down")
    assert abs(down["x"] - 250) < 3 and abs(down["y"] - 100) < 3
    pressed = [e["key"] for e in _events(ui_page) if e["t"] == "key"]
    assert pressed == ["H", "i", "Tab", "a"]
    ui_page.evaluate("""() => {
        const data = new DataTransfer(); data.setData('text/plain', 'pasted');
        document.getElementById('live-view-keys').dispatchEvent(
            new ClipboardEvent('paste', {clipboardData: data, bubbles: true, cancelable: true}));
    }""")
    assert _events(ui_page)[-1] == {"t": "text", "text": "pasted"}
    ui_page.keyboard.press("F6")
    assert ui_page.evaluate("document.activeElement.id") == "live-view-enter"
    ui_page.keyboard.press("Enter")                     # and back in
    assert ui_page.evaluate("document.activeElement.id") == "live-view-keys"
    assert "F6" in ui_page.locator("#live-view-keys").get_attribute("aria-label")


def test_no_input_while_the_form_is_being_filled(ui_page):
    _start(ui_page, "preparing")
    emit(ui_page, "live_frame", _FRAME)
    assert ui_page.locator("#live-view-keys").is_disabled()
    assert "filling" in ui_page.locator(".live-view-note").inner_text()
    ui_page.locator(".live-view-stage").click(force=True)
    assert _events(ui_page) == []


def test_window_links_and_file_dialogs(ui_page):
    _, calls = _start(ui_page)
    emit(ui_page, "live_frame", {**_FRAME, "file_asked": True,
                                 "links": ["https://x.example/policy", "javascript:alert(1)"]})
    links = ui_page.locator(".live-view-extras a")
    assert links.count() == 1 and links.get_attribute("href") == "https://x.example/policy"
    assert "another file" in ui_page.locator(".live-view-extras").inner_text()
    ui_page.click("#live-view-window")
    ui_page.wait_for_function("document.getElementById('live-view-keys').disabled")
    assert ("POST", "/api/queue/window", {"shown": True}) in calls


def test_hidden_when_no_form_is_open(ui_page):
    _start(ui_page, "prepared")
    assert ui_page.locator(".live-view").is_hidden()
    assert _sent(ui_page, "live_watch") == []


def test_a_rejected_form_can_still_be_corrected(ui_page):
    _start(ui_page, "failed", reason_code="validation_error", reason="The form has an error.")
    assert ui_page.locator(".live-view").is_visible()
