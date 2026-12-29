"""Regression tests for the findings of the TASK-032 security reviews."""

# ruff: noqa: F811  (imported fixtures are used as parameters)

from __future__ import annotations

import json
import re
import shutil
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest

from applyflow.employer_page import is_employer_page
from db.answers_store import AnswersStore
from db.database import Database
from tests.ui_harness import open_ui, show_screen, ui_browser, ui_page  # noqa: F401

ROOT = Path(__file__).resolve().parent.parent


# -- the employer's own page --------------------------------------------------------

ITEM = SimpleNamespace(platform="greenhouse", board_id="Acme", external_id="42",
                       apply_url="https://www.acme.example/careers?gh_jid=42")


@pytest.mark.parametrize("url", [
    "https://job-boards.greenhouse.io/acme/jobs/42",
    "https://boards.greenhouse.io/Acme/jobs/42/confirmation",
    "https://job-boards.eu.greenhouse.io/acme/jobs/42?x=1",
    "https://job-boards.greenhouse.io/embed/job_app?for=acme&token=42",
    "https://acme.example/jobs/42/thanks",
    "https://www.acme.example/anything",
])
def test_employer_pages(url):
    assert is_employer_page(url, ITEM)


@pytest.mark.parametrize("url", [
    "https://job-boards.greenhouse.io/other/jobs/42",
    "https://job-boards.greenhouse.io/acme/jobs/43/confirmation",
    "https://job-boards.greenhouse.io/acme",
    "https://job-boards.greenhouse.io/embed/job_app?for=other&token=42",
    "https://mail.example/inbox",
    "https://acme.example.evil.example/careers",
    "about:blank",
    "",
])
def test_other_pages(url):
    assert not is_employer_page(url, ITEM)


def test_a_greenhouse_apply_url_does_not_open_other_boards():
    item = SimpleNamespace(platform="greenhouse", board_id="acme", external_id="42",
                           apply_url="https://job-boards.greenhouse.io/acme/jobs/42")
    assert not is_employer_page("https://job-boards.greenhouse.io/other/jobs/1", item)


