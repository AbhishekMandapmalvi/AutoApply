"""Vacancy analysis and local text similarity tests."""

import pytest

from core.jd_analyzer import analyze_jd, normalize_term
from core.resume_scorer import (
    _cosine_similarity,
    _inverse_document_frequency,
    _term_frequency,
    _tokenize,
    compute_tfidf_score,
)

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def sample_jd():
    """A realistic backend engineer job description."""
    return """
    Senior Backend Engineer

    About the Role:
    We are looking for a Senior Backend Engineer to design and build scalable
    microservices using Python, Flask, and PostgreSQL.

    Requirements:
    - 5+ years experience with Python
    - Strong experience with Flask or Django
    - PostgreSQL and Redis
    - Docker and Kubernetes
    - CI/CD pipelines (GitHub Actions preferred)
    - RESTful API design
    - Experience with AWS (EC2, S3, Lambda)

    Nice to Have:
    - Experience with Kafka or RabbitMQ
    - Knowledge of Terraform
    - GraphQL experience
    - Machine Learning exposure

    Responsibilities:
    - Design and implement RESTful APIs
    - Optimize database queries for performance
    - Write comprehensive unit and integration tests
    - Mentor junior developers
    """


class TestJDAnalyzer:
    """Tests for job description analysis."""

    def test_analyze_empty_text(self):
        """Empty text returns empty analysis."""
        result = analyze_jd("")
        assert result["keywords"] == []
        assert result["tech_terms"] == []
        assert result["sections"] == {}

    def test_analyze_none_text(self):
        """None text returns empty analysis."""
        result = analyze_jd(None)
        assert result["keywords"] == []

    def test_analyze_extracts_tech_terms(self, sample_jd):
        """Should find known tech terms in JD."""
        result = analyze_jd(sample_jd)
        tech = result["tech_terms"]
        assert "python" in tech
        assert "flask" in tech
        assert "postgresql" in tech
        assert "docker" in tech
        assert "kubernetes" in tech

    def test_analyze_detects_sections(self, sample_jd):
        """Should detect requirements, preferred, and responsibilities sections."""
        result = analyze_jd(sample_jd)
        assert "requirements" in result["sections"]
        assert "preferred" in result["sections"]
        assert "responsibilities" in result["sections"]

    def test_analyze_required_keywords(self, sample_jd):
        """Required keywords should come from requirements section."""
        result = analyze_jd(sample_jd)
        req = result["required_keywords"]
        # Python should be in requirements
        assert "python" in req

    def test_analyze_preferred_keywords(self, sample_jd):
        """Preferred keywords should come from nice-to-have section."""
        result = analyze_jd(sample_jd)
        pref = result["preferred_keywords"]
        assert "terraform" in pref

    def test_analyze_ngrams(self, sample_jd):
        """Should extract 2-3 word n-grams."""
        result = analyze_jd(sample_jd)
        assert len(result["ngrams"]) > 0
        # All n-grams should be multi-word
        for gram in result["ngrams"]:
            assert " " in gram

    def test_normalize_synonym(self):
        """Synonym normalization should map aliases."""
        assert normalize_term("JS") == "javascript"
        assert normalize_term("ts") == "typescript"
        assert normalize_term("k8s") == "kubernetes"
        assert normalize_term("postgres") == "postgresql"
        assert normalize_term("ci/cd") == "cicd"

    def test_normalize_unknown_passes_through(self):
        """Unknown terms pass through unchanged (lowered)."""
        assert normalize_term("UnknownTerm") == "unknownterm"
        assert normalize_term("Python") == "python"

    def test_keyword_counts(self, sample_jd):
        """Should count keyword frequencies."""
        result = analyze_jd(sample_jd)
        counts = result["keyword_counts"]
        assert isinstance(counts, dict)
        # Python appears multiple times in the JD
        assert "python" in counts


# ---------------------------------------------------------------------------
# TF-IDF Engine Tests
# ---------------------------------------------------------------------------


class TestTFIDF:
    """Tests for TF-IDF scoring internals."""

    def test_tokenize_basic(self):
        """Tokenize should lowercase and filter stopwords."""
        tokens = _tokenize("The quick Python developer builds APIs with Flask")
        assert "python" in tokens
        assert "flask" in tokens
        assert "the" not in tokens
        assert "with" not in tokens

    def test_tokenize_empty(self):
        """Tokenize handles empty/whitespace input."""
        assert _tokenize("") == []
        assert _tokenize("   ") == []

    def test_tokenize_normalizes_synonyms(self):
        """Tokenize should normalize known synonyms."""
        tokens = _tokenize("Experience with JS and k8s")
        assert "javascript" in tokens
        assert "kubernetes" in tokens

    def test_term_frequency(self):
        """TF should produce normalized counts."""
        tf = _term_frequency(["python", "flask", "python", "api"])
        assert tf["python"] == pytest.approx(2 / 4)
        assert tf["flask"] == pytest.approx(1 / 4)
        assert tf["api"] == pytest.approx(1 / 4)

    def test_term_frequency_empty(self):
        """TF of empty list returns empty dict."""
        assert _term_frequency([]) == {}

    def test_idf_basic(self):
        """IDF should be higher for rare terms."""
        docs = [
            ["python", "flask"],
            ["python", "django"],
            ["python", "react"],
        ]
        idf = _inverse_document_frequency(docs)
        # "python" appears in all 3 docs → lower IDF
        # "flask" appears in 1 doc → higher IDF
        assert idf["flask"] > idf["python"]

    def test_idf_empty_corpus(self):
        """IDF of empty corpus returns empty dict."""
        assert _inverse_document_frequency([]) == {}

    def test_cosine_similarity_identical(self):
        """Identical vectors should have similarity ~1.0."""
        vec = {"python": 1.0, "flask": 0.5}
        assert _cosine_similarity(vec, vec) == pytest.approx(1.0)

    def test_cosine_similarity_orthogonal(self):
        """Non-overlapping vectors should have similarity 0.0."""
        vec_a = {"python": 1.0}
        vec_b = {"java": 1.0}
        assert _cosine_similarity(vec_a, vec_b) == 0.0

    def test_cosine_similarity_partial(self):
        """Partial overlap should give 0 < sim < 1."""
        vec_a = {"python": 1.0, "flask": 0.5, "aws": 0.3}
        vec_b = {"python": 0.8, "java": 0.5, "aws": 0.6}
        sim = _cosine_similarity(vec_a, vec_b)
        assert 0.0 < sim < 1.0

    def test_compute_tfidf_score_similar(self):
        """Similar texts should have a positive score."""
        jd = "Python backend engineer with Flask and PostgreSQL experience"
        entry = "Built backend APIs using Python and Flask with PostgreSQL database"
        score = compute_tfidf_score(jd, entry)
        assert score > 0.3

    def test_compute_tfidf_score_dissimilar(self):
        """Dissimilar texts should have a low score."""
        jd = "Python backend engineer with Flask and PostgreSQL"
        entry = "Designed logos and branding for retail marketing campaigns"
        score = compute_tfidf_score(jd, entry)
        assert score < 0.2

    def test_compute_tfidf_score_empty(self):
        """Empty inputs return 0."""
        assert compute_tfidf_score("", "some text") == 0.0
        assert compute_tfidf_score("some text", "") == 0.0


# ---------------------------------------------------------------------------
# Section Detection Tests
# ---------------------------------------------------------------------------


class TestSectionDetection:
    """Tests for JD section detection."""

    def test_detect_requirements_section(self):
        """Should detect 'Requirements' header."""
        text = "About Us\nWe are great.\n\nRequirements:\n- Python\n- Flask"
        result = analyze_jd(text)
        assert "requirements" in result["sections"]
        assert "Python" in result["sections"]["requirements"]

    def test_detect_nice_to_have(self):
        """Should detect 'Nice to Have' as preferred section."""
        text = "Requirements:\n- Python\n\nNice to Have:\n- Terraform\n- GraphQL"
        result = analyze_jd(text)
        assert "preferred" in result["sections"]
        assert "Terraform" in result["sections"]["preferred"]

    def test_detect_responsibilities(self):
        """Should detect 'Responsibilities' header."""
        text = "Responsibilities:\n- Design APIs\n- Write tests"
        result = analyze_jd(text)
        assert "responsibilities" in result["sections"]

    def test_no_sections_in_flat_text(self):
        """Plain text without headers should have no sections."""
        text = "We need a Python developer who knows Flask and PostgreSQL."
        result = analyze_jd(text)
        assert result["sections"] == {}
