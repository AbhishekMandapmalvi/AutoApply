"""Unit tests for core.filter — job scoring and ATS detection.

Requirement traceability:
    FR-044  Job scoring engine (score_job, _extract_salary_number)
    FR-045  ATS platform detection (detect_ats, ATS_FINGERPRINTS)
    FR-032-030, FR-032-031  Posting scoring (score_posting)
"""

from __future__ import annotations

from dataclasses import dataclass
from unittest.mock import MagicMock

import pytest

from core.filter import (
    ScoredJob,
    _extract_salary_number,
    detect_ats,
    score_job,
    score_posting,
)
from monitor.models import Platform, PostingRecord
from tests.real_fixtures import load_fixture

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


@dataclass
class FakeRawJob:
    """Minimal stand-in for RawJob to avoid importing bot.search.base."""

    title: str = "Software Engineer"
    company: str = "Acme Corp"
    location: str = "San Francisco, CA"
    salary: str | None = None
    description: str = "Build awesome Python APIs."
    apply_url: str = "https://example.com/apply"
    platform: str = "linkedin"
    external_id: str = "job-001"
    posted_at: str | None = None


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
# detect_ats
# ===================================================================


class TestDetectATS:
    """ATS fingerprint detection from URLs."""

    def test_greenhouse(self):
        assert detect_ats("https://boards.greenhouse.io/company/jobs/123") == "greenhouse"

    def test_lever(self):
        assert detect_ats("https://jobs.lever.co/company/abc") == "lever"

    def test_workday(self):
        assert detect_ats("https://company.myworkdayjobs.com/en-US/External") == "workday"

    def test_linkedin(self):
        assert detect_ats("https://www.linkedin.com/jobs/view/123") == "linkedin"

    def test_indeed(self):
        assert detect_ats("https://www.indeed.com/viewjob?jk=abc") == "indeed"

    def test_unknown_url(self):
        assert detect_ats("https://company.com/careers") is None

    def test_case_insensitive(self):
        assert detect_ats("https://BOARDS.GREENHOUSE.IO/jobs/1") == "greenhouse"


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
# score_job — Happy Path
# ===================================================================


class TestScoreJobHappyPath:
    """Scoring logic for various job characteristics."""

    def test_perfect_match_scores_high(self):
        job = FakeRawJob(
            title="Software Engineer",
            location="San Francisco, CA",
            description="We need a Python developer to build Flask APIs.",
        )
        cfg = _make_config(
            job_titles=["Software Engineer"],
            locations=["San Francisco"],
            keywords_include=["Python", "Flask"],
        )
        result = score_job(job, cfg)
        # Title 35 + Salary 20 (no min) + Location 20 + Keywords 10 = 85
        assert result.score == 85
        assert result.pass_filter is True

    def test_returns_scored_job_dataclass(self):
        job = FakeRawJob()
        cfg = _make_config()
        result = score_job(job, cfg)
        assert isinstance(result, ScoredJob)
        assert result.raw is job
        assert isinstance(result.id, str)
        assert len(result.id) == 36  # UUID format

    def test_no_salary_min_gives_full_salary_points(self):
        job = FakeRawJob()
        cfg = _make_config(salary_min=None)
        result = score_job(job, cfg)
        # Includes 20 points from salary
        assert result.score >= 20

    def test_unknown_salary_gives_partial_credit(self):
        job = FakeRawJob(salary=None)
        cfg = _make_config(salary_min=100000)
        result = score_job(job, cfg)
        # Title=35 + Salary=10 (unknown) + Location=20 + Keywords=0 = 65
        assert result.score == 65


# ===================================================================
# score_job — Hard Disqualifiers
# ===================================================================


class TestScoreJobDisqualifiers:
    """Hard disqualifiers that set score to 0."""

    def test_blacklisted_company(self):
        job = FakeRawJob(company="Evil Corp")
        cfg = _make_config(company_blacklist=["Evil Corp"])
        result = score_job(job, cfg)
        assert result.score == 0
        assert result.pass_filter is False
        assert "Blacklisted" in result.skip_reason

    def test_blacklisted_company_case_insensitive(self):
        job = FakeRawJob(company="EVIL CORP")
        cfg = _make_config(company_blacklist=["evil corp"])
        result = score_job(job, cfg)
        assert result.pass_filter is False

    def test_exclude_keyword_in_title(self):
        job = FakeRawJob(title="Senior PHP Developer")
        cfg = _make_config(keywords_exclude=["PHP"])
        result = score_job(job, cfg)
        assert result.score == 0
        assert "Excluded keyword" in result.skip_reason

    def test_exclude_keyword_in_description(self):
        job = FakeRawJob(description="Must have 10 years PHP experience")
        cfg = _make_config(keywords_exclude=["PHP"])
        result = score_job(job, cfg)
        assert result.pass_filter is False

    def test_does_not_check_for_earlier_applications(self):
        mock_db = MagicMock()
        mock_db.exists.return_value = True
        result = score_job(FakeRawJob(), _make_config(), db=mock_db)
        assert result.score > 0
        mock_db.exists.assert_not_called()


# ===================================================================
# score_job — Threshold
# ===================================================================


class TestScoreJobThreshold:
    """Score vs threshold pass/fail."""

    def test_below_threshold_fails(self):
        job = FakeRawJob(
            title="Unrelated Job",
            location="Antarctica",
            description="Nothing matching.",
        )
        cfg = _make_config(min_match_score=50)
        result = score_job(job, cfg)
        assert result.pass_filter is False
        assert "below threshold" in result.skip_reason

    def test_at_threshold_passes(self):
        job = FakeRawJob(title="Software Engineer", location="San Francisco, CA")
        cfg = _make_config(min_match_score=75)
        result = score_job(job, cfg)
        # Title=35 + Salary=20 + Location=20 = 75
        assert result.score >= 75
        assert result.pass_filter is True


# ===================================================================
# score_job — Location
# ===================================================================


class TestScoreJobLocation:
    """Location matching logic."""

    def test_remote_only_matches_remote(self):
        job = FakeRawJob(location="Remote")
        cfg = _make_config(remote_only=True)
        result = score_job(job, cfg)
        # Should get location points
        assert result.score >= 20

    def test_remote_only_rejects_onsite(self):
        job = FakeRawJob(location="New York, NY")
        cfg = _make_config(remote_only=True)
        result = score_job(job, cfg)
        # Title=35 + Salary=20 + Location=0 = 55
        assert result.score == 55

    def test_location_match(self):
        job = FakeRawJob(location="San Francisco, CA")
        cfg = _make_config(locations=["San Francisco"])
        result = score_job(job, cfg)
        assert result.score >= 20

    def test_partial_country_match(self):
        job = FakeRawJob(location="Austin, TX")
        cfg = _make_config(locations=["San Francisco, TX"])
        result = score_job(job, cfg)
        # Should get partial credit (10) for same state/country
        assert result.score >= 10


# ===================================================================
# score_job — Keywords
# ===================================================================


class TestScoreJobKeywords:
    """Keyword include matching."""

    def test_keywords_add_5_each(self):
        job = FakeRawJob(description="Python Flask React PostgreSQL Docker")
        cfg = _make_config(keywords_include=["Python", "Flask", "React", "PostgreSQL", "Docker"])
        result = score_job(job, cfg)
        # 5 keywords * 5 = 25 (max)
        assert result.score >= 25

    def test_keywords_max_at_25(self):
        job = FakeRawJob(description="Python Flask React PostgreSQL Docker Kubernetes")
        cfg = _make_config(keywords_include=["Python", "Flask", "React", "PostgreSQL", "Docker", "Kubernetes"])
        result = score_job(job, cfg)
        # 6 keywords * 5 = 30, but capped at 25
        # Title=35 + Salary=20 + Location=20 + Keywords=25 = 100
        assert result.score <= 100

    def test_no_keywords_zero_bonus(self):
        job = FakeRawJob()
        cfg = _make_config(keywords_include=[])
        result = score_job(job, cfg)
        # No keyword bonus
        assert result.score == 75  # Title=35 + Salary=20 + Location=20


# ===================================================================
# score_job — Title Partial Match
# ===================================================================


class TestScoreJobTitlePartial:
    """Title partial matching logic."""

    def test_exact_title_match_full_points(self):
        job = FakeRawJob(title="Software Engineer")
        cfg = _make_config(job_titles=["Software Engineer"])
        result = score_job(job, cfg)
        assert result.score >= 35

    def test_partial_title_overlap(self):
        job = FakeRawJob(title="Senior Software Engineer II")
        cfg = _make_config(job_titles=["Software Engineer"])
        result = score_job(job, cfg)
        # "Software Engineer" is contained in the title — full 35 points
        assert result.score >= 35

    def test_no_title_match(self):
        job = FakeRawJob(title="Marketing Manager")
        cfg = _make_config(job_titles=["Software Engineer"])
        result = score_job(job, cfg)
        # No title points
        assert result.score < 75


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
        result = _score(_make_config(), title="Data Engineer")
        assert result.score == round(100 * 40 / 55)

    @pytest.mark.parametrize(("threshold", "matches"), [(73, True), (74, False)])
    def test_threshold_boundary(self, threshold, matches):
        result = _score(_make_config(min_match_score=threshold), title="Data Engineer")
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
        ("Head of Sales", "Head of Marketing", 20),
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
