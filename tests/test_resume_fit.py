"""How well a job fits the resume (#256). Made-up resume and postings."""

from __future__ import annotations

import pytest

from core.resume_fit import Owner, fit, read_skills, read_wanted

RESUME = """Jane Doe. Backend engineer.
Skills: Python, Go, PostgreSQL, Kafka, Docker, AWS (Lambda), CI/CD
Built REST APIs in FastAPI and led code reviews."""


def _owner(**change):
    values = {"skills": read_skills(RESUME), "years": {"software": 5, "total": 6, "leading": 0},
              "needs_sponsorship": True}
    return Owner(**{**values, **change})


def _fit(description, title="Engineer", age=3, **owner):
    return fit(read_wanted(title, description), _owner(**owner), age)


def _wanted(line, title="Engineer"):
    return {frozenset(group) for group, _ in read_wanted(title, line).skills}


def test_skills_of_a_resume_and_what_follows_from_them():
    assert {"Python", "Go", "PostgreSQL", "SQL", "Kafka", "Docker", "AWS", "CI/CD", "REST APIs",
            "FastAPI", "Code review"} <= read_skills(RESUME)
    assert "Java" not in read_skills("JavaScript")
    assert read_skills("") == frozenset()


@pytest.mark.parametrize(("text", "skill"), [
    ("You go to market with us and go live", "Go"),
    ("We react quickly to a spark of interest", "React"),
    ("We react quickly to a spark of interest", "Spark"),
    ("You excel in fast teams. Excel at your work", "Microsoft Excel"),
    ("Our R&D group", "R"), ("Salary: CAD 120,000", "CAD"), ("You trust and rust", "Rust"),
])
def test_ordinary_words_are_no_skills(text, skill):
    assert skill not in read_skills(text)


def test_several_choices_in_one_line_count_as_one_wish():
    assert _wanted("Experience with Java, Kotlin or Scala") == {
        frozenset({"Java", "Kotlin", "Scala"})}
    assert _wanted("Python and Kafka") == {frozenset({"Python"}), frozenset({"Kafka"})}
    result = _fit("Experience with Java, Python or Scala\nKubernetes")
    assert result.have == ("Python",) and result.missing == ("Kubernetes",)


def test_words_about_the_employer_are_not_wanted_skills():
    assert _wanted("Our recruiting team will contact you") == set()
    assert _wanted("Recruiting", title="Recruiting lead") == {frozenset({"Recruiting"})}


@pytest.mark.parametrize(("line", "years"), [
    ("5+ years of software engineering experience", {"software": 5}),
    ("3-5 years of professional software development experience", {"software": 3}),
    ("3 + years (Intermediate) | 6+ years (Senior) building production systems", {"software": 3}),
    ("8+ years of experience in supply chain", {"total": 8}),
    ("5+ years of direct people management experience leading teams", {"leading": 5}),
    ("1+ years of experience as a mentor, tech lead or leading an engineering team", {"software": 1}),
    ("We have been automating processes for more than 25 years", {}),
    ("Our company has 12 years of experience", {}),
    ("Preferred: 10 years of software experience", {}),
    ("You must be 18 years old with experience", {}),
])
def test_years_asked(line, years):
    assert dict(read_wanted("Engineer", line).years) == years


def test_wishes_under_a_preferred_heading_do_not_ask_for_years():
    text = "Requirements:\n3 years of software experience\nPreferred qualifications:\n9 years of software experience"
    assert dict(read_wanted("Engineer", text).years) == {"software": 3}


def test_a_better_fit_scores_higher_and_says_why():
    good = _fit("Python, Kafka and PostgreSQL\n4+ years of software engineering experience")
    poor = _fit("Kotlin, Android and Swift\n12+ years of software engineering experience", age=90)
    assert good.level == "strong" and poor.level == "weak" and good.score > poor.score
    assert good.years_asked is None
    assert (poor.years_asked, poor.years_have, poor.years_of) == (12, 5, "software")


def test_too_few_years_is_never_a_strong_fit():
    text = "\n".join(["Python", "Kafka", "Docker", "AWS", "PostgreSQL"])
    assert _fit(text).level == "strong"
    assert _fit(f"{text}\n9+ years of software experience").level != "strong"


def test_what_is_not_said_is_not_held_against_a_job():
    silent = _fit("We are a nice team.")
    assert silent.level == "fair" and not silent.missing and silent.years_asked is None
    unknown = _fit("9+ years of software experience", years={})
    assert unknown.years_asked is None


def test_sponsorship_counts_only_for_someone_who_needs_it():
    text = "Python, Kafka, Docker\nWe are unable to sponsor visas for this role."
    refused = _fit(text)
    assert (refused.level, refused.sponsorship) == ("weak", "refused") and refused.score <= 10
    for needs in (False, None):
        other = _fit(text, needs_sponsorship=needs)
        assert other.sponsorship == "unstated" and other.score > 10


def test_newer_jobs_come_first_among_equals():
    scores = [_fit("Python", age=days).score for days in (1, 20, 50, 200)]
    assert scores == sorted(scores, reverse=True) and len(set(scores)) == 4
    assert scores[0] > _fit("Python", age=None).score > scores[-1]
