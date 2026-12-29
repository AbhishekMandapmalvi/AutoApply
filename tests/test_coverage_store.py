"""Stored question lists, coverage and gaps (#151) on a temporary database."""

from __future__ import annotations

import pytest

from answers.models import (
    Category,
    Coverage,
    FieldType,
    Gap,
    LegalText,
    Option,
    Question,
    QuestionSet,
)
from db.connection import connect
from db.coverage_store import CoverageStore
from db.database import Database

NOW = "2026-01-01T00:00:00Z"


@pytest.fixture
def store(tmp_path):
    path = tmp_path / "t.db"
    Database(path)
    with connect(path) as conn:
        conn.execute("INSERT INTO watched_companies (id, name, created_at, updated_at)"
                     " VALUES (1, 'Acme', ?, ?)", (NOW, NOW))
        for pid, matches, state, decision in [
            (1, 1, "new", "none"), (2, 1, "seen", "none"), (3, 1, "closed", "none"),
            (4, 0, "new", "none"), (5, 1, "new", "dismissed"), (6, 1, "new", "none"),
        ]:
            conn.execute(
                "INSERT INTO postings (id, company_id, platform, board_id, posting_id,"
                " title, url, apply_url, first_seen_at, last_seen_at, matches, state,"
                " decision) VALUES (?, 1, 'greenhouse', 'b', ?, ?, 'u', 'a', ?, ?, ?, ?, ?)",
                (pid, str(pid), f"Role {pid}", NOW, NOW, matches, state, decision))
        conn.execute(
            "INSERT INTO answers (id, kind, question, question_norm, value_json,"
            " value_type, category, created_at, updated_at)"
            " VALUES (7, 'standing', 'City', 'city', '\"x\"', 'text', 'general', ?, ?)",
            (NOW, NOW))
    return CoverageStore(path)


def gap(key="k1", name="a", category=Category.GENERAL, suggestion=None, label="City"):
    return Gap(key, name, label, FieldType.SINGLE_SELECT, category,
               (Option("Yes", "1"),), suggestion, 0.9 if suggestion else None)


def coverage(posting_id, *gaps, status="gaps", pending=()):
    return Coverage(posting_id, status, len(gaps) + 1, 1, tuple(gaps), pending)


def test_question_lists_round_trip_and_follow_the_version(store):
    found = QuestionSet("greenhouse", "b", "1", (
        Question("a", "A", FieldType.MULTI_SELECT, True, Category.DEMOGRAPHIC,
                 (Option("x", "1"),), "d", "compliance"),
    ), (LegalText("c", "text", True),))
    assert store.get_questions(1, "v1") is None
    store.save_questions(1, "v1", found)
    assert store.get_questions(1, "v1") == found
    assert store.get_questions(1, "v2") is None
    store.save_questions(1, "v2", found)
    assert store.get_questions(1, "v1") is None
    assert store.get_questions(1, "v2") == found


def test_an_unreadable_cache_is_refetched(store):
    with connect(store.db_path) as conn:
        conn.execute("INSERT INTO posting_questions VALUES (1, 'v', '{}', ?)", (NOW,))
    assert store.get_questions(1, "v") is None


def test_save_replaces_the_gaps(store):
    assert store.get(1) is None
    first = coverage(1, gap(suggestion=7), gap("k2", "b"), pending=(3,))
    store.save(first)
    assert store.get(1) == first
    second = Coverage(1, "error", error_code="request_failed")
    store.save(second)
    assert store.get(1) == second


def test_a_suggestion_for_a_deleted_answer_is_dropped(store):
    store.save(coverage(1, gap(suggestion=999)))
    saved = store.get(1).gaps[0]
    assert (saved.suggestion_answer_id, saved.suggestion_confidence) == (None, None)


def test_open_gaps_lists_a_shared_question_once(store):
    store.save(coverage(1, gap(), gap("k1", "a2"), gap("k2", "b", label="Zed")))
    store.save(coverage(2, gap(suggestion=7)))
    for hidden in (3, 4, 5):
        store.save(coverage(hidden, gap(), gap("k3", "c")))
    items = store.open_gaps()
    assert [(i["question_key"], i["posting_count"]) for i in items] == [("k1", 2), ("k2", 1)]
    assert items[0] == {
        "question_key": "k1", "question": "City", "field_type": "single_select",
        "category": "general", "options": [{"label": "Yes", "value": "1"}],
        "postings": [{"id": 1, "company_name": "Acme", "title": "Role 1"},
                     {"id": 2, "company_name": "Acme", "title": "Role 2"}],
        "posting_count": 2, "suggestion_answer_id": 7, "suggestion_confidence": 0.9,
    }
    assert store.postings_for("k1") == [1, 2]
    assert store.postings_for("k3") == []


def test_a_protected_question_gets_no_suggestion(store):
    store.save(coverage(1, gap(suggestion=7)))
    store.save(coverage(2, gap(category=Category.ELIGIBILITY)))
    item = store.open_gaps()[0]
    assert item["category"] == "eligibility"
    assert item["suggestion_answer_id"] is None and item["suggestion_confidence"] is None


def test_summary_counts_actionable_postings_only(store):
    assert store.summary() == {"postings": 3, "complete": 0, "with_gaps": 0, "unknown": 3}
    store.save(coverage(1, gap()))
    store.save(coverage(2, status="complete"))
    store.save(Coverage(6, "error", error_code="request_failed"))
    store.save(coverage(3, gap()))
    assert store.summary() == {"postings": 3, "complete": 1, "with_gaps": 1, "unknown": 1}


def test_saved_forms_are_read_by_company(store):
    def form(label):
        return QuestionSet("greenhouse", "b", "1", (Question(
            "a", label, FieldType.SINGLE_SELECT, True, options=(Option("Yes", "1"),)),))

    store.save_questions(1, "v", form("One"))
    store.save_questions(2, "v", form("Two"))
    store.save_questions(3, "v", form("Closed job"))
    with connect(store.db_path) as conn:            # unreadable: skipped, not fatal
        conn.execute("INSERT INTO posting_questions VALUES (6, 'v', '{}', ?)", (NOW,))

    found = store.asked_by_company()

    assert list(found) == ["Acme"]
    assert [q["label"] for q in found["Acme"]] == ["One", "Two"]
    assert found["Acme"][0]["field_type"] == "single_select"
    assert found["Acme"][0]["options"][0]["label"] == "Yes"
