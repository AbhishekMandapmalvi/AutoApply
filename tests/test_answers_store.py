"""AnswersStore on a temporary database (SAD 5.5). All data here is made up."""

from __future__ import annotations

import logging
import math

import pytest

from answers.models import CANONICAL_KEYS, Category, NewAnswer
from db.answers_store import AnswersStore
from db.connection import connect
from db.database import Database
from db.errors import Duplicate, NotFound, StoreError

SECRET = "zz-sensitive-marker"


@pytest.fixture
def store(tmp_path):
    path = tmp_path / "t.db"
    Database(path)
    return AnswersStore(path)


def new(**changes):
    fields = {"kind": "standing", "question": "Favourite colour?", "value": "green",
              "value_type": "text", "category": Category.GENERAL}
    return NewAnswer(**{**fields, **changes})


def test_add_get_and_list(store):
    first = store.add(new())
    second = store.add(new(kind="essay", question="Why us?", category=Category.LEGAL))
    assert store.get(first.id) == first
    assert first.category is Category.GENERAL and first.source == "manual"
    assert first.company is None and first.aliases == () and first.rejected == ()
    assert first.created_at == first.updated_at and first.created_at.endswith("Z")
    assert store.list_all() == [first, second]
    assert store.list_all(kind="essay") == [second]
    assert store.list_all(category="general") == [first]
    assert store.list_all(kind="essay", category="general") == []


@pytest.mark.parametrize("value_type,value", [
    ("text", "Ünïcode text"), ("choice", "b"), ("multi_choice", ["a", "b"]),
    ("boolean", False), ("number", 0), ("number", 2.5), ("date", "2030-02-28"),
])
def test_values_keep_their_type(store, value_type, value):
    answer = store.get(store.add(new(value_type=value_type, value=value)).id)
    assert answer.value == value and type(answer.value) is type(value)


@pytest.mark.parametrize("value_type,value", [
    ("text", ""), ("text", "   "), ("text", 3), ("text", None), ("text", "x" * 10_001),
    ("text", "a\ud800"), ("choice", ["a"]), ("multi_choice", []), ("multi_choice", "a"),
    ("multi_choice", ["a", ""]), ("multi_choice", ["x" * 6000, "y" * 6000]),
    ("boolean", "yes"), ("boolean", 1), ("number", True), ("number", "4"),
    ("number", math.nan), ("number", math.inf), ("number", 10**400),
    ("date", "2030-02-30"), ("date", "20300101"), ("date", 20300101),
])
def test_bad_values_are_refused(store, value_type, value):
    with pytest.raises(ValueError, match="^invalid_value$"):
        store.add(new(value_type=value_type, value=value))
    assert store.list_all() == []


@pytest.mark.parametrize("changes,code", [
    ({"kind": "other"}, "invalid_value"),
    ({"source": "other"}, "invalid_value"),
    ({"value_type": "colour"}, "invalid_value_type"),
    ({"category": "secret"}, "invalid_category"),
    ({"category": ""}, "invalid_category"),
    ({"question": ""}, "invalid_value"),
    ({"question": "?!"}, "invalid_value"),
    ({"question": 5}, "invalid_value"),
    ({"company": "c" * 201}, "invalid_value"),
    ({"key": 7}, "invalid_value"),
])
def test_bad_fields_are_refused(store, changes, code):
    with pytest.raises(ValueError, match=f"^{code}$"):
        store.add(new(**changes))


@pytest.mark.parametrize("key", ["standing.work_authorization", "demographic.gender"])
def test_canonical_keys_force_kind_type_and_category(store, key):
    kind, value_type, category = CANONICAL_KEYS[key]
    value = True if value_type == "boolean" else "x"
    answer = store.add(new(key=key, kind="essay", value_type="date", value=value,
                           category=Category.GENERAL))
    assert (answer.kind, answer.value_type, answer.category) == (kind, value_type, category)
    changed = store.update(answer.id, category="general", value_type="text")
    assert (changed.value_type, changed.category) == (value_type, category)


def test_duplicate_is_per_key_and_company(store):
    store.add(new(key="custom.one"))
    store.add(new(key="custom.one", company="Acme"))
    store.add(new())  # no key: never a duplicate
    store.add(new())
    with pytest.raises(Duplicate):
        store.add(new(key="custom.one", company="  "))
    with pytest.raises(Duplicate):
        store.add(new(key="custom.one", company="Acme"))


def test_find_by_key(store):
    everyone = store.add(new(key="custom.one"))
    acme = store.add(new(key="custom.one", company=" Acme "))
    assert store.find_by_key("custom.one") == everyone
    assert store.find_by_key("custom.one", "Acme") == acme
    assert store.find_by_key("custom.one", "Other") is None
    assert store.find_by_key("custom.two") is None


def test_update(store):
    answer = store.add(new(company="Acme"))
    changed = store.update(answer.id, question="Colour now?", value="blue",
                           category="demographic")
    assert (changed.question, changed.value, changed.category, changed.company) == (
        "Colour now?", "blue", Category.DEMOGRAPHIC, "Acme")
    assert store.update(answer.id, company="").company is None
    assert store.update(answer.id).value == "blue"


def test_update_validates_and_leaves_row_unchanged(store):
    answer = store.add(new())
    for changes, code in (
        ({"value": ""}, "invalid_value"), ({"value_type": "number"}, "invalid_value"),
        ({"value_type": "x"}, "invalid_value_type"), ({"category": "x"}, "invalid_category"),
        ({"question": " "}, "invalid_value"),
    ):
        with pytest.raises(ValueError, match=f"^{code}$"):
            store.update(answer.id, **changes)
    assert store.get(answer.id) == answer


def test_update_into_a_duplicate_is_refused(store):
    store.add(new(key="custom.one"))
    acme = store.add(new(key="custom.one", company="Acme"))
    with pytest.raises(Duplicate):
        store.update(acme.id, company="")
    assert store.get(acme.id).company == "Acme"


def test_aliases(store):
    answer = store.add(new())
    store.add_alias(answer.id, "Preferred COLOUR?", True)
    store.add_alias(answer.id, "Favourite color?", False)
    assert store.get(answer.id).aliases == ("preferred colour",)
    assert store.list_all()[0].rejected == ("favourite color",)
    store.add_alias(answer.id, "preferred colour", False)  # latest decision wins
    assert store.get(answer.id).aliases == ()
    with pytest.raises(ValueError):
        store.add_alias(answer.id, "  ", True)
    with pytest.raises(NotFound):
        store.add_alias(999, "x", True)


def test_delete_removes_aliases(store):
    answer = store.add(new())
    store.add_alias(answer.id, "other wording", True)
    store.delete(answer.id)
    with pytest.raises(NotFound):
        store.get(answer.id)
    with pytest.raises(NotFound):
        store.delete(answer.id)
    with connect(store.db_path) as conn:
        assert conn.execute("SELECT count(*) FROM answer_aliases").fetchone()[0] == 0


def test_delete_all(store):
    store.add_alias(store.add(new()).id, "other", True)
    store.add(new())
    assert store.delete_all() == 2
    assert store.delete_all() == 0 and store.list_all() == []


def test_values_and_questions_never_reach_logs(store, caplog):
    caplog.set_level(logging.DEBUG)
    answer = store.add(new(question=f"{SECRET} q", value=SECRET, company=SECRET,
                           category=Category.DEMOGRAPHIC))
    store.update(answer.id, value=f"{SECRET} 2")
    store.add_alias(answer.id, f"{SECRET} alias", True)
    store.delete(answer.id)
    store.delete_all()
    assert caplog.records and SECRET not in caplog.text


@pytest.mark.parametrize("sql", [
    "DROP TABLE answers",
    f"CREATE TRIGGER boom BEFORE INSERT ON answers BEGIN "
    f"SELECT RAISE(ABORT, '{SECRET}'); END",
])
def test_database_errors_carry_no_message(store, sql):
    with connect(store.db_path) as conn:
        conn.execute(sql)
    with pytest.raises(StoreError) as caught:
        store.add(new(value=SECRET))
    assert SECRET not in str(caught.value) and caught.value.__cause__ is None
    assert caught.value.__suppress_context__


def test_unreadable_stored_value(store):
    answer = store.add(new())
    with connect(store.db_path) as conn:
        conn.execute("UPDATE answers SET value_json = ?", (SECRET,))
    with pytest.raises(StoreError) as caught:
        store.get(answer.id)
    assert SECRET not in str(caught.value)
