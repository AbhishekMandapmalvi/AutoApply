"""Questions in new wordings, answered from stored facts (#233). All data here is made up."""

from __future__ import annotations

import pytest

from answers import shared
from answers.coverage import known_answers
from answers.models import Answer, Category, FieldType, Option, Question

US = " (job location: United States)"
STATES = ("Alabama", "Alaska", "Arizona", "Arizona - Phoenix Metro", "Colorado",
          "New York", "New York - New York City Metro", *(f"Place {i}" for i in range(20)))
CITIES = ("Phoenix, Arizona", "Denver, Colorado", "New York City, New York",
          *(f"Town {i}, Alabama" for i in range(20)))


def stored(**values):
    return [Answer(i, "standing", k.replace("__", "."), k, v, "text", Category.GENERAL, None,
                   "manual", (), (), "t", "t") for i, (k, v) in enumerate(values.items(), 1)]


def fill(label, options, answers, category=Category.GENERAL, field=FieldType.SINGLE_SELECT):
    question = Question("f", label, field, True, category, tuple(Option(o, o) for o in options))
    same = shared.identify(question, "Acme")
    found = same and shared.fill(same, question, known_answers(answers, "Acme"))
    return found[0] if found else None


def home(city, state, country="United States"):
    return stored(profile__city=city, profile__state=state, profile__country=country,
                  profile__zip_code="00000")


@pytest.mark.parametrize(("city", "state", "chosen"), [
    ("Mobile", "AL", "Alabama"),
    ("Mobile", "alabama", "Alabama"),
    ("Phoenix", "AZ", "Arizona - Phoenix Metro"),
    ("Tempe", "AZ", None),                      # part of the metro area or not: not known
    ("New York", "NY", "New York - New York City Metro"),
    ("Buffalo", "NY", None),
    ("Dallas", "TX", None),                     # not in the list
    ("Pune", "Maharashtra", None),
])
def test_state_lists(city, state, chosen):
    assert fill("Where do you currently reside?", STATES, home(city, state)) == chosen


@pytest.mark.parametrize(("city", "state", "chosen"), [
    ("Denver", "CO", "Denver, Colorado"), ("New York", "NY", "New York City, New York"),
    ("Boulder", "CO", None)])
def test_city_lists(city, state, chosen):
    label = "Select the metropolitan area to closest to your city of residence."
    assert fill(label, CITIES, home(city, state)) == chosen


def test_a_us_list_is_not_for_someone_abroad():
    assert fill("Where do you currently reside?", STATES, home("Mobile", "AL", "Canada")) is None
    assert fill("Where do you currently reside?", STATES, stored(profile__state="AL")) is None


def test_city_state_and_zip_in_one_field():
    label = "In what City, State and Zip are you currently residing?"
    assert fill(label, (), home("Denver", "CO"), field=FieldType.TEXT) == "Denver, CO, 00000"
    assert fill(label, (), stored(profile__city="Denver"), field=FieldType.TEXT) is None


DATADOG = ("Yes, no restriction.", "Yes, but I will need sponsorship in the future.",
           "No, I need sponsorship now.")
LYFT = ("I am authorized to work for any employer in the country in which this position is based.",
        "I require/will require Acme's sponsorship to obtain work authorization in the country in "
        "which this position is based (e.g. H-1B, TN, etc.)",
        "My status to work in the country in which this position is based is unknown.")


@pytest.mark.parametrize(("status", "full_time", "plain"), [
    ("Permanent resident (green card)", 0, 0), ("F-1 STEM OPT", 1, 1), ("H-1B", 2, 1),
    ("No permission to work in the U.S.", 2, 1), ("Other work permit (EAD)", None, None)])
def test_permission_and_sponsorship_in_one_choice(status, full_time, plain):
    answers = stored(core__us_status=status)
    for label, options, chosen in (
            ("Are you legally authorised to work full-time in the country where this job is based?",
             DATADOG, full_time), ("Work Authorization", LYFT, plain)):
        found = fill(label + US, options, answers, Category.ELIGIBILITY)
        assert found == (None if chosen is None else options[chosen])
        elsewhere = fill(label + " (job location: Canada)", options, answers, Category.ELIGIBILITY)
        assert elsewhere is None


def test_the_owner_s_own_sponsorship_answer_goes_first():
    answers = stored(core__us_status="H-1B", shared__requires_sponsorship__US="No")
    assert fill("Work Authorization" + US, LYFT, answers, Category.ELIGIBILITY) is None


def test_the_right_to_work_where_the_owner_lives():
    label = "Are you legally authorized to work in the country you reside?" + US
    answers = [*home("Toronto", "ON", "Canada"), *stored(core__citizenship=["Canada"])]
    assert fill(label, ("Yes", "No"), answers, Category.ELIGIBILITY) == "Yes"
    abroad = [*home("Toronto", "ON", "Canada"), *stored(core__us_status="U.S. citizen")]
    assert fill(label, ("Yes", "No"), abroad, Category.ELIGIBILITY) is None


def test_extending_a_work_permit_is_sponsorship():
    label = ("Will you require Acme's sponsorship to continue or extend your work authorization "
             "status?" + US)
    answers = stored(core__us_status="H-1B")
    assert fill(label, ("Yes", "No"), answers, Category.ELIGIBILITY) == "Yes"


COMMUTE = ("Boxers are expected to work from the office a minimum of 3 days per week. Are you "
           "willing to relocate and commute to this position's designated office?")


@pytest.mark.parametrize(("moves", "office", "chosen"), [
    (True, "Yes", "Yes"), (True, "No", None), (False, "Yes", None), (True, None, None)])
def test_moving_and_commuting_needs_both(moves, office, chosen):
    answers = stored(standing__willing_to_relocate=moves,
                     **({"shared__works_from_office": office} if office else {}))
    assert fill(COMMUTE, ("Yes", "No"), answers) == chosen


def test_living_nearby_or_moving():
    options = ("I am willing to relocate before starting employment.",
               "I am not willing to relocate before starting employment.",
               "I already reside near an office.")
    label = ("This position is based in the United States. Do you currently reside in commutable "
             "proximity to an Acme Office located in Seattle or are you open to relocating? "
             "(job location: Seattle, WA)")
    for moves, chosen in ((True, options[0]), (False, None)):
        answers = stored(standing__willing_to_relocate=moves)
        assert fill(label, options, answers, Category.ELIGIBILITY) == chosen
        assert fill("Do you currently live near one of these locations or will you relocate to "
                    "one?", ("Yes", "No"), answers) == ("Yes" if moves else None)


@pytest.mark.parametrize("label", [
    "Are you willing to work from our Headquarters in Redwood City, CA, full-time, 5 days a week?",
    "Are you open to work on a hybrid setting in Miami or New York?"])
def test_office_wordings(label):
    assert fill(label, ("Yes", "No"), stored(shared__works_from_office="Yes")) == "Yes"
    assert fill(label, ("Yes", "No"), stored(shared__works_from_office="No")) is None


@pytest.mark.parametrize("label", [
    "Are you currently based in NY, Seattle, or Boston?",
    "Are you located within commuting distance of our headquarters and available for in-person "
    "interviews?",
    "If you are not currently located within a reasonable commuting distance of the job location, "
    "are you willing to relocate at your own expense?"])
def test_these_are_still_asked(label):
    answers = [*home("Denver", "CO"), *stored(standing__willing_to_relocate=True,
                                              shared__works_from_office="Yes")]
    assert fill(label, ("Yes", "No"), answers) is None


@pytest.mark.parametrize(("label", "software", "total", "chosen"), [
    ("Do you have 5+ years of professional work experience?", 6, 8, "Yes"),
    ("Do you have 5+ years of professional work experience?", 2, 3, "No"),
    ("Do you have 5+ years of professional work experience?", 3, 8, None),
    ("Do you have 5+ years of professional work experience?", 8, 3, None),     # contradiction
    ("Do you have five (5) or more years of software engineering experience in a "
     "professional/work environment?", 6, 6, "Yes"),
    ("Do you have 3+ years of professional experience writing Go in production?", 2, 2, "No"),
    ("Do you have 3+ years of professional experience writing Go in production?", 6, 6, None),
    ("Do you have 4.5+ years of experience as a backend engineer? (Please do not include "
     "internships.)", 4, 4, "No"),
    ("Do you have 5+ years of experience with Golang?", 2, 2, None),           # may be a hobby
])
def test_a_minimum_of_years(label, software, total, chosen):
    answers = stored(shared__years_software=software, standing__years_experience=total)
    assert fill(label, ("Yes", "No"), answers) == chosen


def test_ranges_of_years_of_one_kind_of_work():
    label = "How many years of professional experience do you have in this type of role?"
    ranges = ("0-2 years", "3-4 years", "5-10 years", "10+ years")
    for total, chosen in ((2, ranges[0]), (4, None), (12, None)):
        assert fill(label, ranges, stored(standing__years_experience=total)) == chosen


@pytest.mark.parametrize(("level", "chosen"), [
    ("Master's degree", "Yes"), ("Bachelor's degree", "Yes"), ("Associate degree", "No"),
    ("Bootcamp", None)])
def test_a_degree_or_higher(level, chosen):
    answers = stored(shared__education_level=level)
    assert fill("Do you have a Bachelor\u2019s Degree or higher?", ("Yes", "No"), answers) == chosen


def test_ethnicity_may_mean_hispanic_or_not():
    options = ("Hispanic or Latino", "Not Hispanic or Latino", "I don't wish to answer")
    found = fill("Please identify your ethnicity.", options,
                 stored(demographic__hispanic_latino="No"), Category.DEMOGRAPHIC,
                 FieldType.MULTI_SELECT)
    assert found == ["Not Hispanic or Latino"]
