"""The one resume: upload, preview, replace, remove (#239)."""

# ruff: noqa: F401, F811  (imported fixtures are used as parameters)

from __future__ import annotations

import io
from types import SimpleNamespace

import pytest
from docx import Document
from flask import Flask
from pypdf import PdfWriter

import routes.resume
from answers.resume_file import MAX_BYTES, ResumeFile, clean_name
from config import settings
from core.i18n import t
from tests.test_protected_files_ui import serve_files
from tests.ui_harness import open_ui, show_screen, ui_browser, ui_page


def pdf(pages: int = 1, password: str | None = None, owner: str | None = None) -> bytes:
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(200, 200)
    if password is not None:
        writer.encrypt(password, owner, algorithm="RC4-128")
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def docx() -> bytes:
    out = io.BytesIO()
    Document().save(out)
    return out.getvalue()


@pytest.fixture
def world(tmp_path, monkeypatch):
    """The real routes and files over a temporary data folder."""
    monkeypatch.setattr(settings, "get_data_dir", lambda: tmp_path)
    monkeypatch.setattr(routes.resume, "get_data_dir", lambda: tmp_path)
    monkeypatch.setattr(settings, "_check_keyring", lambda: False)
    settings.save_config(settings.AppConfig(
        profile={"first_name": "A", "last_name": "B", "email": "a@example.com",
                 "phone": "0", "city": "C", "state": "S", "bio": "bio"},
        search_criteria={"job_titles": ["x"], "locations": ["y"]},
    ))
    app = Flask(__name__)
    app.register_blueprint(routes.resume.resume_bp)
    found = SimpleNamespace(
        client=app.test_client(), data=tmp_path, events=[], sent=set(), open_item=None,
        resume=ResumeFile(settings.load_config))
    app.extensions["autoapply"] = SimpleNamespace(
        resume=found.resume,
        applications=SimpleNamespace(uses_resume=lambda path: path in found.sent),
        queue_store=SimpleNamespace(active=lambda: found.open_item),
        bus=SimpleNamespace(publish=lambda topic, payload: found.events.append(topic)),
    )
    found.upload = lambda name, data: found.client.post(
        "/api/resume", data={"file": (io.BytesIO(data), name)})
    return found


# -- what employers receive ---------------------------------------------------

@pytest.mark.parametrize("name, data", [("Ada Example CV.pdf", pdf()), ("Résumé.DOCX", docx())],
                         ids=["pdf", "docx"])
def test_the_same_bytes_and_name_are_sent(world, name, data):
    response = world.upload(name, data)
    assert response.status_code == 200
    path = world.resume.path()                       # what the form fillers attach
    assert path.read_bytes() == data
    assert path.stem == name.rsplit(".", 1)[0]
    shown = response.get_json()["resume"]
    assert shown == world.client.get("/api/resume").get_json()["resume"]
    assert shown["name"] == path.name and shown["size"] == len(data)
    assert shown["can_preview"] is name.endswith(".pdf")
    served = world.client.get("/api/resume/file")
    assert served.data == data
    assert served.mimetype == routes.resume.MIME_TYPES[path.suffix]
    assert world.events == ["answers_changed"]


@pytest.mark.parametrize("given, kept", [
    ("CV.PDF", "CV.pdf"),
    ("../../config.pdf", "config.pdf"),
    ("C:\\Users\\x\\My CV.pdf", "My CV.pdf"),
    ('a<b>:"|?*.pdf', "ab.pdf"),
    ("...pdf", "resume.pdf"),
    ("NUL.pdf", "resume NUL.pdf"),
    ("x" * 300 + ".docx", "x" * 100 + ".docx"),
])
def test_file_names(given, kept):
    assert clean_name(given) == kept


# -- refused files ------------------------------------------------------------

@pytest.mark.parametrize("name, data, code", [
    ("cv.txt", b"text", "resume_type"),
    ("cv", b"text", "resume_type"),
    ("cv.pdf", b"", "resume_empty"),
    ("cv.pdf", b"%PDF-1.4" + b"x" * MAX_BYTES, "resume_too_large"),
    ("cv.pdf", b"<html>not a pdf</html>", "resume_unreadable"),
    ("cv.pdf", pdf()[:60], "resume_unreadable"),
    ("cv.pdf", pdf(0), "resume_unreadable"),
    ("cv.pdf", pdf(password="secret"), "resume_unreadable"),
    ("cv.pdf", docx(), "resume_unreadable"),
    ("cv.docx", pdf(), "resume_unreadable"),
], ids=["text", "no-type", "empty", "large", "html", "cut-off", "no-pages", "password",
        "docx-as-pdf", "pdf-as-docx"])
def test_a_refused_file_leaves_the_current_resume(world, name, data, code):
    world.upload("good.pdf", pdf())
    before = world.resume.path()
    response = world.upload(name, data)
    assert (response.status_code, response.get_json()["code"]) == (400, code)
    assert response.get_json()["error"] == t(f"common.errors.{code}")
    assert world.resume.path() == before and before.exists()


def test_a_pdf_that_only_restricts_editing_is_accepted(world):
    assert world.upload("cv.pdf", pdf(password="", owner="owner")).status_code == 200


def test_no_file_no_setup_and_a_full_disk(world, monkeypatch):
    assert world.client.post("/api/resume").status_code == 400

    def full(*args):
        raise OSError("full")

    monkeypatch.setattr(routes.resume, "save_upload", full)
    response = world.upload("cv.pdf", pdf())
    assert (response.status_code, response.get_json()["code"]) == (500, "resume_not_saved")
    (world.data / "config.json").unlink()
    assert world.upload("cv.pdf", pdf()).get_json()["code"] == "config_not_found"
    assert world.client.delete("/api/resume").status_code == 200


# -- replacing and removing ---------------------------------------------------

def test_replacing_deletes_an_unused_file(world):
    world.upload("cv.pdf", pdf())
    first = world.resume.path()
    world.upload("cv.pdf", pdf(2))
    assert world.resume.path() != first and not first.exists()


def test_a_sent_or_open_resume_is_kept(world):
    for pages, keep in ((1, "sent"), (2, "open"), (3, "")):
        world.upload("cv.pdf", pdf(pages))
        path = world.resume.path()
        world.sent = {str(path)} if keep == "sent" else set()
        world.open_item = object() if keep == "open" else None
        world.upload("other.pdf", pdf(pages + 5))
        assert path.exists() is bool(keep), keep


def test_the_same_file_again_changes_nothing(world):
    world.upload("cv.pdf", pdf())
    path = world.resume.path()
    world.upload("cv.pdf", pdf())
    assert world.resume.path() == path and path.exists()


def test_remove(world):
    world.upload("cv.pdf", pdf())
    path = world.resume.path()
    assert world.client.delete("/api/resume").get_json() == {"resume": None, "problem": None}
    assert not path.exists()
    assert world.client.get("/api/resume/file").status_code == 404


def test_an_older_default_resume_keeps_working(world):
    old = world.data / "default_resume.pdf"
    old.write_bytes(pdf())
    config = settings.load_config()
    config.profile.fallback_resume_path = str(old)
    settings.save_config(config)
    assert world.client.get("/api/resume").get_json()["resume"]["name"] == "default_resume.pdf"
    old.unlink()
    assert world.client.get("/api/resume").get_json() == {
        "resume": None, "problem": "resume_invalid"}


def test_a_file_outside_the_data_folder_is_never_deleted(world, tmp_path_factory):
    own = tmp_path_factory.mktemp("own") / "cv.pdf"
    own.write_bytes(pdf())
    config = settings.load_config()
    config.profile.fallback_resume_path = str(own)
    settings.save_config(config)
    world.client.delete("/api/resume")
    assert own.exists()


def test_applications_store_knows_its_resumes(tmp_path):
    from db.applications_store import ApplicationsStore
    from db.connection import connect
    from db.database import Database

    Database(tmp_path / "a.db")
    store = ApplicationsStore(tmp_path / "a.db", None)
    assert store.uses_resume("cv.pdf") is False
    with connect(tmp_path / "a.db") as conn:
        conn.execute(
            "INSERT INTO applications (external_id, platform, job_title, company, apply_url, "
            "match_score, status, applied_at, updated_at, resume_path) "
            "VALUES ('1', 'x', 'Role', 'Example', '', 0, 'applied', '', '', 'cv.pdf')")
    assert store.uses_resume("cv.pdf") is True


# -- the screen ---------------------------------------------------------------

SHOWN = {"resume": {"name": "Ada CV.pdf", "size": 20_480, "added_at": "2026-03-13T14:17:00Z",
                    "can_preview": True}, "problem": None}
NONE = {"resume": None, "problem": None}


def choose(page, name="cv.pdf"):
    page.set_input_files("#resume-file-input",
                         {"name": name, "mimeType": "application/pdf", "buffer": pdf()})


def test_the_screen_shows_the_exact_file(ui_page):
    open_ui(ui_page, {"GET /api/resume": SHOWN})
    serve_files(ui_page, {"/api/resume/file": ("application/pdf", pdf(), "Ada CV.pdf")})
    show_screen(ui_page, "resume")
    frame = ui_page.wait_for_selector(".resume-preview-frame")
    assert frame.get_attribute("src").startswith("blob:")
    assert ui_page.inner_text(".resume-name") == "Ada CV.pdf"
    assert ui_page.inner_text(".resume-added") == "Added on March 13, 2026, 20 KB"
    assert ui_page.inner_text("#resume-upload") == "Replace resume"


def test_upload_from_an_empty_screen_and_remove(ui_page):
    api = {"GET /api/resume": NONE, "POST /api/resume": SHOWN, "DELETE /api/resume": NONE,
           "GET /api/resume/file": (500, {})}
    calls = open_ui(ui_page, api)
    show_screen(ui_page, "resume")
    ui_page.wait_for_selector(".resume-empty:not(.hidden)")
    assert not ui_page.is_visible("#resume-remove")
    choose(ui_page)
    ui_page.wait_for_selector(".resume-file:not(.hidden)")
    assert ui_page.inner_text("#screen-resume-status") == "Resume saved."
    ui_page.wait_for_selector(".resume-preview .text-danger")
    ui_page.once("dialog", lambda d: d.dismiss())
    ui_page.click("#resume-remove")
    assert not [c for c in calls if c[0] == "DELETE"]
    ui_page.once("dialog", lambda d: d.accept())
    ui_page.click("#resume-remove")
    ui_page.wait_for_selector(".resume-empty:not(.hidden)")
    assert ui_page.inner_text("#resume-upload") == "Upload resume"


def test_a_refused_upload_says_why_and_keeps_the_resume(ui_page):
    docx_shown = {"resume": {**SHOWN["resume"], "name": "Ada.docx", "can_preview": False},
                  "problem": None}
    open_ui(ui_page, {"GET /api/resume": docx_shown, "POST /api/resume": (
        400, {"error": "This file cannot be opened.", "code": "resume_unreadable"})})
    show_screen(ui_page, "resume")
    ui_page.wait_for_selector(".resume-preview .text-muted")
    choose(ui_page)
    ui_page.wait_for_function("document.querySelector('.resume-error').textContent !== ''")
    assert ui_page.inner_text(".resume-error") == "This file cannot be opened."
    assert ui_page.inner_text(".resume-name") == "Ada.docx"
    assert ui_page.is_enabled("#resume-upload")


def test_a_missing_file_is_reported(ui_page):
    open_ui(ui_page, {"GET /api/resume": {"resume": None, "problem": "resume_invalid"}})
    show_screen(ui_page, "resume")
    ui_page.wait_for_function("document.querySelector('.resume-error').textContent !== ''")
    assert "Upload it again" in ui_page.inner_text(".resume-error")


def test_the_dashboard_step_opens_the_screen(ui_page):
    open_ui(ui_page, {"GET /api/resume": NONE, "GET /api/dashboard": {"next_step": "add_resume"}})
    ui_page.click(".dashboard-next button")
    ui_page.wait_for_selector("#screen-resume:not(.hidden) .resume-empty:not(.hidden)")
