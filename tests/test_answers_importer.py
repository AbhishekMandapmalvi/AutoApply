"""Tests for answers/importer.py against a fake store (#149)."""

from __future__ import annotations

import logging
from dataclasses import replace

import pytest

from answers import matching
from answers.importer import AnswersImporter
from answers.models import Answer, Category, NewAnswer, normalise_question
from app_services import build_services
from config.settings import AppConfig, load_config, save_config
from db.answers_store import AnswersStore
from db.database import Database
from db.errors import Duplicate


class FakeStore:
    def __init__(self) -> None:
        self.answers: list[Answer] = []
        self.markers: set[str] = set()

    def imported_markers(self) -> set[str]:
        return set(self.markers)

    def add_imported_markers(self, markers: set[str]) -> None:
        self.markers |= markers

    def add_alias(self, answer_id: int, question: str, accepted: bool) -> None:
        answer = self.answers[answer_id - 1]
        self.answers[answer_id - 1] = replace(
            answer, aliases=(*answer.aliases, normalise_question(question)))

    def update(self, answer_id: int, *, value, source="manual") -> Answer:
        self.answers[answer_id - 1] = replace(
            self.answers[answer_id - 1], value=value, source=source)
        return self.answers[answer_id - 1]

    def list_all(self, *, kind=None, category=None) -> list[Answer]:
        return list(self.answers)

    def add(self, new: NewAnswer) -> Answer:
        if new.key and any(a.key == new.key and a.company == new.company for a in self.answers):
            raise Duplicate(new.key)
        answer = Answer(
            id=len(self.answers) + 1, kind=new.kind, key=new.key, question=new.question,
            value=new.value, value_type=new.value_type, category=new.category,
            company=new.company, source=new.source, aliases=(), rejected=(),
            created_at="2026-01-01T00:00:00Z", updated_at="2026-01-01T00:00:00Z",
        )
        self.answers.append(answer)
        return answer

    def by_key(self, key: str) -> Answer:
        return next(a for a in self.answers if a.key == key)

    def by_question(self, question: str) -> Answer:
        norm = normalise_question(question)
        return next(a for a in self.answers if normalise_question(a.question) == norm)


@pytest.fixture(autouse=True)
def fake_classifier(monkeypatch):
    def classify(label, description, declared):
        return Category.ELIGIBILITY if "citizen" in label.lower() else declared

    monkeypatch.setattr(matching, "classify_category", classify)


def make_config(screening=None, **profile) -> AppConfig:
    base = {
        "first_name": "Test", "last_name": "Person", "email": "test@example.com",
        "phone": "5550100", "city": "Springfield", "state": "IL", "bio": "Bio",
        "screening_answers": screening or {},
    }
    base.update(profile)
    return AppConfig(profile=base, search_criteria={"job_titles": [], "locations": []})


def run(store, screening=None, **profile):
    return AnswersImporter(store, lambda: make_config(screening, **profile)).run()


def test_imports_profile_and_screening_answers_with_types():
    store = FakeStore()
    report = run(store, {
        "work_authorization": "Yes", "visa_sponsorship": "No", "years_experience": "5",
        "desired_salary": "100000", "willing_to_relocate": "No", "start_date": "2 weeks",
        "gender": "Decline to Self Identify", "ethnicity": "Asian",
        "veteran_status": "I am not a veteran", "disability_status": "I don't wish to answer",
    }, linkedin_url="https://example.com/in/test")

    assert store.by_key("profile.first_name").value == "Test"
    assert store.by_key("profile.location").value == "Springfield, IL"
    assert store.by_key("profile.linkedin_url").value == "https://example.com/in/test"
    assert store.by_key("standing.work_authorization").value is True
    assert store.by_key("standing.work_authorization").category == Category.ELIGIBILITY
    assert store.by_key("standing.requires_sponsorship").value is False
    assert store.by_key("standing.years_experience").value == 5
    assert store.by_key("standing.salary_expectation").value == "100000"
    assert store.by_key("demographic.race_ethnicity").category == Category.DEMOGRAPHIC
    assert {a.source for a in store.answers} == {"import"}
    assert {a.company for a in store.answers} == {None}
    assert "Desired Salary" in report.imported
    assert ("Address Line 2", "empty") in report.skipped


def test_report_holds_labels_and_never_values(caplog):
    store = FakeStore()
    with caplog.at_level(logging.DEBUG):
        report = run(store, {"desired_salary": "987654", "years_experience": "a dozen"})
    text = repr(report) + caplog.text
    assert "987654" not in text
    assert "a dozen" not in text
    assert "test@example.com" not in text
    assert ("Years of Experience", "invalid") in report.skipped


def test_second_run_changes_nothing():
    store = FakeStore()
    screening = {"work_authorization": "Yes", "referred_by": "A friend"}
    first = run(store, screening)
    before = list(store.answers)
    second = run(store, screening)
    assert second.imported == ()
    assert store.answers == before
    assert {label for label, reason in second.skipped if reason == "exists"} == set(first.imported)


def test_never_overwrites_an_edited_answer():
    store = FakeStore()
    run(store, {"desired_salary": "100", "referred_by": "Nobody"})
    for index, answer in enumerate(store.answers):
        if answer.key == "standing.salary_expectation":
            store.answers[index] = replace(answer, question="Pay wanted", value="200",
                                           source="manual")
        elif answer.question == "referred by":
            store.answers[index] = replace(answer, value="Somebody", source="manual")
    edited = list(store.answers)

    report = run(store, {"desired_salary": "300", "referred_by": "Other"})

    assert store.answers == edited
    assert report.imported == ()


def test_existing_question_or_alias_without_key_is_kept():
    store = FakeStore()
    store.add(NewAnswer(kind="profile", question="First name", value="Own",
                        value_type="text", category=Category.GENERAL))
    store.add(NewAnswer(kind="standing", question="Where did you hear", value="x",
                        value_type="text", category=Category.GENERAL))
    store.answers[1] = replace(store.answers[1], aliases=("referred by",))

    report = run(store, {"referred_by": "A friend"})

    assert ("First Name", "exists") in report.skipped
    assert ("referred by", "exists") in report.skipped


def test_company_specific_answer_does_not_block_the_general_one():
    store = FakeStore()
    store.add(NewAnswer(kind="profile", question="First Name", value="Own", value_type="text",
                        category=Category.GENERAL, key="profile.first_name", company="Acme"))
    assert "First Name" in run(store).imported


@pytest.mark.parametrize("name", [
    "workday_password", "Portal Passwd", "Pass-Word", "api_token", "client_secret",
    "login_pwd", "PASSCODE",
])
def test_passwords_are_never_imported(name, caplog):
    store = FakeStore()
    with caplog.at_level(logging.DEBUG):
        report = run(store, {name: "hunter2-value"})
    assert all(a.value != "hunter2-value" for a in store.answers)
    assert [reason for _, reason in report.skipped if reason == "secret"] == ["secret"]
    assert "hunter2-value" not in caplog.text + repr(report)


def test_free_form_answers_are_typed_and_classified():
    store = FakeStore()
    report = run(store, {
        "are_you_a_citizen": "Yes", "languages": ["English", "Spanish"], "notice_weeks": 2,
        "open_to_travel": True, "extra": {"a": 1}, "___": "x", "blank": "  ",
        "essay": "a" * 10_001, "bad_list": [1],
    })
    assert store.by_question("are you a citizen").category == Category.ELIGIBILITY
    assert store.by_question("languages").value_type == "multi_choice"
    assert store.by_question("notice weeks").value == 2
    assert store.by_question("open to travel").value is True
    reasons = dict(report.skipped)
    assert reasons["extra"] == "invalid"
    assert reasons["essay"] == "invalid"
    assert reasons["bad list"] == "invalid"
    assert reasons["blank"] == "empty"
    assert reasons[""] == "invalid"


def test_canonical_answer_wins_over_free_form_duplicate():
    store = FakeStore()
    report = run(store, {"Years of Experience": "3", "years_experience": "5"})
    assert store.by_key("standing.years_experience").value == 5
    assert ("Years of Experience", "exists") in report.skipped


@pytest.mark.parametrize("key,value", [
    ("work_authorization", "maybe"), ("years_experience", "nan"),
    ("years_experience", True), ("years_experience", [1]), ("desired_salary", ["1"]),
])
def test_unusable_values_are_skipped(key, value):
    store = FakeStore()
    report = run(store, {key: value})
    assert "invalid" in dict(report.skipped).values()
    assert not any(a.key and not a.key.startswith("profile.") for a in store.answers)


def test_entry_added_during_import_is_reported_as_existing():
    store = FakeStore()
    store.list_all = lambda **_: []
    run(store)
    report = run(store)
    assert report.imported == ()
    assert ("Email", "exists") in report.skipped


def test_no_configuration_imports_nothing():
    store = FakeStore()
    report = AnswersImporter(store, lambda: None).run()
    assert report.imported == () and report.skipped == () and store.answers == []


# -- the import that runs by itself, against the real store (#206) ---------------


@pytest.fixture
def real(tmp_path):
    Database(tmp_path / "autoapply.db")
    return AnswersStore(tmp_path / "autoapply.db")


def auto(store, screening=None, **profile):
    loader = lambda: make_config(screening, **profile)  # noqa: E731
    return AnswersImporter(store, loader).run(automatic=True)


def test_deleted_answers_stay_deleted_until_asked_for(real):
    auto(real, {"favorite_tool": "vim"})
    for answer in real.list_all():
        if answer.key == "profile.email" or answer.question == "favorite tool":
            real.delete(answer.id)

    report = auto(real, {"favorite_tool": "emacs"}, email="new@example.com")

    assert report.imported == ()
    assert ("Email", "removed") in report.skipped
    assert real.find_by_key("profile.email") is None
    assert "favorite tool" not in {a.question for a in real.list_all()}
    again = run(real, {"favorite_tool": "vim"})           # the Import button
    assert set(again.imported) == {"Email", "favorite tool"}


def test_an_untouched_import_follows_the_profile_and_an_edit_does_not(real):
    auto(real)
    real.update(real.find_by_key("profile.phone").id, value="5550999")

    report = auto(real, email="new@example.com", phone="5550123")

    assert report.imported == ("Email",)
    assert real.find_by_key("profile.email").value == "new@example.com"
    assert real.find_by_key("profile.phone").value == "5550999"
    assert auto(real, email="", phone="5550123").imported == ()
    assert real.find_by_key("profile.email").value == "new@example.com"


def test_an_answer_the_owner_added_first_is_left_and_not_replaced_later(real):
    mine = real.add(NewAnswer(
        kind="profile", question="Email", value="mine@example.com", value_type="text",
        category=Category.GENERAL, key="profile.email"))
    auto(real)
    assert real.get(mine.id).value == "mine@example.com"
    real.delete(mine.id)
    auto(real)
    assert real.find_by_key("profile.email") is None


def test_the_record_holds_no_question_text_and_other_wordings_are_known(real):
    auto(real, {"name_of_my_pet": "Rex"})
    assert not any("pet" in marker for marker in real.imported_markers())
    assert "email address" in real.find_by_key("profile.email").aliases
    assert real.find_by_key("profile.phone_country_code").value == "+1"


def test_a_dialling_code_is_not_imported_without_a_phone(real):
    auto(real, phone="")
    assert real.find_by_key("profile.phone_country_code") is None


def test_the_profile_takes_the_owner_s_own_answers():
    config = AppConfig(
        profile={"first_name": "Jane", "last_name": "Doe", "email": "old@example.com",
                 "phone": "555-0100", "city": "Springfield", "state": "IL", "bio": "x"},
        search_criteria={"job_titles": [], "locations": []})
    store = FakeStore()
    importer = AnswersImporter(store, lambda: config)
    importer.run()
    assert importer.update_profile(config.profile) is False       # only copies so far
    email = next(a for a in store.answers if a.key == "profile.email")
    store.update(email.id, value="new@example.com")
    store.add(NewAnswer("profile", "City at Acme", "Elsewhere", "text", Category.GENERAL,
                        key="profile.city", company="Acme"))
    assert importer.update_profile(config.profile) is True
    assert config.profile.email == "new@example.com"
    assert config.profile.city == "Springfield"                   # not the one for a company
    assert importer.update_profile(config.profile) is False


def test_an_edited_answer_reaches_the_saved_profile(mock_data_dir):
    config = AppConfig(
        profile={"first_name": "Jane", "last_name": "Doe", "email": "jane@example.com",
                 "phone": "555-0100", "city": "Springfield", "state": "IL", "bio": "x"},
        search_criteria={"job_titles": ["Role"], "locations": []})
    save_config(config)
    Database(mock_data_dir / "autoapply.db")
    services = build_services()
    services.import_profile()
    stored = {a.key: a for a in services.answers.list_all()}
    services.answers.update(stored["profile.city"].id, value="Shelbyville")
    services.import_profile()
    saved = load_config()
    assert saved.profile.city == "Shelbyville" and saved.profile.bio == "x"
    assert saved.search_criteria.job_titles == ["Role"]
    location = next(a for a in services.answers.list_all() if a.key == "profile.location")
    assert location.value == "Shelbyville, IL"                    # follows at once
