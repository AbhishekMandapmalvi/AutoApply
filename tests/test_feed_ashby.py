"""Ashby feed reader (#138), on saved real responses."""

from __future__ import annotations

import json
import logging

import pytest

from core.clock import FakeClock
from core.request_guard import (
    ChallengeBlocked,
    GuardResponse,
    RequestFailed,
    RequestGuard,
    ResponseTooLarge,
)
from monitor.feeds import ashby
from monitor.models import BoardNotFound, FeedFormatError, Platform
from tests.real_fixtures import fixture_path, load_fixture

FEED = "https://api.ashbyhq.com/posting-api/job-board/linear"


def raw(name: str) -> bytes:
    return fixture_path("ashby", name).read_bytes()


class FakeGuard:
    def __init__(self, content: bytes = b"", *, headers=None, error=None,
                 not_modified: bool = False) -> None:
        self.content = content
        self.headers = headers or {}
        self.error = error
        self.not_modified = not_modified
        self.calls: list[tuple[str, dict]] = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        if self.error:
            raise self.error
        return GuardResponse(304 if self.not_modified else 200, url, self.headers,
                             self.content, self.not_modified)


def fetch(body, board: str = "linear"):
    content = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
    return ashby.create_reader(FakeGuard(content)).fetch(board)


def job(**changes):
    base = dict(load_fixture("ashby", "jobs_linear")["jobs"][0])
    base.update(changes)
    return base


@pytest.mark.parametrize("name", ["jobs_linear", "jobs_notion"])
def test_real_feed_parses_into_records(name):
    board = name.removeprefix("jobs_")
    jobs = load_fixture("ashby", name)["jobs"]

    result = fetch(raw(name), board)

    assert [r.posting_id for r in result.postings] == [j["id"] for j in jobs]
    for record, source in zip(result.postings, jobs, strict=True):
        assert record.platform is Platform.ASHBY
        assert record.board_id == board
        assert record.title == source["title"].strip()
        assert record.url == source["jobUrl"]
        assert record.apply_url == source["applyUrl"]
        names = [source["location"], *(s["location"] for s in source["secondaryLocations"])]
        assert record.location == "; ".join(dict.fromkeys(n.strip() for n in names))
        assert record.department == source["department"].strip()
        assert record.remote == source["isRemote"]
        assert record.description_text == source["descriptionPlain"].strip()
        assert record.published_at.endswith("Z") and len(record.published_at) == 20
        assert record.updated_at is None
        assert record.salary_text is None
    assert not result.not_modified


def test_published_at_is_converted_to_utc():
    result = fetch({"jobs": [job(publishedAt="2026-03-01T01:30:00.500+02:00")]})

    assert result.postings[0].published_at == "2026-02-28T23:30:00Z"


@pytest.mark.parametrize("value", [None, "soon", "0001-01-01T00:00:00+05:00"])
def test_unreadable_date_is_left_empty(value):
    assert fetch({"jobs": [job(publishedAt=value)]}).postings[0].published_at is None


def test_date_without_zone_is_taken_as_utc():
    result = fetch({"jobs": [job(publishedAt="2026-03-01T01:30:00")]})

    assert result.postings[0].published_at == "2026-03-01T01:30:00Z"


def test_html_copy_is_dropped_while_parsing():
    parsed = json.loads(raw("jobs_linear"), object_hook=ashby._drop_html_copy)

    assert all("descriptionHtml" not in j for j in parsed["jobs"])


def test_html_is_used_when_there_is_no_plain_text():
    html = "<h1>Role</h1><p>Build &amp; ship <b>things</b></p><ul><li>One</li></ul>"

    result = fetch({"jobs": [job(descriptionPlain="", descriptionHtml=html)]})

    assert result.postings[0].description_text == "Role\nBuild & ship things\nOne"


def test_unlisted_postings_are_not_shown():
    result = fetch({"jobs": [job(isListed=False, id="hidden"), job(id="shown")]})

    assert [r.posting_id for r in result.postings] == ["shown"]


def test_optional_fields_may_be_missing():
    minimal = {"id": "a", "title": "T", "jobUrl": "https://jobs.ashbyhq.com/x/a",
               "team": "Core", "isRemote": None}

    record = fetch({"jobs": [minimal]}).postings[0]

    assert record.apply_url == record.url
    assert record.department == "Core"
    assert (record.location, record.description_text) == ("", "")
    assert record.remote is None and record.published_at is None


def test_empty_board_is_empty_and_logged(caplog):
    with caplog.at_level(logging.INFO, logger=ashby.__name__):
        result = fetch({"jobs": [], "apiVersion": "1"})

    assert result.postings == ()
    assert "no listed postings" in caplog.text


def test_truncated_response_raises_at_any_cut(caplog):
    body = raw("jobs_linear").rstrip()

    for cut in (0, 1, len(body) // 3, len(body) // 2, len(body) - 1):
        with pytest.raises(FeedFormatError):
            fetch(body[:cut])
    assert "ashby feed rejected" in caplog.text


@pytest.mark.parametrize("body", [
    b"<html><body>Sorry</body></html>",
    b"\xff\xfe\x00",
    b"[" * 100_000,
    [],
    {},
    {"jobs": None},
    {"jobs": ["x"]},
], ids=["html", "not-utf8", "deeply-nested", "array", "no-jobs", "jobs-null", "job-not-object"])
def test_wrong_shape_raises(body):
    with pytest.raises(FeedFormatError):
        fetch(body)


@pytest.mark.parametrize("changes", [
    {"id": ""},
    {"title": None},
    {"jobUrl": ""},
    {"jobUrl": "javascript:alert(1)"},
    {"applyUrl": "http://[bad"},
])
def test_one_bad_posting_fails_the_whole_board(changes):
    with pytest.raises(FeedFormatError):
        fetch({"jobs": [job(), job(**changes)]})


def test_request_goes_through_the_guard_with_generous_limits():
    guard = FakeGuard(raw("jobs_linear"), headers={"etag": '"2"', "last-modified": "later"})

    result = ashby.create_reader(guard).fetch("linear", etag='"1"', last_modified="before")

    assert guard.calls == [(FEED, {"etag": '"1"', "last_modified": "before",
                                   "timeout": 90.0, "max_bytes": 32 * 1024 * 1024})]
    assert (result.etag, result.last_modified) == ('"2"', "later")


def test_not_modified_keeps_the_validators():
    guard = FakeGuard(not_modified=True)

    result = ashby.create_reader(guard).fetch("linear", etag='"1"', last_modified="before")

    assert result.not_modified and result.postings == ()
    assert (result.etag, result.last_modified) == ('"1"', "before")


def test_board_name_cannot_change_the_path():
    guard = FakeGuard(b'{"jobs": []}')

    ashby.create_reader(guard).fetch("a b/../c?x")

    assert guard.calls[0][0].endswith("/job-board/a%20b%2F..%2Fc%3Fx")


@pytest.mark.parametrize("board", ["", ".", ".."])
def test_unusable_board_name_is_not_requested(board):
    guard = FakeGuard()

    with pytest.raises(BoardNotFound):
        ashby.create_reader(guard).fetch(board)
    assert guard.calls == []


def test_unknown_board_raises_and_is_logged(caplog):
    guard = FakeGuard(error=RequestFailed("HTTP 404", 404))

    with pytest.raises(BoardNotFound):
        ashby.create_reader(guard).fetch("nobody")
    assert "board not found" in caplog.text


@pytest.mark.parametrize("error", [
    RequestFailed("HTTP 500", 500),
    ResponseTooLarge("too large", 200),
    ChallengeBlocked("human check"),
])
def test_other_guard_errors_pass_through(error):
    with pytest.raises(type(error)) as raised:
        ashby.create_reader(FakeGuard(error=error)).fetch("linear")
    assert raised.value is error


def test_with_the_real_guard_and_the_saved_robots_answer():
    """api.ashbyhq.com answers 401 for robots.txt, which allows the feed."""
    seen: list[str] = []

    def transport(url, headers, timeout, max_bytes):
        seen.append(url)
        if url.endswith("/robots.txt"):
            return 401, {}, raw("robots_api")
        return 200, {}, raw("jobs_linear")

    guard = RequestGuard(transport=transport, clock=FakeClock(),
                         resolve_host=lambda host: ["93.184.216.34"])

    result = ashby.create_reader(guard).fetch("linear")

    assert len(result.postings) == 5
    assert seen == ["https://api.ashbyhq.com/robots.txt", FEED]
