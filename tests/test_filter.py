"""Unit tests for core.filter — posting scoring.

Requirement traceability:
    FR-044  Salary parsing (_extract_salary_number)
    FR-032-030, FR-032-031  Posting scoring (score_posting)
"""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from core.filter import (
    _extract_salary_number,
    _title_points,
    same_place,
    score_posting,
)
from monitor.models import Platform, PostingRecord
from tests.real_fixtures import load_fixture


def _make_config(
    job_titles=None,
    locations=None,
    remote_only=False,
    salary_min=None,
    keywords_include=None,
    keywords_exclude=None,
    min_match_score=50,
    company_blacklist=None,
):
    """Create a minimal mock AppConfig."""
    cfg = MagicMock()
    cfg.search_criteria.job_titles = job_titles or ["Software Engineer"]
    cfg.search_criteria.locations = locations or ["San Francisco"]
    cfg.search_criteria.remote_only = remote_only
    cfg.search_criteria.salary_min = salary_min
    cfg.search_criteria.keywords_include = keywords_include or []
    cfg.search_criteria.keywords_exclude = keywords_exclude or []
    cfg.bot.min_match_score = min_match_score
    cfg.company_blacklist = company_blacklist or []
    return cfg


# ===================================================================
# _extract_salary_number
# ===================================================================


class TestExtractSalaryNumber:
    """Salary string parsing."""

    def test_plain_number(self):
        assert _extract_salary_number("$120,000") == 120000

    def test_k_suffix(self):
        assert _extract_salary_number("$120K") == 120000

    def test_hourly_to_annual(self):
        result = _extract_salary_number("$60/hr")
        assert result == 60 * 2080

    def test_range_takes_lower(self):
        result = _extract_salary_number("$120,000 - $150,000")
        assert result == 120000

    def test_unparsable(self):
        assert _extract_salary_number("Competitive") is None

    def test_empty_string(self):
        assert _extract_salary_number("") is None

    def test_per_hour_text(self):
        result = _extract_salary_number("55 per hour")
        assert result == 55 * 2080

    @pytest.mark.parametrize(("text", "annual"), [
        ("$10,500/month", 126000),
        ("120-150k", 120000),
        ("$2,000 per week", 2000),
        ("Washington, D.C.", None),
    ])
    def test_other_formats(self, text, annual):
        assert _extract_salary_number(text) == annual


# ===================================================================
# score_posting
# ===================================================================


def _posting(**kwargs):
    fields = {
        "platform": Platform.GREENHOUSE, "board_id": "acme", "posting_id": "1",
        "title": "Software Engineer", "url": "https://example.com/1",
        "apply_url": "https://example.com/1", "location": "San Francisco, CA",
    }
    fields.update(kwargs)
    return PostingRecord(**fields)


def _score(config, company="Acme Corp", **kwargs):
    return score_posting(_posting(**kwargs), company, config)


class TestScorePostingFormula:
    """Weights, renormalisation and the threshold."""

    def test_full_title_and_location_match_without_keywords_is_100(self):
        result = _score(_make_config(min_match_score=75))
        assert (result.score, result.matches, result.skip_reason) == (100, True, None)

    def test_not_configured(self):
        result = score_posting(_posting(), "Acme Corp", None)
        assert (result.score, result.matches, result.skip_reason) == (0, False, "not_configured")

    def test_nothing_to_score(self):
        cfg = _make_config()
        cfg.search_criteria.job_titles = []
        cfg.search_criteria.locations = [" "]
        result = _score(cfg)
        assert (result.score, result.skip_reason) == (0, "below_threshold")

    def test_partial_title_earns_20_of_35(self):
        result = _score(_make_config(), title="Software Developer")
        assert result.score == round(100 * 40 / 55)

    @pytest.mark.parametrize(("threshold", "matches"), [(73, True), (74, False)])
    def test_threshold_boundary(self, threshold, matches):
        result = _score(_make_config(min_match_score=threshold), title="Software Developer")
        assert result.matches is matches

    @pytest.mark.parametrize(("salary", "score"), [
        ("$100,000 - $130,000", 100),   # lower bound equal to the minimum
        ("$99,999", 73),
        ("Competitive", 100),           # unreadable: left out
        (None, 100),
    ])
    def test_salary(self, salary, score):
        assert _score(_make_config(salary_min=100000), salary_text=salary).score == score

    def test_unknown_location_is_left_out(self):
        assert _score(_make_config(), location="").score == 100

    def test_keywords_are_left_out_without_a_description(self):
        cfg = _make_config(keywords_include=["Python"])
        assert _score(cfg, description_text="").score == 100
        assert _score(cfg, description_text="Java services").score < 100
        cfg.search_criteria.job_titles = []
        cfg.search_criteria.locations = []
        assert _score(cfg, description_text="").score == 0

    @pytest.mark.parametrize(("keywords", "text", "score"), [
        (["Python"], "Python services", 100),
        (["Python", "Flask"], "Python services", round(100 * 67.5 / 80)),
        (["a1", "b1", "c1", "d1", "e1", "f1"], "a1 b1 c1 d1 e1", 100),
        (["a1", "b1", "c1", "d1", "e1", "f1"], "a1", round(100 * 60 / 80)),
        (["API"], "We build APIs.", 100),
    ])
    def test_keywords(self, keywords, text, score):
        cfg = _make_config(keywords_include=keywords)
        assert _score(cfg, description_text=text).score == score


class TestScorePostingWholeWords:
    """Titles, keywords and company names match whole words only."""

    @pytest.mark.parametrize(("wanted", "title", "points"), [
        ("Engineer", "Engineering Manager", 0),
        ("Intern", "Internal Auditor", 0),
        ("Software Engineer", "Senior Software Engineer - Developer Experience", 35),
        ("Software Engineer", "Software Engineering Manager", 20),
        ("Senior Engineer", "Sr. Engineer", 35),
        ("Head of Sales", "Head of Marketing", 0),
        ("Director of Sales", "Head of Marketing", 0),
        ("C++ Developer", "C++ Developer", 35),
    ])
    def test_title(self, wanted, title, points):
        cfg = _make_config(job_titles=[wanted])
        assert _score(cfg, title=title).score == round(100 * (points + 20) / 55)

    def test_excluded_keyword(self):
        cfg = _make_config(keywords_exclude=["Java"])
        assert _score(cfg, description_text="JavaScript only").score == 100
        result = _score(cfg, description_text="Java, mostly.")
        assert (result.score, result.skip_reason) == (0, "excluded_keyword")
        assert _score(cfg, title="Java Developer").skip_reason == "excluded_keyword"

    def test_blacklist(self):
        cfg = _make_config(company_blacklist=["meta"])
        assert _score(cfg, company="Metabase").score == 100
        result = _score(cfg, company="Meta Platforms")
        assert (result.score, result.skip_reason) == (0, "blacklisted")


class TestScorePostingLocation:
    """Location forms found in real feeds."""

    @pytest.mark.parametrize(("wanted", "location", "matches"), [
        ("New York, NY", "San Francisco, CA \u2022 New York, NY \u2022 United States", True),
        ("Seattle, WA", "San Francisco, CA | New York City, NY | Seattle, WA", True),
        ("New York", "New York City, NY; San Francisco, CA", True),
        ("NYC", "New York, NY", True),
        ("San Francisco, CA", "San Francisco, California", True),
        ("California", "Palo Alto, CA", True),
        ("CA", "Toronto, Canada", False),
        ("Austin, Texas", "Austin TX", True),
        ("San Francisco, CA", "San Francisco", True),
        ("San Francisco Bay Area", "San Francisco, CA", True),
        ("Portland, ME", "Portland, OR", False),
        ("Dublin, CA", "Dublin, Ireland", False),
        ("Washington, DC", "Washington, D.C.", True),
        ("United States", "Austin, TX", True),
        ("US", "Remote - US", True),
        ("Singapore", "Singapore, Singapore", True),
        ("Zurich", "Z\u00fcrich, Switzerland", True),
        ("London", "Greater London Area", True),
        ("York", "New York, NY", False),
        ("Remote", "Remote - US", True),
        ("Remote - US", "Remote (United States)", True),
        ("Remote - US", "US-Remote", True),
        ("Remote - US", "Remote in the US", True),
        ("Remote - US", "Remote", True),
        ("Remote - US", "Remote - Europe", False),
        ("Remote - US", "Austin, TX", False),
        ("San Francisco", "Remote - US", False),
    ])
    def test_location(self, wanted, location, matches):
        cfg = _make_config(locations=[wanted])
        assert _score(cfg, location=location).score == (100 if matches else round(100 * 35 / 55))

    @pytest.mark.parametrize(("location", "remote", "score"), [
        ("Europe", True, 100),
        ("Remote - US", None, 100),
        ("", True, 100),
        ("", False, 64),
        ("Austin, TX", None, 64),
        ("", None, 100),
    ])
    def test_remote_only(self, location, remote, score):
        cfg = _make_config(remote_only=True)
        assert _score(cfg, location=location, remote=remote).score == score


class TestScorePostingRealFixtures:
    """Titles and locations exactly as the feeds send them."""

    @pytest.mark.parametrize("name", ["jobs_figma", "jobs_anthropic"])
    def test_every_us_office_is_found(self, name):
        cfg = _make_config(locations=["San Francisco, CA", "New York, NY"])
        jobs = load_fixture("greenhouse", name)["jobs"]
        unmatched = set()
        for job in jobs:
            location = job["location"]["name"]
            record = _posting(title=job["title"], location=location)
            cfg.search_criteria.job_titles = [job["title"]]
            if score_posting(record, "Acme Corp", cfg).score != 100:
                unmatched.add(location)
        assert unmatched <= {"Paris, France", "Tokyo, Japan"}

    def test_secondary_location(self):
        cfg = _make_config(job_titles=["Solutions Engineer"], locations=["Australia"])
        job = next(
            j for j in load_fixture("ashby", "jobs_linear")["jobs"] if j["secondaryLocations"]
        )
        joined = "; ".join(
            [job["location"]] + [s["location"] for s in job["secondaryLocations"]]
        )
        assert _score(cfg, title=job["title"], location=joined).score == 100

    def test_lever_offices(self):
        cfg = _make_config(locations=["Washington, DC"])
        found = [
            job["categories"]["location"]
            for job in load_fixture("lever", "jobs_palantir")
            if _score(cfg, location=job["categories"]["location"]).score == 100
        ]
        assert found == ["Washington, D.C."]


@pytest.mark.parametrize(("stored", "offered", "same"), [
    ("Austin, TX", "Austin, Texas, United States", True),
    ("Austin, Texas, United States", "Austin, Texas, United States", True),
    ("New York, NY", "New York City, New York, United States", True),
    ("Austin, TX", "Austin, Minnesota, United States", False),
    ("Austin, TX", "Austintown, Ohio, United States", False),
    ("Atlanta, GA", "Atlanta, Georgia", False),
    ("London, United Kingdom", "London, Ontario, Canada", False),
    ("London, United Kingdom", "London, England, United Kingdom", True),
    ("", "Austin, Texas, United States", False),
])
def test_same_place(stored, offered, same):
    assert same_place(stored, offered) is same


@pytest.mark.parametrize(("title", "wanted", "points"), [
    ("Senior Technical Program Manager", "Program Manager", 35),
    ("Engineering Manager", "Program Manager", 0),
    ("Growth Marketing Manager", "Project Manager", 0),
    ("Program Coordinator", "Program Manager", 20),
    ("Software Developer", "Software Engineer", 20),
    ("Web Design Engineer", "Software Engineer", 0),
    ("Associate Director", "Director", 35),
    ("Lead, Staff Engineering", "Staff Lead", 20),
])
def test_a_shared_general_word_is_no_partial_match(title, wanted, points):
    assert _title_points(title, [wanted]) == points
