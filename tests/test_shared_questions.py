"""Which form questions share an answer (#220), with wordings of real forms."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from answers import shared
from answers.models import Category, FieldType, Option, Question
from core.job_facets import country_in, country_name

US = " (job location: United States)"


def ask(label, *options, category=Category.GENERAL, kind=None):
    kind = kind or (FieldType.SINGLE_SELECT if options else FieldType.TEXT)
    return Question("f", label, kind, True, category,
                    tuple(Option(o, str(i)) for i, o in enumerate(options)))


def eligibility(label, *options):
    return ask(label, *(options or ("Yes", "No")), category=Category.ELIGIBILITY)


def key(question, company=""):
    found = shared.identify(question, company)
    return found.keys[0] if found else None


def answers(**values):
    return {k.replace("__", "."): SimpleNamespace(id=i, value=v)
            for i, (k, v) in enumerate(values.items(), 1)}


@pytest.mark.parametrize(("label", "expected"), [
    ("Are you legally authorized to work in the United States?", "work_authorization.US"),
    ("Are you authorized to work in the country for which you applied?" + US,
     "work_authorization.US"),
    ("Are you legally authorized to work in India?", "work_authorization.IN"),
    ("Will you now (or in the future) require visa sponsorship in order to work in the US?",
     "requires_sponsorship.US"),
    ("Will you now or in the future require sponsorship for employment visa status "
     "(e.g., H-1B visa status)?" + US, "requires_sponsorship.US"),
    ("Will you now or in the future require Samsara to commence (\u201csponsor\u201d) an "
     "immigration case in order to employ you?" + US, "requires_sponsorship.US"),
])
def test_right_to_work_questions_are_shared_by_country(label, expected):
    assert key(eligibility(label)) == f"shared.{expected}"


@pytest.mark.parametrize("question", [
    eligibility("Are you authorized to work in the United States without sponsorship?"),
    eligibility("Are you authorized to work in the US for any employer?"),
    eligibility("Are you permanently authorized to work in the United States?"),
    eligibility("Are you authorized to work in the country you reside in?" + US),
    eligibility("Are you authorized to work in the United States?",
                "Yes", "Yes, with sponsorship", "No"),
    eligibility("Are you authorized to work in the United States or Canada?"),
    eligibility("Are you authorized to work here? (job location: Austin, TX; Toronto, Canada)"),
    eligibility("Are you a U.S. citizen or U.S. person?"),
    eligibility("If yes, will you in the future require sponsorship?" + US),
    ask("Are you authorized to work in the United States?", "Yes", "No", category=Category.LEGAL),
    ask("Have you ever been employed by PwC?", "Yes", "No"),
    ask("Are you willing to relocate and work 5 days in the office?", "Yes", "No"),
    ask("Are you willing to relocate at your own expense?", "Yes", "No"),
    ask("What is your highest level of experience?", "Low", "High"),
    ask("Do you identify as transgender?", "Yes", "No", category=Category.DEMOGRAPHIC),
])
def test_anything_else_is_asked_in_its_own_words(question):
    assert key(question, "Compass") is None


def test_worked_here_before_is_shared_only_as_a_no():
    question = ask("Have you previously been employed by Acme?", "Yes", "No, never")
    same = shared.identify(question, "Acme")
    assert same.keys == ("shared.worked_before",)
    assert shared.fill(same, question, answers(shared__worked_before="No")) == ("1", 1)
    assert shared.fill(same, question, answers(shared__worked_before="Yes")) is None


@pytest.mark.parametrize(("question", "stored", "chosen"), [
    (ask("Highest level of education completed", "Bachelors", "Masters", "PhD"),
     {"shared__education_level": "Master's degree"}, "1"),
    (ask("How did you hear about us?", "LinkedIn", "Employee referral"),
     {"shared__heard_from": "Someone I know"}, None),
    (ask("How did you hear about us?", "LinkedIn ad", "LinkedIn post"),
     {"shared__heard_from": "LinkedIn"}, None),              # two could be meant
    (ask("How did you hear about us?"), {"shared__heard_from": "LinkedIn"}, "LinkedIn"),
    (ask("If you are based in the US, what is your veteran status?",
         "I am a protected veteran", "I am not a protected veteran", "I don't wish to answer",
         category=Category.DEMOGRAPHIC),
     {"demographic__veteran_status": "I am not a veteran"}, "1"),
    (ask("Race", "Asian", "White", "Decline to self-identify", category=Category.DEMOGRAPHIC),
     {"demographic__race_ethnicity": "I don't wish to answer"}, "2"),
    (ask("Disability", "Yes, I have a disability", "No, I do not have a disability",
         "I do not wish to answer", category=Category.DEMOGRAPHIC),
     {"demographic__disability_status": "No"}, "1"),
    (ask("Legal address"), {"profile__address_line1": "1 Main St"}, None),    # incomplete
])
def test_an_answer_fills_only_the_one_choice_that_means_the_same(question, stored, chosen):
    found = shared.fill(shared.identify(question), question, answers(**stored))
    assert (found[0] if found else None) == chosen


@pytest.mark.parametrize("question", [
    eligibility("Are you legally authorized to work in the United States?"),
    eligibility("Will you now or in the future require sponsorship?" + US),
    ask("Have you ever worked at Acme?", "Yes", "No"),
    ask("How did you hear about Acme?"),
    ask("Highest degree", "Bachelors"),
    ask("Current company"),
    ask("Race", "Asian", category=Category.DEMOGRAPHIC),
    ask("Gender", "Male", category=Category.DEMOGRAPHIC),
    ask("Veteran status", "Yes", category=Category.DEMOGRAPHIC),
    ask("Disability status", "Yes", category=Category.DEMOGRAPHIC),
    ask("Sexual orientation", "Gay", category=Category.DEMOGRAPHIC),
])
def test_the_question_for_the_owner_is_recognised_again(question):
    same = shared.identify(question, "Acme")
    again = shared.identify(same.asked(question))
    assert (again.keys, again.question) == (same.keys, same.question)


def test_follow_ups():
    text = ask("If you answered yes, please explain")
    assert shared.follows(text) == "yes"
    assert shared.follows(ask("If no, why?")) == "no"
    assert shared.follows(ask("If you are based in the US, where?")) is None
    assert shared.not_applicable(text) == "N/A"
    assert shared.not_applicable(ask("If yes, which?", "A", "Not applicable")) == "1"
    assert shared.not_applicable(ask("If yes, which?", "A", "B")) is None


@pytest.mark.parametrize(("text", "code"), [
    ("work in the United States", "US"), ("work in the U.S.?", "US"), ("based in the UK", "GB"),
    ("sponsorship from us", None), ("US or Canada", None), ("New Mexico", None), ("", None)])
def test_country_in(text, code):
    assert country_in(text) == code


def test_country_name():
    assert (country_name("US"), country_name("GB")) == ("United States", "United Kingdom")


# ---- standard answers (#222) ----------------------------------------------------------------

@pytest.mark.parametrize(("question", "expected"), [
    (ask("Are you willing to work from the office(s) listed on the job description?", "Yes", "No"),
     "shared.works_from_office"),
    (ask("This role is based in our Boston, MA office. Will you come into the Boston office "
         "five (5) times per week for this role?", "Yes", "No"), "shared.works_from_office"),
    (ask("This is a hybrid role working near one of our hubs. Do you currently live near one of "
         "these locations or will you relocate to one?", "Yes", "No"), None),
    (ask("Are you currently based in NY, Seattle, or Boston?", "Yes", "No"), None),
    (ask("Are you subject to any non-compete restrictions?", "Yes", "No"),
     "shared.restrictive_agreement"),
    (ask("Current Title"), "shared.current_title"),
    (ask("What school are you currently attending / did you graduate from?"), "shared.school"),
    (ask("Years of Experience: Total Amount"), "standing.years_experience"),
    (ask("Years of Experience: Relevant Experience"), None),
    (ask("What is your desired start date (i.e. two weeks notice)?"), "standing.start_date"),
    (ask("Desired salary"), "standing.salary_expectation"),
    (ask("Pronoun", "He/Him/His", "She/Her/Hers", category=Category.DEMOGRAPHIC),
     "demographic.pronouns"),
    (ask("Are you Hispanic/Latino?", "Yes", "No", category=Category.DEMOGRAPHIC),
     "demographic.hispanic_latino"),
])
def test_more_questions_with_a_standard_answer(question, expected):
    assert key(question, "Acme") == expected


def test_only_the_harmless_answer_holds_for_every_office_or_restriction():
    office = ask("Are you willing to work onsite from our office in Bengaluru?", "Yes", "No")
    bound = ask("Are you subject to any non-solicit restrictions?", "Yes", "No")
    for question, name, reused, other in (
            (office, "shared__works_from_office", "Yes", "No"),
            (bound, "shared__restrictive_agreement", "No", "Yes")):
        same = shared.identify(question)
        assert shared.fill(same, question, answers(**{name: reused}))
        assert shared.fill(same, question, answers(**{name: other})) is None


@pytest.mark.parametrize("standard", shared.standard_questions(["US", "IN"]),
                         ids=lambda s: s.key)
def test_every_standard_question_leads_back_to_its_key(standard):
    kind = FieldType.SINGLE_SELECT if standard.options else FieldType.TEXT
    question = Question("f", standard.question, kind, True, standard.category,
                        tuple(Option(o, o) for o in standard.options))
    same = shared.identify(question)
    assert same.keys[0] == standard.key
    for option in standard.options:                    # each choice maps to itself
        if same.only in (None, option):
            stored = {standard.key: SimpleNamespace(id=1, value=option)}
            assert shared.fill(same, question, stored) == (option, 1)


@pytest.mark.parametrize(("typed", "chosen"), [
    ("Masters", "1"), ("master's degree", "1"), ("PhD", "2"), ("Other", None)])
def test_an_answer_in_the_owner_s_own_words_is_mapped_if_clear(typed, chosen):
    question = ask("Highest degree", "Bachelor's", "Master's", "Doctorate")
    found = shared.fill(shared.identify(question), question,
                        answers(shared__education_level=typed))
    assert (found[0] if found else None) == chosen


def test_general_right_to_work_answers_count_only_at_home():
    stored = answers(profile__country="USA", standing__work_authorization=True)
    known = shared.with_home(stored)
    us = eligibility("Are you legally authorized to work in the United States?")
    india = eligibility("Are you legally authorized to work in India?")
    assert shared.fill(shared.identify(us), us, known) == ("0", 2)
    assert shared.fill(shared.identify(india), india, known) is None
    own = answers(profile__country="USA", standing__work_authorization=True,
                  **{"shared__work_authorization__US": "No"})
    assert shared.with_home(own)["shared.work_authorization.US"].value == "No"
    unknown = answers(profile__country="Somewhere", standing__work_authorization=True)
    assert "shared.work_authorization.US" not in shared.with_home(unknown)
