"""Answers worked out from a few facts (#229). All data here is made up."""

from __future__ import annotations

import pytest

from answers import derived, shared
from answers.coverage import known_answers
from answers.models import Answer, Category, FieldType, Option, Question


def fact(key, value, answer_id=1, company=None):
    return Answer(answer_id, "standing", key, key, value, "choice", Category.GENERAL, company,
                  "manual", (), (), "t", "t")


def facts(**values):
    return {f"core.{k}": fact(f"core.{k}", v, i) for i, (k, v) in enumerate(values.items(), 1)}


def worked_out(company="", live="United States", **values):
    known = facts(**values)
    if live:
        known["profile.country"] = fact("profile.country", live, 99)
    return {k: a.value for k, a in derived.derive(known, company).items()}


@pytest.mark.parametrize(("status", "allowed", "sponsor", "us_person"), [
    ("U.S. citizen", "Yes", "No", "Yes"),
    ("Permanent resident (green card)", "Yes", "No", "Yes"),
    ("Refugee or asylee", "Yes", "No", "Yes"),
    ("H-1B", "Yes", "Yes", "No"),
    ("F-1 STEM OPT", "Yes", "Yes", "No"),
    ("Other work permit (EAD)", "Yes", None, "No"),       # some need a sponsor later, some do not
    ("No permission to work in the U.S.", "No", "Yes", "No"),
    ("something else", None, None, None),
])
def test_us_status(status, allowed, sponsor, us_person):
    found = worked_out(us_status=status)
    assert found.get("shared.work_authorization.US") == allowed
    assert found.get("shared.requires_sponsorship.US") == sponsor
    assert found.get("shared.us_person") == us_person


def test_citizens_may_work_in_their_country_and_nothing_is_said_about_others():
    found = worked_out(citizenship=["India"])
    assert found["shared.work_authorization.IN"] == "Yes"
    assert found["shared.requires_sponsorship.IN"] == "No"
    assert "shared.work_authorization.US" not in found and "shared.us_person" not in found


@pytest.mark.parametrize(("nations", "live", "expected"), [
    (["India"], "United States", "No"), (["India", "Iran"], "United States", "Yes"),
    (["Ukraine"], "United States", None), (["India"], None, None),
    (["India"], "somewhere", None)])
def test_sanctioned_countries(nations, live, expected):
    assert worked_out(citizenship=nations, live=live).get("shared.sanctioned_country") == expected


@pytest.mark.parametrize(("company", "expected"), [
    ("Example", True), ("Example, Inc.", True), ("PwC", True), ("Other", False),
    ("Example Labs", None), ("", None)])
def test_worked_at(company, expected):
    listed = ["Example Inc", "PricewaterhouseCoopers LLP", "None"]
    assert derived.worked_at(listed, company) is expected
    assert derived.worked_at(["None"], company or "x") is False


def test_checklists_say_no_only_where_a_missing_tick_means_no():
    found = worked_out(agreed=["I am willing to relocate"], exceptions=["None of these"])
    assert found["standing.willing_to_relocate"] is True
    assert found["shared.contact_employer"] == "No"
    assert "shared.over_18" not in found
    assert found["shared.relatives"] == found["shared.managed_engineers"] == "No"
    assert found["shared.years_leading"] == 0
    led = worked_out(exceptions=["I have led or managed software engineers"])
    assert "shared.managed_engineers" not in led and "shared.years_leading" not in led
    assert led["shared.relatives"] == "No"


def test_every_ticked_option_and_status_is_known():
    for option in derived.AGREED_OPTIONS[:-1]:
        assert option in derived._AGREED
    for option in derived.EXCEPTION_OPTIONS[:-1]:
        assert option in derived._EXCEPTIONS
    keys = {q.key for q in shared.standard_questions(["US"])} | {
        "standing.willing_to_relocate"}
    for key, *_ in (*derived._AGREED.values(), *derived._EXCEPTIONS.values()):
        assert key in keys


def form(label, *options, category=Category.GENERAL):
    options = options or ("Yes", "No")
    return Question("f", label, FieldType.SINGLE_SELECT, True, category,
                    tuple(Option(o, o) for o in options))


def filled(question, company, stored):
    same = shared.identify(question, company)
    found = same and shared.fill(same, question, known_answers(stored, company))
    return found[0] if found else None


def test_the_company_list_answers_for_each_company():
    stored = [fact("core.companies", ["Example", "Acme Corp"]),
              fact("shared.worked_before", "No", 2)]            # the list is more exact
    ask = form("Have you ever worked for Acme before?")
    assert filled(ask, "Acme", stored) == "Yes"
    assert filled(form("Have you ever worked for Globex before?"), "Globex", stored) == "No"
    own = fact("shared.worked_before", "No", 3, company="Acme")
    assert filled(ask, "Acme", [*stored, own]) == "No"
    similar = form("Have you ever worked for Acme Labs before?")
    assert filled(similar, "Acme Labs", stored) is None          # not sure: asked


def test_another_named_employer():
    stored = [fact("core.companies", ["Example", "PwC"])]
    assert filled(form("Have you ever been employed by PwC?"), "Compass", stored) == "Yes"
    assert filled(form("Are you currently employed by PwC?"), "Compass", stored) is None
    other = [fact("core.companies", ["Example"])]
    assert filled(form("Are you currently employed by PwC?"), "Compass", other) == "No"
    assert filled(form("Have you ever been employed by PwC?"), "Compass", []) is None


def test_the_owner_s_own_answer_wins():
    stored = [fact("core.us_status", "H-1B"), fact("shared.requires_sponsorship.US", "No", 2)]
    assert known_answers(stored, "Acme")["shared.requires_sponsorship.US"].value == "No"


def test_questions_about_citizenship_and_kind_of_visa():
    stored = [fact("core.citizenship", ["India"]), fact("core.us_status", "H-1B", 2)]
    legal = Category.ELIGIBILITY
    countries = ("India", "Iceland", "N/A")
    if_not = form("If no, please identify your most recent country of citizenship or permanent "
                  "residency. If yes, select 'N/A'.", *countries, category=legal)
    assert filled(if_not, "Acme", stored) == "India"
    assert filled(form("Country of citizenship", *countries, category=legal), "Acme",
                  stored) == "India"
    kind = form("If yes, what kind of sponsorship will you require?", "H1-B", "TN", category=legal)
    assert filled(kind, "Acme", stored) == "H1-B"
    student = [fact("core.us_status", "F-1 OPT")]
    assert filled(kind, "Acme", student) is None                 # the next visa is not known
    citizen = [fact("core.citizenship", ["United States"])]
    assert filled(if_not, "Acme", citizen) == "N/A"


def test_a_petition_is_sponsorship():
    ask = form("If yes, will you now or in the future require Appian to file a petition or "
               "application for employment-based visa status on your behalf? (job location: "
               "United States)", category=Category.ELIGIBILITY)
    assert filled(ask, "Appian", [fact("core.us_status", "F-1 OPT")]) == "Yes"
