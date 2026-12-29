"""Watchlist store (#135): CRUD, duplicates and the starting list, on a temporary database."""

from __future__ import annotations

import json
import sqlite3
import threading

import pytest

from db.database import Database
from db.errors import Duplicate, NotFound
from db.watchlist_store import STARTING_FILE, InvalidUrl, WatchlistStore
from monitor.models import Platform, Resolution

SUPPORTED = Resolution(Platform.GREENHOUSE, "acme", "supported")


@pytest.fixture()
def store(tmp_path):
    path = tmp_path / "t.db"
    Database(path)
    return WatchlistStore(path)


def test_add_defaults(store):
    company = store.add("  Acme  ", " https://example.com/careers ")
    assert (company.name, company.careers_url) == ("Acme", "https://example.com/careers")
    assert company.status == "resolving"
    assert company.unattended_submit is False
    assert company.enabled is True
    assert company.platform is None and company.last_poll_ok is None
    assert store.get(company.id) == company


def test_add_with_unattended_submit_on(store):
    assert store.add("Acme", unattended_submit=True).unattended_submit is True


@pytest.mark.parametrize("name", ["", "   ", "x" * 201, None])
def test_add_rejects_bad_names(store, name):
    with pytest.raises(ValueError):
        store.add(name)


@pytest.mark.parametrize("url", [
    "ftp://example.com", "example.com/jobs", "http://", "http://[bad", "https://a b.com",
    "https://example.com/" + "x" * 2000, 5,
])
def test_add_rejects_bad_urls(store, url):
    with pytest.raises(InvalidUrl):
        store.add("Acme", url)


@pytest.mark.parametrize(("name", "url"), [
    ("ACME", None),
    (" acme ", "https://other.example/jobs"),
    ("Other", "https://EXAMPLE.com/careers/"),
])
def test_duplicates_are_rejected(store, name, url):
    store.add("Acme", "https://example.com/careers")
    with pytest.raises(Duplicate):
        store.add(name, url)
    assert len(store.list_all()) == 1


def test_duplicate_names_compare_beyond_ascii(store):
    store.add("Électro")
    with pytest.raises(Duplicate):
        store.add("électro")


def test_concurrent_adds_store_one(store):
    results = []

    def add():
        try:
            store.add("Acme")
            results.append("added")
        except Duplicate:
            results.append("duplicate")

    threads = [threading.Thread(target=add) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(results) == ["added"] + ["duplicate"] * 7


def test_list_is_ordered_by_name_and_resolving_is_filtered(store):
    b = store.add("beta")
    a = store.add("Alpha")
    assert [c.id for c in store.list_all()] == [a.id, b.id]
    store.apply_resolution(a.id, SUPPORTED)
    assert [c.id for c in store.list_resolving()] == [b.id]


def test_switches_do_not_reresolve(store):
    company = store.add("Acme", "https://example.com/a")
    store.apply_resolution(company.id, SUPPORTED)
    updated = store.update(company.id, enabled=False, unattended_submit=True)
    assert (updated.enabled, updated.unattended_submit) == (False, True)
    assert (updated.status, updated.board_id) == ("supported", "acme")
    # A new name keeps the resolution when there is an address.
    assert store.update(company.id, name="Acme Inc").status == "supported"


@pytest.mark.parametrize("change", [
    {"careers_url": "https://example.com/b"},
    {"careers_url": ""},
])
def test_changed_address_reresolves(store, change):
    company = store.add("Acme", "https://example.com/a")
    store.apply_resolution(company.id, SUPPORTED)
    store.record_poll(company.id, ok=True, at="2026-01-01T00:00:00Z", etag="v1")
    updated = store.update(company.id, **change)
    assert updated.status == "resolving"
    assert (updated.platform, updated.board_id, updated.etag) == (None, None, None)
    assert updated.last_polled_at is None
    assert updated.careers_url == (change["careers_url"] or None)


def test_new_name_without_address_reresolves(store):
    company = store.add("Acme")
    store.apply_resolution(company.id, SUPPORTED)
    assert store.update(company.id, name="Acme Two").status == "resolving"


def test_update_rejects_duplicates_and_unknown_ids(store):
    store.add("Acme", "https://example.com/a")
    other = store.add("Other", "https://example.com/b")
    with pytest.raises(Duplicate):
        store.update(other.id, name="acme")
    with pytest.raises(Duplicate):
        store.update(other.id, careers_url="https://example.com/a/")
    assert store.get(other.id) == other
    with pytest.raises(NotFound):
        store.update(999, enabled=False)


def test_delete(store):
    company = store.add("Acme")
    store.delete(company.id)
    assert store.list_all() == []
    for call in (lambda: store.delete(company.id), lambda: store.get(company.id)):
        with pytest.raises(NotFound):
            call()


def test_apply_resolution_stores_fields(store):
    company = store.add("Acme")
    done = store.apply_resolution(company.id, Resolution(
        Platform.WORKDAY, "acme.example/site", "not_yet_supported", True, "workday_from_m6"))
    assert (done.platform, done.board_id) == (Platform.WORKDAY, "acme.example/site")
    assert (done.status, done.reason_code, done.needs_sign_in) == (
        "not_yet_supported", "workday_from_m6", True)


def test_apply_resolution_marks_a_watched_board_as_duplicate(store):
    first = store.add("Acme")
    second = store.add("Acme Jobs")
    store.apply_resolution(first.id, SUPPORTED)
    done = store.apply_resolution(
        second.id, Resolution(Platform.GREENHOUSE, "ACME", "supported"))
    assert (done.status, done.reason_code) == ("not_yet_supported", "duplicate_company")
    assert done.board_id is None
    assert store.get(first.id).status == "supported"
    # Resolving the same company again is not a duplicate of itself.
    assert store.apply_resolution(first.id, SUPPORTED).status == "supported"
    with pytest.raises(NotFound):
        store.apply_resolution(999, SUPPORTED)


def test_set_status(store):
    company = store.add("Acme")
    store.set_status(company.id, "not_monitored_rules", "disallowed_by_rules")
    updated = store.get(company.id)
    assert (updated.status, updated.reason_code) == ("not_monitored_rules", "disallowed_by_rules")
    with pytest.raises(NotFound):
        store.set_status(999, "supported", None)
    with pytest.raises(sqlite3.IntegrityError):
        store.set_status(company.id, "nonsense", None)


def test_record_poll_keeps_validators_unless_ok(store):
    company = store.add("Acme")
    store.record_poll(company.id, ok=True, at="2026-01-01T00:00:00Z",
                      etag="v1", last_modified="Mon")
    store.record_poll(company.id, ok=False, at="2026-01-02T00:00:00Z",
                      error_code="feed_error", etag="v2", last_modified="Tue")
    failed = store.get(company.id)
    assert (failed.etag, failed.last_modified) == ("v1", "Mon")
    assert (failed.last_poll_ok, failed.last_error_code) == (False, "feed_error")
    assert failed.last_polled_at == "2026-01-02T00:00:00Z"
    store.record_poll(company.id, ok=True, at="2026-01-03T00:00:00Z")
    ok = store.get(company.id)
    assert (ok.etag, ok.last_poll_ok, ok.last_error_code) == ("v1", True, None)
    with pytest.raises(NotFound):
        store.record_poll(999, ok=True, at="2026-01-01T00:00:00Z")


def test_starting_list_loads_once(store):
    assert store.load_starting_file() == (11, 0)
    assert store.load_starting_file() == (0, 11)
    companies = {c.name: c for c in store.list_all()}
    assert len(companies) == 11
    assert all(not c.unattended_submit and c.careers_url for c in companies.values())
    assert (companies["Linear"].status, companies["Linear"].board_id) == ("supported", "linear")
    assert all(c.status == "supported" for c in companies.values())
    palantir = companies["Palantir"]
    assert (palantir.status, palantir.platform, palantir.board_id) == (
        "supported", "lever", "palantir")
    nvidia = companies["NVIDIA"]
    assert (nvidia.reason_code, nvidia.needs_sign_in) == (None, True)
    assert not companies["Linear"].needs_sign_in


def test_starting_file_holds_only_the_four_fields():
    entries = json.loads(STARTING_FILE.read_text(encoding="utf-8"))["companies"]
    assert len(entries) == 11
    assert all(set(e) == {"name", "platform", "board_id", "careers_url"} for e in entries)


def test_starting_list_skips_watched_and_resolves_the_rest(store, tmp_path):
    existing = store.add("Old name")
    store.apply_resolution(existing.id, SUPPORTED)
    path = tmp_path / "list.json"
    path.write_text(json.dumps({"companies": [
        {"name": "Acme", "platform": "greenhouse", "board_id": "acme", "careers_url": None},
        {"name": "Unknown", "platform": None, "board_id": None, "careers_url": None},
        {"name": "unknown"},
    ]}), encoding="utf-8")
    assert store.load_starting_file(path) == (1, 2)
    assert [c.name for c in store.list_resolving()] == ["Unknown"]


def test_workday_companies_from_before_the_reader_are_resolved_once(store):
    waiting = store.add("Acme", "https://acme.wd1.myworkdayjobs.com/Site")
    no_address = store.add("Beta")
    for company in (waiting, no_address):
        store.apply_resolution(company.id, Resolution(
            Platform.WORKDAY, None, "not_yet_supported", True, "workday_from_m6"))

    [found] = store.list_resolving()

    assert (found.id, found.status, found.reason_code) == (waiting.id, "resolving", None)
    assert store.get(no_address.id).reason_code == "workday_from_m6"
    store.apply_resolution(waiting.id, Resolution(
        Platform.WORKDAY, "acme.wd1.myworkdayjobs.com/Site", "supported", True))
    assert store.list_resolving() == []


@pytest.mark.parametrize("content", [
    "{", "[]", '{"companies": 1}', '{"companies": [1]}',
    '{"companies": [{"name": "A"}, {"name": ""}]}',
    '{"companies": [{"name": "A", "platform": "nope"}]}',
    '{"companies": [{"name": "A", "board_id": 3}]}',
    '{"companies": [{"name": "A", "careers_url": "file:///x"}]}',
])
def test_bad_starting_file_stores_nothing(store, tmp_path, content):
    path = tmp_path / "list.json"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(ValueError):
        store.load_starting_file(path)
    assert store.list_all() == []


def test_missing_starting_file(store, tmp_path):
    with pytest.raises(ValueError):
        store.load_starting_file(tmp_path / "none.json")
