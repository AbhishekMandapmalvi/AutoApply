"""Greenhouse feed reader (#137), on saved real responses."""

from __future__ import annotations

import json
import logging

import pytest

from core.clock import FakeClock
from core.request_guard import (
    ChallengeBlocked,
    DisallowedByRules,
    RequestFailed,
    RequestGuard,
)
from monitor.feeds.greenhouse import GreenhouseReader, create_reader
from monitor.models import BoardNotFound, FeedFormatError, Platform
from tests.real_fixtures import load_fixture

FEED_URL = "https://boards-api.greenhouse.io/v1/boards/figma/jobs?content=true"


class FakeTransport:
    """Serves the real rules file, then the given feed answer."""

    def __init__(self, status=200, body=b"", headers=None, rules=None):
        self.answer = (status, headers or {}, body)
        self.rules = rules or load_fixture("greenhouse", "robots_api")
        self.requests: list[tuple[str, dict]] = []

    def __call__(self, url, headers, timeout, max_bytes):
        self.requests.append((url, dict(headers)))
        if url.endswith("/robots.txt"):
            return 200, {"Content-Type": "text/plain"}, self.rules.encode()
        return self.answer


def make_reader(transport):
    guard = RequestGuard(transport=transport, clock=FakeClock(),
                         resolve_host=lambda host: ["93.184.216.34"])
    return create_reader(guard)


def body_of(data) -> bytes:
    return json.dumps(data).encode()


def fetch(data, board="figma"):
    return make_reader(FakeTransport(body=body_of(data))).fetch(board)


@pytest.mark.parametrize("board", ["figma", "anthropic"])
def test_saved_feed_parses_every_job(board):
    feed = load_fixture("greenhouse", f"jobs_{board}")

    result = fetch(feed, board)

    assert [p.posting_id for p in result.postings] == [str(j["id"]) for j in feed["jobs"]]
    for posting, job in zip(result.postings, feed["jobs"], strict=True):
        assert posting.platform is Platform.GREENHOUSE
        assert posting.board_id == board
        assert posting.title == job["title"].strip()
        assert posting.url == posting.apply_url == job["absolute_url"]
        assert posting.location == job["location"]["name"].strip()
        assert posting.published_at.endswith("Z")
        assert posting.updated_at.endswith("Z")
        assert posting.department == ""


def test_times_are_converted_to_utc():
    first = fetch(load_fixture("greenhouse", "jobs_figma")).postings[0]

    assert first.published_at == "2026-12-08T16:01:19Z"
    assert first.updated_at == "2026-12-09T01:37:20Z"


def test_content_and_department_become_plain_text():
    job = load_fixture("greenhouse", "job_questions_figma")

    posting = fetch({"jobs": [job]}).postings[0]

    assert posting.department == "Early Career"
    assert "Figma is growing our team" in posting.description_text
    for markup in ("<p>", "<div", "&lt;", "&quot;", "&#39;", "&nbsp;", "&amp;"):
        assert markup not in posting.description_text
    assert "\n" in posting.description_text


def test_script_content_is_dropped_and_remote_is_detected():
    job = dict(load_fixture("greenhouse", "jobs_figma")["jobs"][0])
    job["content"] = "&lt;p&gt;Kept&lt;/p&gt;&lt;script&gt;alert(1)&lt;/script&gt;"
    job["location"] = {"name": "Remote - US"}

    posting = fetch({"jobs": [job]}).postings[0]

    assert posting.description_text == "Kept"
    assert posting.remote is True


def test_missing_optional_values_are_empty():
    job = {"id": 1, "title": "T", "absolute_url": "https://example.com/1",
           "location": None, "first_published": "not a date", "updated_at": "2026-01-01T00:00:00"}

    posting = fetch({"jobs": [job]}).postings[0]

    assert (posting.location, posting.department, posting.description_text) == ("", "", "")
    assert posting.published_at is None
    assert posting.updated_at is None
    assert posting.remote is None


def test_empty_board_is_an_empty_result_and_is_logged(caplog):
    caplog.set_level(logging.INFO, logger="monitor.feeds.greenhouse")

    result = fetch({"jobs": [], "meta": {"total": 0}})

    assert result.postings == ()
    assert not result.not_modified
    assert "postings=0" in caplog.text


def test_unknown_board_raises_board_not_found_and_is_logged(caplog):
    reader = make_reader(FakeTransport(status=404))

    with pytest.raises(BoardNotFound):
        reader.fetch("nobody")

    assert "board not found" in caplog.text


@pytest.mark.parametrize("board", ["", "  ", ".", ".."])
def test_unusable_board_name_makes_no_request(board):
    transport = FakeTransport()

    with pytest.raises(BoardNotFound):
        make_reader(transport).fetch(board)

    assert transport.requests == []


def test_board_name_cannot_change_the_path():
    transport = FakeTransport(body=body_of({"jobs": []}))

    make_reader(transport).fetch("a/../b?x=1")

    assert transport.requests[-1][0] == (
        "https://boards-api.greenhouse.io/v1/boards/a%2F..%2Fb%3Fx%3D1/jobs?content=true")


GOOD_JOB = {"id": 1, "title": "T", "absolute_url": "https://example.com/1"}


@pytest.mark.parametrize("body", [
    b"<html>oops</html>",
    json.dumps(load_fixture("greenhouse", "jobs_figma")).encode()[:-40],
    b"[" * 100_000,
    b"[]",
    b"{}",
    b'{"jobs": {}}',
    body_of({"jobs": [GOOD_JOB, "x"]}),
    body_of({"jobs": [GOOD_JOB, {**GOOD_JOB, "id": None}]}),
    body_of({"jobs": [{**GOOD_JOB, "id": True}]}),
    body_of({"jobs": [{**GOOD_JOB, "title": " "}]}),
    body_of({"jobs": [{**GOOD_JOB, "absolute_url": "javascript:alert(1)"}]}),
    body_of({"jobs": [{**GOOD_JOB, "absolute_url": "https://[bad"}]}),
], ids=["html", "truncated", "too_deep", "not_object", "no_jobs", "jobs_not_list", "job_not_object",
        "no_id", "bool_id", "blank_title", "script_url", "unparsable_url"])
def test_malformed_response_raises_and_is_logged(body, caplog):
    reader = make_reader(FakeTransport(body=body))

    with pytest.raises(FeedFormatError):
        reader.fetch("figma")

    assert "greenhouse response" in caplog.text


def test_validators_are_returned_and_sent_back():
    transport = FakeTransport(
        body=body_of({"jobs": []}),
        headers={"ETag": 'W/"abc"', "Last-Modified": "Mon, 28 Dec 2026 10:00:00 GMT"})
    reader = make_reader(transport)

    first = reader.fetch("figma")
    reader.fetch("figma", etag=first.etag, last_modified=first.last_modified)

    assert first.etag == 'W/"abc"'
    sent = transport.requests[-1][1]
    assert sent["If-None-Match"] == 'W/"abc"'
    assert sent["If-Modified-Since"] == "Mon, 28 Dec 2026 10:00:00 GMT"


def test_unchanged_board_keeps_the_validators():
    reader = make_reader(FakeTransport(status=304))

    result = reader.fetch("figma", etag='"abc"', last_modified="then")

    assert result.not_modified
    assert result.postings == ()
    assert (result.etag, result.last_modified) == ('"abc"', "then")


def test_request_goes_through_the_guard():
    transport = FakeTransport(body=body_of({"jobs": []}))

    make_reader(transport).fetch("figma")

    assert [url for url, _ in transport.requests] == [
        "https://boards-api.greenhouse.io/robots.txt", FEED_URL]


def test_refusal_by_rules_passes_through():
    transport = FakeTransport(rules="User-agent: *\nDisallow: /\n")

    with pytest.raises(DisallowedByRules):
        make_reader(transport).fetch("figma")

    assert len(transport.requests) == 1


def test_human_check_passes_through():
    reader = make_reader(FakeTransport(status=403, headers={"Cf-Mitigated": "challenge"}))

    with pytest.raises(ChallengeBlocked):
        reader.fetch("figma")


def test_other_failures_pass_through():
    reader = make_reader(FakeTransport(status=403))

    with pytest.raises(RequestFailed) as caught:
        reader.fetch("figma")

    assert caught.value.status == 403


def test_factory():
    assert isinstance(create_reader(RequestGuard()), GreenhouseReader)
