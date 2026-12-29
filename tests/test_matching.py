"""Tests for answers/matching.py (#150).

Question sets come from the saved real Greenhouse responses. The converter below
is a minimal test helper, not the question reader of #151.
"""

from __future__ import annotations

import pytest

from answers.matching import Matcher, classify_category
from answers.models import (
    Answer,
    Category,
    FieldType,
    MatchResult,
    MatchStatus,
    Option,
    Question,
    normalise_question,
)
from tests.real_fixtures import load_fixture

FIXTURES = ("job_questions_anthropic", "job_questions_databricks",
            "job_questions_figma", "job_questions_stripe")
TYPES = {
    "input_text": FieldType.TEXT,
    "textarea": FieldType.LONG_TEXT,
    "multi_value_single_select": FieldType.SINGLE_SELECT,
    "multi_value_multi_select": FieldType.MULTI_SELECT,
    "input_file": FieldType.FILE,
}
FILLED, CONFIRM, NEEDS = MatchStatus.FILLED, MatchStatus.CONFIRM, MatchStatus.NEEDS_ANSWER
G, E, L, D = (Category.GENERAL, Category.ELIGIBILITY, Category.LEGAL, Category.DEMOGRAPHIC)


def real_questions(name: str) -> list[Question]:
    data = load_fixture("greenhouse", name)
    groups = [("questions", data.get("questions")),
              ("location", data.get("location_questions"))]
    groups += [("compliance", c.get("questions")) for c in data.get("compliance") or []]
    out = []
    for section, entries in groups:
        for entry in entries or []:
            fields = entry["fields"]
            field = next((f for f in fields if f["type"] == "input_file"), fields[0])
            if field["type"] == "input_hidden":
                continue
            out.append(Question(
                field_name=field["name"], label=entry["label"],
                field_type=TYPES.get(field["type"], FieldType.UNSUPPORTED),
                required=bool(entry.get("required")),
                category=D if section == "compliance" else G,
                options=tuple(Option(str(v["label"]), str(v["value"]))
                              for v in field.get("values") or []),
                description=entry.get("description") or "", section=section,
            ))
    return out


ALL_REAL = [q for name in FIXTURES for q in real_questions(name)]


def real(start: str) -> Question:
    return next(q for q in ALL_REAL if q.label.startswith(start))


def answer(id_=1, question="Question", value="x", *, key=None, company=None,
           category=G, aliases=(), rejected=()) -> Answer:
    return Answer(
        id=id_, kind="standing", key=key, question=question, value=value,
        value_type="text", category=category, company=company, source="manual",
        aliases=tuple(normalise_question(a) for a in aliases),
        rejected=tuple(normalise_question(r) for r in rejected),
        created_at="", updated_at="",
    )


def ask(label, field_type=FieldType.TEXT, options=(), *, field_name="question_1",
        category=G, required=True, description="") -> Question:
    opts = tuple(Option(o, str(i)) if isinstance(o, str) else Option(*o)
                 for i, o in enumerate(options))
    return Question(field_name, label, field_type, required, category, opts, description)


def run(question, *answers, company="Acme") -> MatchResult:
    return Matcher().match(question, answers, company=company)


def yes_no(label, **kw):
    return ask(label, FieldType.SINGLE_SELECT, [("Yes", "1"), ("No", "0")], **kw)


AUTHORIZED = "Are you legally authorized to work in the country in which you are applying?"
SPONSOR = ("Do you now or will you in the future need sponsorship for employment visa "
           "status in the country in which you are applying?")


# ---------------------------------------------------------------- real questions

@pytest.mark.parametrize("start,category", [
    ("First Name", G),
    ("How did you hear", G),
    ("Why Anthropic?", G),
    ("How many years of professional", G),
    ("Do you require visa sponsorship", E),
    ("Will you now or will you in the future require employment visa", E),
    ("Are you legally authorized", E),
    ("Do you now or will you in the future need sponsorship", E),
    ("Are you authorized to work in the country for which", E),
    ("Are you authorized to work in the location", E),
    ("Will you require Stripe to sponsor", E),
    ("Please confirm whether any of the below", E),
    ("Please read the arbitration agreement", L),
    ("Agreement to Arbitrate", L),
    ("Do you opt-in to receive WhatsApp", L),
    ("To ensure we can focus fully", L),
    ("AI Policy for Application", L),
    ("VeteranStatus", D),
    ("Gender", D),
])
def test_real_question_categories(start, category):
    q = real(start)
    assert classify_category(q.label, q.description, q.category) == category


def test_options_alone_can_protect_a_real_question():
    q = real("If you selected a response to the prior")
    stored = answer(1, q.label[:-20], ["U.S. citizen"])
    assert run(q, stored) == MatchResult(NEEDS, "protected")


@pytest.mark.parametrize("q", ALL_REAL, ids=lambda q: q.field_name)
def test_empty_store_fills_nothing(q):
    assert run(q) == MatchResult(NEEDS, "none") or run(q) == MatchResult(NEEDS, "protected")


@pytest.mark.parametrize("q", [q for q in ALL_REAL if q.field_type != FieldType.FILE],
                         ids=lambda q: q.field_name)
def test_exact_stored_answer_on_real_questions(q):
    value = q.options[0].label if q.options else "stored"
    result = run(q, answer(7, q.label, value))
    category = classify_category(q.label, q.description, q.category)
    if category == L and len(q.options) == 1:
        assert result == MatchResult(NEEDS, "protected")
        return
    assert (result.status, result.reason, result.confidence, result.answer_id) == (
        FILLED, "exact", 1.0, 7)
    if q.field_type == FieldType.SINGLE_SELECT:
        assert result.value == q.options[0].value
    elif q.field_type == FieldType.MULTI_SELECT:
        assert result.value == [q.options[0].value]


@pytest.mark.parametrize("start,key", [
    ("First Name", "first_name"), ("Last Name", "last_name"), ("Email", "email"),
    ("Phone", "phone"), ("Location", "location"),
    ("Preferred First Name", "preferred_name"),
])
def test_field_map_on_real_platform_fields(start, key):
    stored = answer(3, "Unrelated wording", "value", key=f"profile.{key}")
    assert run(real(start), stored) == MatchResult(FILLED, "field_map", 1.0, "value", 3)


def test_resume_file_is_never_filled_from_the_store():
    assert run(real("Resume/CV"), answer(1, "Resume/CV", "cv.pdf")).status == NEEDS


# ------------------------------------------------------------------------- traps

@pytest.mark.parametrize("stored,asked", [
    # opposite question about the same subject
    ("Are you authorized to work in the United States?",
     "Will you require sponsorship to work in the United States?"),
    # negation
    ("Are you authorized to work in the United States?",
     "Are you not authorized to work in the United States?"),
    ("Do you require visa sponsorship?", "Do you not require visa sponsorship?"),
    # inverted
    ("Do you require sponsorship to work here?",
     "Can you work here without sponsorship?"),
    # different country
    ("Are you authorized to work in the United States?",
     "Are you authorized to work in the United Kingdom?"),
    ("Are you authorized to work in Austria?", "Are you authorized to work in Australia?"),
    # now versus now or in the future
    ("Do you now require visa sponsorship?",
     "Do you now or in the future require visa sponsorship?"),
    # compound
    ("Are you authorized to work in the United States?",
     "Are you authorized to work in the United States without sponsorship?"),
    # age
    ("Are you at least 18 years of age?", "Are you at least 21 years of age?"),
    ("Do you hold an active security clearance?",
     "Have you held an active security clearance?"),
    ("Are you a U.S. citizen?", "Are you a U.S. citizen or green card holder?"),
    ("I agree to the terms of service", "I agree to the new terms of service"),
    ("Have you been convicted of a felony?", "Have you ever been convicted of a felony?"),
])
def test_eligibility_and_legal_are_never_near_matched(stored, asked):
    for value in (True, False, "Yes", "No"):
        for category in (G, E):
            result = run(yes_no(asked), answer(1, stored, value, category=category))
            assert result.status == NEEDS and result.value is None
            assert result.reason in ("protected", "none")


def test_near_identical_eligibility_question_reports_protected():
    stored = answer(1, "Are you authorized to work in Austria?", True, category=E)
    result = run(yes_no("Are you authorized to work in Australia?"), stored)
    assert result == MatchResult(NEEDS, "protected")


def test_protected_answer_is_not_offered_to_an_unrecognised_question():
    stored = answer(1, "Do you hold a Schengen pass?", "Yes", category=E)
    assert run(yes_no("Do you hold a Schengen card?"), stored) == MatchResult(NEEDS, "protected")


def test_nothing_is_derived_from_a_canonical_key():
    stored = answer(1, "Work authorization", True, key="standing.work_authorization",
                    category=E)
    assert run(yes_no(AUTHORIZED), stored).status == NEEDS
    assert run(yes_no(SPONSOR), stored).status == NEEDS


@pytest.mark.parametrize("label", [
    "Can you legally work in Germany?",
    "Are you 18 or older?",
    "Do you need an H-1B transfer?",
    "Are you a US person as defined by export regulations?",
    "Do you hold TS/SCI?",
    "Do you have the right to work in Ireland?",
    "¿Está autorizado para trabajar en España?",
    "Are you subject to any sanctions?",
])
def test_eligibility_wording(label):
    assert classify_category(label, "", G) == E


@pytest.mark.parametrize("label", [
    "I certify that the information is true", "Privacy Notice", "Do you consent?",
    "I have read and accept the above", "By submitting you accept",
])
def test_legal_wording(label):
    assert classify_category(label, "", G) == L


@pytest.mark.parametrize("label", [
    "Which certifications do you hold?", "Describe your work in terms of impact",
    "What languages do you speak?", "Manage a team?", "Which city do you live in?",
])
def test_general_wording(label):
    assert classify_category(label, "", G) == G


def test_description_can_make_a_general_label_protected():
    q = yes_no("Please answer", description="<p>Do you require visa sponsorship?</p>")
    stored = answer(1, "Please answer!!", "Yes")
    assert run(q, answer(1, "Please answer now", "Yes")).reason in ("protected", "none")
    assert classify_category(q.label, q.description, G) == E
    assert run(q, stored).reason == "exact"


def test_single_attestation_is_not_filled_from_a_stored_answer():
    box = ask("I agree to the privacy policy", FieldType.BOOLEAN)
    assert run(box, answer(1, box.label, True, category=L)) == MatchResult(NEEDS, "protected")
    select = ask("Please confirm", FieldType.SINGLE_SELECT, ["I agree to the terms"])
    stored = answer(1, "Please confirm", "I agree to the terms")
    assert run(select, stored) == MatchResult(NEEDS, "protected")


# ----------------------------------------------------------------------- options

@pytest.mark.parametrize("value,options,expected", [
    (True, ["Yes", "No"], "0"),
    (False, ["Yes", "No"], "1"),
    (False, ["No", "Yes"], "0"),
    ("yes", ["YES ", "No"], "0"),
    (True, ["Yes, I will need sponsorship", "No, I will not"], None),
    (True, ["I am authorized", "I am not authorized"], None),
    ("Yes", ["Yes - citizen", "Yes - visa holder", "No"], None),
    ("No", ["Not now", "None of the above"], None),
    ("Yes", ["Yes", "Yes."], None),                     # two equal options
    ("C++", ["C#", "C++"], "1"),
    ("C", ["C#", "C++"], None),
    (8, ["Less than 5", "5-8", "8+"], None),
    (5.0, ["4", "5"], "1"),
    ("8+", ["Less than 5", "5-8", "8+"], "2"),
])
def test_option_mapping(value, options, expected):
    result = run(ask("Pick one", FieldType.SINGLE_SELECT, options),
                 answer(1, "Pick one", value))
    if expected is None:
        assert result == MatchResult(NEEDS, "no_option")
    else:
        assert (result.status, result.value) == (FILLED, expected)


def test_numbers_are_not_compared_with_internal_option_values():
    q = yes_no("Pick one")
    for value in (1, "1", 0):
        assert run(q, answer(1, "Pick one", value)) == MatchResult(NEEDS, "no_option")


def test_non_numeric_option_value_may_be_used():
    q = ask("Country", FieldType.SINGLE_SELECT, [("United States of America", "USA")])
    assert run(q, answer(1, "Country", "usa")).value == "USA"


def test_label_and_value_pointing_at_different_options_is_ambiguous():
    q = ask("Pick", FieldType.SINGLE_SELECT, [("yes", "a"), ("No", "yes")])
    assert run(q, answer(1, "Pick", "yes")).reason == "no_option"


def test_next_candidate_is_tried_before_giving_up():
    q = yes_no("Remote?")
    result = run(q, answer(1, "Remote?", "Sometimes", company="Acme"),
                 answer(2, "Remote?", True))
    assert (result.answer_id, result.value) == (2, "1")


@pytest.mark.parametrize("value,expected", [
    (["Python", "Go"], ["1", "0"]),
    ("Go", ["0"]),
    (["Python", "Cobol"], None),
    ([], None),
])
def test_multi_select(value, expected):
    q = ask("Languages", FieldType.MULTI_SELECT, ["Go", "Python"])
    result = run(q, answer(1, "Languages", value))
    assert result.value == expected
    assert result.status == (NEEDS if expected is None else FILLED)


@pytest.mark.parametrize("field_type,value,expected", [
    (FieldType.TEXT, True, "Yes"),
    (FieldType.TEXT, 3.0, "3"),
    (FieldType.TEXT, "   ", None),
    (FieldType.TEXT, ["a", "b"], None),
    (FieldType.NUMBER, "5", 5),
    (FieldType.NUMBER, "2.5", 2.5),
    (FieldType.NUMBER, "five", None),
    (FieldType.NUMBER, True, None),
    (FieldType.NUMBER, "nan", None),
    (FieldType.DATE, "2027-01-15", "2027-01-15"),
    (FieldType.DATE, "in two weeks", None),
    (FieldType.BOOLEAN, True, True),
    (FieldType.BOOLEAN, False, None),            # required box cannot stay unticked
    (FieldType.BOOLEAN, "maybe", None),
    (FieldType.UNSUPPORTED, "x", None),
])
def test_value_shape(field_type, value, expected):
    assert run(ask("Field", field_type), answer(1, "Field", value)).value == expected


def test_optional_checkbox_may_stay_unticked():
    q = ask("Send me news", FieldType.BOOLEAN, required=False)
    result = run(q, answer(1, "Send me news", False))
    assert (result.status, result.value) == (FILLED, False)


# ------------------------------------------------------- order, scope, near, alias

def test_company_specific_first_then_lowest_id_regardless_of_input_order():
    rows = [answer(2, "Why us?", "global"), answer(9, "Why us?", "nine", company="ACME"),
            answer(5, "Why us?", "five", company="acme")]
    q = ask("Why us?")
    assert run(q, *rows) == run(q, *reversed(rows)) == MatchResult(
        FILLED, "exact", 1.0, "five", 5)


def test_another_company_answer_is_never_used():
    stored = answer(1, "Have you worked here before?", "Yes", company="Figma")
    assert run(yes_no(stored.question), stored, company="Stripe") == MatchResult(NEEDS, "none")


def test_alias_and_optional_marker():
    stored = answer(1, "Portfolio", "url", aliases=["Personal site"])
    assert run(ask("Personal Site (optional)"), stored).reason == "alias"


def test_near_match_asks_once_and_a_rejection_is_remembered():
    q = ask("How did you hear about this role?")
    stored = answer(4, "How did you hear about this job?", "A friend")
    result = run(q, stored)
    assert (result.status, result.reason, result.value, result.answer_id) == (
        CONFIRM, "near", "A friend", 4)
    assert 0.85 <= result.confidence < 1.0
    assert result == run(q, stored)
    rejected = answer(4, stored.question, "A friend", rejected=[q.label])
    assert run(q, rejected) == MatchResult(NEEDS, "none")


def test_rejected_pair_is_not_filled_by_alias():
    stored = answer(1, "Other", "v", aliases=["Asked"], rejected=["Asked"])
    assert run(ask("Asked"), stored).status == NEEDS


def test_near_match_that_does_not_fit_the_options():
    q = yes_no("How did you hear about this role?")
    stored = answer(1, "How did you hear about this job?", "A friend")
    assert run(q, stored) == MatchResult(NEEDS, "no_option")


@pytest.mark.parametrize("stored,asked", [
    ("Years of C# experience", "Years of C++ experience"),
    ("Expected salary ($)", "Expected salary (€)"),
])
def test_dropped_symbols_stop_an_automatic_fill(stored, asked):
    result = run(ask(asked), answer(1, stored, "5"))
    assert result.status == CONFIRM and result.confidence < 1.0


def test_demographic_question_near_match_only_asks():
    stored = answer(1, "Gender identity", "Female", category=D)
    q = ask("Gender identit", FieldType.SINGLE_SELECT, ["Female", "Male"], category=D)
    assert run(q, stored).status == CONFIRM


def test_field_map_is_skipped_for_a_protected_label_and_kept_with_a_privacy_note():
    stored = answer(1, "Where", "Town", key="profile.location")
    q = ask("Are you authorized to work in this location?", field_name="location")
    assert run(q, stored).status == NEEDS
    noted = ask("Email", field_name="email", description="See our privacy policy")
    mail = answer(2, "Mail", "a@example.com", key="profile.email")
    assert run(noted, mail).reason == "field_map"


def test_blank_label_never_matches():
    assert run(ask("?"), answer(1, "!", "v")).status == NEEDS
