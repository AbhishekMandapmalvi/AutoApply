"""Place, level and sponsorship read from a posting (#210). Locations and sentences are
spelled as real job boards publish them."""

from __future__ import annotations

import time

import pytest

from core.job_facets import Place, read_facets, read_level, read_places, read_sponsorship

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
