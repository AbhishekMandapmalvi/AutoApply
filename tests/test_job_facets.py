"""Place, level and sponsorship read from a posting (#210). Locations and sentences are
spelled as real job boards publish them."""

from __future__ import annotations

import time

import pytest

from core.job_facets import (
    Place,
    read_facets,
    read_level,
    read_limits,
    read_places,
    read_sponsorship,
)

NY = Place("US", "New York", "New York")
SF = Place("US", "California", "San Francisco")
BELLEVUE = Place("US", "Washington", "Bellevue")


@pytest.mark.parametrize(("location", "expected"), [
    ("New York, NY", [NY]),
    ("New York, New York, USA", [NY]),
    ("New York City", [NY]),
    ("New York, NY, United States of America", [NY]),
    ("Remote - NY", [Place("US", "New York")]),
    ("San Francisco", [SF]),
    ("San Francisco, California", [SF]),
    ("San Francisco. CA / Bellevue, WA", [SF, BELLEVUE]),
    ("San Francisco, CA \u2022 New York, NY \u2022 United States", [SF, NY, Place("US")]),
    ("Livingston, NJ, New York, NY, Washington D.C., Dallas, TX", [
        Place("US", "New Jersey", "Livingston"), NY,
        Place("US", "District of Columbia", "Washington"), Place("US", "Texas", "Dallas")]),
    ("Washington, District of Columbia, USA",
     [Place("US", "District of Columbia", "Washington")]),
    ("St. Louis, MO", [Place("US", "Missouri", "Saint Louis")]),
    ("Bay Area, CA, United States of America",
     [Place("US", "California", "San Francisco Bay Area")]),
    ("McLean, Virginia", [Place("US", "Virginia", "McLean")]),
    ("US-CA-Menlo Park; US-WA-Bellevue", [Place("US", "California", "Menlo Park"), BELLEVUE]),
    ("US-MA-Remote; US-CT-Remote", [Place("US", "Massachusetts"), Place("US", "Connecticut")]),
    ("US NY - Remote", [Place("US", "New York")]),
    ("CA-Quebec-Remote", [Place("CA", "Quebec")]),
    ("CA-Ontario-Toronto", [Place("CA", "Ontario", "Toronto")]),
    ("GB-London", [Place("GB", None, "London")]),
    ("DE-Berlin-Das Center", [Place("DE", None, "Berlin")]),
    ("AU-Perth-WW", [Place("AU", None, "Perth")]),
    ("PH-Philippines-Remote", [Place("PH")]),
    ("Remote - US", [Place("US")]),
    ("Remote, Canada; Remote, United States", [Place("CA"), Place("US")]),
    ("Texas Remote", [Place("US", "Texas")]),
    ("California, USA, Remote", [Place("US", "California")]),
    ("Remote - NJ Metro", [Place("US", "New Jersey")]),
    ("Remote - UK", [Place("GB")]),
    ("London - UK2", [Place("GB", None, "London")]),
    ("London, England, United Kingdom", [Place("GB", None, "London")]),
    ("Toronto, ON, Canada", [Place("CA", "Ontario", "Toronto")]),
    ("Vancouver, BC", [Place("CA", "British Columbia", "Vancouver")]),
    ("Munich, DE", [Place("DE", None, "Munich")]),
    ("M\u00fcnchen, Bayern, Germany", [Place("DE", "Bayern", "Munich")]),
    ("S\u00e3o Paulo, Sao Paulo, Brazil", [Place("BR", None, "Sao Paulo")]),
    ("Wilmington, DE", [Place("US", "Delaware", "Wilmington")]),
    ("Bangalore, India", [Place("IN", None, "Bengaluru")]),
    ("Singapore, Singapore", [Place("SG")]),
    ("Atlanta, Georgia, United States", [Place("US", "Georgia", "Atlanta")]),
    ("Dublin", [Place("IE", None, "Dublin")]),
    ("Dublin, CA", [Place("US", "California", "Dublin")]),
    ("Smallville", [Place(None, None, "Smallville")]),
])
def test_places(location, expected):
    assert list(read_places(location)) == expected


@pytest.mark.parametrize("location", [
    "", "Hybrid", "In-Office", "Distributed", "Remote", "Anywhere", "Hybrid; In-Office",
    "Remote, North America", "TBD", " , ; - ",
])
def test_no_place_is_not_guessed(location):
    assert read_places(location) == ()


@pytest.mark.parametrize(("title", "expected"), [
    ("Program Manager", "unstated"),
    ("Senior Program Manager", "senior"),
    ("Sr. Technical Program Manager", "senior"),
    ("Lead Data Engineer", "senior"),
    ("Staff Technical Program Manager", "staff"),
    ("Principal Program Manager - Migrations", "staff"),
    ("Senior Staff Engineer", "staff"),
    ("Associate Technical Program Manager", "entry"),
    ("Associate Director, Quality", "director"),
    ("Software Engineer, New Grad", "entry"),
    ("AI Product Manager - MBA Intern (Summer 2027)", "intern"),
    ("Internal Tools Engineer", "unstated"),
    ("Chief of Staff", "unstated"),
    ("Lead Generation Specialist", "unstated"),
    ("VP, Sales", "director"),
])
def test_level(title, expected):
    assert read_level(title) == expected


@pytest.mark.parametrize("sentence", [
    "Candidates must be authorized to work in the United States without the need for current"
    " or future company sponsorship.",
    "Toast will not sponsor applicants for work visas for this role.",
    "At this time, Appian will not sponsor a new applicant for employment authorization for"
    " this position.",
    "Please note: We\u2019re unable to sponsor employment visas at this time.",
    "Work authorization that does not require company sponsorship now or in the future.",
    "Relocation assistance or visa sponsorship will not be provided for this role.",
    "We are unable to sponsor or take over sponsorship of an employment Visa at this time.*",
    "Visa sponsorship is NOT provided for this position.",
    "Visa sponsorship is not available for this role.",
    "process will be conducted primarily in English.Toast will not sponsor applicants for work"
    " visas for this role",
])
def test_sponsorship_refused(sentence):
    assert read_sponsorship(f"We build things.\n{sentence}\nApply now.") == "refused"


@pytest.mark.parametrize("sentence", [
    "Visa sponsorship is available for this role.",
    "We offer visa sponsorship.",
    "We do sponsor visas!",
])
def test_sponsorship_offered(sentence):
    assert read_sponsorship(f"We build things. {sentence}") == "offered"


@pytest.mark.parametrize("text", [
    "", "We build things.",
    "Understanding of card network rules (Visa, Mastercard) and how sponsor banks fit in.",
    "Build the package in the sponsoring agency's system and support candidates.",
    "Eligibility to obtain clearance (screening sponsored by us where candidates need it)",
    "Project management experience with visa/work permit transfers and green card sponsorship.",
    "You will not travel. Find an executive sponsor for each project.",
])
def test_sponsorship_unstated(text):
    assert read_sponsorship(text) == "unstated"


def test_a_refusal_wins_over_an_offer():
    assert read_sponsorship("We offer visa sponsorship. We will not sponsor visas for this role."
                            ) == "refused"


def test_remote_comes_from_the_feed_or_the_text():
    assert read_facets("A", "Remote - US", None, "").remote
    assert read_facets("A", "Distributed", None, "").remote
    assert read_facets("A", "Paris", True, "").remote
    assert not read_facets("A", "Paris", None, "We like remote work").remote


def test_long_text_without_breaks_is_read_quickly():
    started = time.perf_counter()
    read_sponsorship("sponsor visa candidates not " * 4000)
    read_places("a - " * 2000)
    assert time.perf_counter() - started < 5


@pytest.mark.parametrize(("text", "expected"), [
    ("Must be a U.S. Citizen.", {"citizen"}),
    ("U.S. citizenship is required for this role.", {"citizen"}),
    ("This role requires US Citizenship", {"citizen"}),
    ("U.S. Citizenship: Required due to federal law", {"citizen"}),
    ("Applicants must be U.S. citizens physically located on U.S. soil.", {"citizen"}),
    ("You must be a United States Citizen (a citizen by law, birth, or naturalization)", {"citizen"}),
    ("This position is restricted to US citizens or lawful permanent residents", {"resident"}),
    ("Must be a US citizen or green card holder", {"resident"}),
    ("What We Require\nU.S. Person Required", {"resident"}),
    ("Must be a U.S. Person (i.e. U.S. citizen, U.S. national, or refugee). This position may also"
     " perform work that can only be performed by a U.S. citizen.", {"resident"}),
    ("Active US Security clearance, or eligibility and willingness to obtain one", {"clearance"}),
    ("What We Require\nA US security clearance at the Secret designation or above.", {"clearance"}),
    ("Must be able to complete an SF-86 background investigation.", {"clearance"}),
    ("Active UK Security Clearance (SC level minimum, DV preferred)", {"clearance"}),
    ("U.S. Citizenship and an active Top Secret clearance", {"citizen", "clearance"}),
    # The stricter rule counts.
    ("Must be a U.S. person.\nMust be a U.S. citizen.", {"citizen"}),
    # A rule stays one below a list of wishes; the next heading ends the wishes.
    ("Nice to have:\nCobol\nYou must be a U.S. citizen", {"citizen"}),
    ("What We Value\nCuriosity\nWhat We Require\nActive Secret clearance", {"clearance"}),
])
def test_who_a_job_is_limited_to(text, expected):
    assert read_limits("Engineer", text) == expected


@pytest.mark.parametrize("text", [
    "", "We build things for citizens.",
    "All applicants are considered regardless of race, citizenship or US citizenship status.",
    "We do not discriminate on the basis of US citizenship; this is required by law.",
    "There is no citizenship requirement. The employee must be on US soil.",
    "Tables must be first-class citizens.",
    "We encourage Singapore citizens to apply; you must have a right to work there.",
    "Active US Security clearance is beneficial, but not necessary.",
    "TS/SCI security clearance is a plus, but not a requirement.",
    "Willingness to obtain a U.S. security clearance preferred.",
    "What We Value\nCuriosity\n\nActive US Security clearance, or eligibility to obtain one",
    "Preferred Qualifications\nActive Secret clearance",
    "For USG: An active U.S. security clearance is required\n"
    "For all other roles: An active U.S. security clearance is a plus but not required",
    "This position is eligible for a government clearance differential.",
    "Must handle tax clearances and customs clearance.",
    "Applicant must either be (A) a U.S. person,\ndefined as a U.S. citizen or national, or (B)"
    "\neligible to obtain the required export authorization.",
    "Able to work in South Korea with valid visa or Permanent Resident in South Korea",
    "You must have managed H-1B transfers and green card sponsorship.",
])
def test_no_limit_is_read_where_none_is_stated(text):
    assert read_limits("Engineer", text) == set()


def test_a_title_can_name_the_clearance():
    assert read_limits("Consultant (Top Secret Clearance)", "") == {"clearance"}
    assert read_limits("Engineer (TS/SCI)", "") == {"clearance"}


def test_limits_of_a_long_text_are_read_quickly():
    started = time.perf_counter()
    read_limits("A", "US citizen clearance security must " * 4000)
    read_limits("A", "Must be a US citizen\n" * 3000)
    assert time.perf_counter() - started < 5
