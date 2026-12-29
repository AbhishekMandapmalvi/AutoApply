"""Files behind the API token are fetched with it, never linked to (#205).

A link, ``<iframe src>`` or ``window.open`` on an ``/api/`` address sends no
token, so the harness here answers 401 to any file request without one.
"""

# ruff: noqa: F401, F811  (imported fixtures are used as parameters)

from __future__ import annotations

import re

from tests.ui_harness import ORIGIN, ROOT, open_ui, show_screen, ui_browser, ui_page

PDF = b"%PDF-1.4\n%%EOF\n"
SAVED_PAGE = (
    "<!DOCTYPE html><html><body><h1>Saved description</h1>"
    "<img src=x onerror=\"parent.__ran = 'handler'\">"
    "<script>parent.__ran = 'script'</script></body></html>"
)
APPLICATION = {
    "id": 1, "job_title": "Role", "company": "Example", "platform": "greenhouse",
    "status": "applied", "resume_path": "r.pdf", "description_path": "d.html",
}
API = {
    "GET /api/applications": [APPLICATION],
    "GET /api/applications/1": APPLICATION,
    "GET /api/applications/1/events": [],
}


def serve_files(page, files: dict[str, tuple[str, bytes, str]]) -> None:
    """``{path: (content type, body, file name)}``, served only with the token."""
    def handle(route) -> None:
        path = route.request.url.removeprefix(ORIGIN).split("?")[0]
        if route.request.headers.get("authorization") != "Bearer ui-test-token":
            route.fulfill(status=401, body="{}", content_type="application/json")
            return
        content_type, body, name = files[path]
        route.fulfill(status=200, body=body, content_type=content_type,
                      headers={"Content-Disposition": f'inline; filename="{name}"'})

    page.route(lambda url: url.removeprefix(ORIGIN).split("?")[0] in files, handle)


def test_no_script_or_template_links_to_an_api_address():
    bad = re.compile(r"""(href|src)\s*=\s*["'`]/api/|window\.open\(\s*["'`]/api/""")
    files = [*(ROOT / "static" / "js").glob("*.js"), ROOT / "templates" / "index.html"]
    assert [f.name for f in files if bad.search(f.read_text(encoding="utf-8"))] == []


def test_resume_and_csv_download_with_the_token(ui_page):
    open_ui(ui_page, API)
    serve_files(ui_page, {
        "/api/applications/1/resume": ("application/pdf", PDF, "cv.pdf"),
        "/api/applications/export": ("text/csv", b"a,b\n", "applications.csv"),
    })
    show_screen(ui_page, "applications")
    for selector, name in (("#applications-body [data-resume-id]", "cv.pdf"),
                           ("#export-csv", "applications.csv")):
        with ui_page.expect_download() as download:
            ui_page.click(selector)
        assert download.value.suggested_filename == name


def test_saved_description_is_shown_without_script_rights(ui_page):
    open_ui(ui_page, API)
    serve_files(ui_page, {"/api/applications/1/description":
                          ("text/html", SAVED_PAGE.encode(), "d.html")})
    show_screen(ui_page, "applications")
    ui_page.click("#applications-body tr td:nth-child(2)")
    ui_page.click("#app-detail-content [data-description-id]")
    frame = ui_page.wait_for_selector("#app-detail-description iframe")
    assert frame.get_attribute("sandbox") == ""
    assert frame.content_frame().inner_text("h1") == "Saved description"
    assert ui_page.evaluate("window.__ran || null") is None
    ui_page.click("#app-detail-content [data-description-id]")
    assert ui_page.query_selector("#app-detail-description iframe") is None


def test_library_resume_is_previewed_and_downloaded(ui_page):
    open_ui(ui_page, {"GET /api/resumes/7": {"id": 7, "resume_pdf_exists": True}})
    serve_files(ui_page, {"/api/resumes/7/pdf": ("application/pdf", PDF, "resume_7.pdf")})
    show_screen(ui_page, "resumes")
    ui_page.evaluate("window.viewResume(7)")
    with ui_page.expect_download() as download:
        ui_page.click("#resume-detail-content [onclick^='downloadResume']")
    assert download.value.suggested_filename == "resume_7.pdf"
    ui_page.click("#resume-detail-content [onclick^='previewResumePdf']")
    frame = ui_page.wait_for_selector("#resume-pdf-container iframe")
    assert frame.get_attribute("src").startswith("blob:")


def test_a_failed_download_is_reported(ui_page):
    open_ui(ui_page, {**API, "GET /api/applications/1/resume": (404, {})})
    show_screen(ui_page, "applications")
    ui_page.click("#applications-body [data-resume-id]")
    ui_page.wait_for_selector("#applications-body [role='alert']")
