"""Check the real-fixture manifest against the saved files."""

from __future__ import annotations

import re
from datetime import date
from urllib.robotparser import RobotFileParser

import pytest

from tests.real_fixtures import (
    CAPTURED,
    FIXTURE_ROOT,
    fixture_path,
    load_fixture,
    load_manifest,
)

NOT_CAPTURED = "not captured: rules"
MAX_BYTES = 200 * 1024
USER_AGENT = "job-feed-probe/0.1"
UNLISTED = {"manifest.json", "README.md", ".gitattributes"}
FIELDS = {
    "platform", "name", "status", "file", "url", "captured",
    "http_status", "robots", "notes",
}

ENTRIES = load_manifest()
SAVED = [e for e in ENTRIES if e["status"] == CAPTURED]


def _id(entry):
    return f"{entry['platform']}/{entry['name']}"


def _is_robots(entry):
    return entry["name"].startswith("robots_")


def test_keys_are_unique():
    keys = [_id(e) for e in ENTRIES]
    assert len(keys) == len(set(keys))


@pytest.mark.parametrize("entry", ENTRIES, ids=_id)
def test_entry_records_url_date_and_rule_check(entry):
    assert set(entry) == FIELDS
    assert entry["status"] in (CAPTURED, NOT_CAPTURED)
    assert entry["url"].startswith("https://")
    date.fromisoformat(entry["captured"])
    host = entry["url"].split("/")[2]
    assert entry["robots"]["url"] == f"https://{host}/robots.txt"
    assert isinstance(entry["robots"]["http_status"], int)
    assert entry["robots"]["result"]


@pytest.mark.parametrize("entry", SAVED, ids=_id)
def test_captured_file_exists_loads_and_is_small(entry):
    path = fixture_path(entry["platform"], entry["name"])
    assert entry["file"].startswith(f"{entry['platform']}/{entry['name']}.")
    assert 0 < path.stat().st_size < MAX_BYTES
    load_fixture(entry["platform"], entry["name"])


def test_every_file_is_listed():
    on_disk = {
        p.relative_to(FIXTURE_ROOT).as_posix()
        for p in FIXTURE_ROOT.rglob("*")
        if p.is_file() and p.name not in UNLISTED
    }
    assert on_disk == {e["file"] for e in SAVED}


def test_entries_not_captured_have_no_file():
    skipped = [e for e in ENTRIES if e["status"] == NOT_CAPTURED]
    assert skipped
    for entry in skipped:
        assert entry["file"] is None
        assert entry["http_status"] is None
        assert entry["robots"]["result"] == "disallowed"
        with pytest.raises(LookupError):
            load_fixture(entry["platform"], entry["name"])


def test_unknown_fixture_raises():
    with pytest.raises(LookupError):
        load_fixture("greenhouse", "no_such_fixture")


@pytest.mark.parametrize("entry", [e for e in SAVED if not _is_robots(e)], ids=_id)
def test_fetched_path_is_allowed_by_saved_rules(entry):
    rules = next(e for e in SAVED if e["url"] == entry["robots"]["url"])
    assert rules["http_status"] == entry["robots"]["http_status"]
    if rules["http_status"] != 200:
        # RFC 9309: a 4xx answer means no rules are available.
        assert 400 <= rules["http_status"] < 500
        return
    parser = RobotFileParser()
    parser.parse(load_fixture(rules["platform"], rules["name"]).splitlines())
    assert parser.can_fetch(USER_AGENT, entry["url"])


@pytest.mark.parametrize("entry", SAVED, ids=_id)
def test_no_personal_data_or_third_party_keys(entry):
    text = fixture_path(entry["platform"], entry["name"]).read_text(encoding="utf-8")
    addresses = re.findall(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)*\.[A-Za-z]{2,}", text)
    assert all(a.endswith("redacted@example.com") for a in addresses), addresses
    assert not re.search(r"Client IP:</strong>\s*\d", text)
    # Google API and reCAPTCHA keys, Turnstile site keys, client tokens, JWTs.
    assert not re.search(
        r"AIza[\w-]{30}|\b6L[\w-]{38}\b|\b0x4AAAA[\w-]{10}|\bpub[0-9a-f]{32}|eyJ[\w-]{20,}\.",
        text,
    )


def test_question_lists_cover_every_field_type():
    seen = set()
    for entry in SAVED:
        if not entry["name"].startswith("job_questions_"):
            continue
        job = load_fixture(entry["platform"], entry["name"])
        questions = job["questions"] + (job.get("location_questions") or [])
        for section in job.get("compliance") or []:
            questions += section["questions"]
        seen.update(field["type"] for q in questions for field in q["fields"])
    assert seen >= {
        "input_text",
        "input_file",
        "input_hidden",
        "textarea",
        "multi_value_single_select",
        "multi_value_multi_select",
    }
