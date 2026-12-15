"""Local text similarity for ranking facts against a vacancy."""

from __future__ import annotations

import math
import re
from collections import Counter

from core.jd_analyzer import normalize_term

# ---------------------------------------------------------------------------
# Stopwords (shared with jd_analyzer but duplicated to keep scorer self-contained)
# ---------------------------------------------------------------------------

_STOPWORDS: frozenset[str] = frozenset({
    "a", "an", "the", "and", "or", "but", "in", "on", "at", "to", "for",
    "of", "with", "by", "from", "is", "are", "was", "were", "be", "been",
    "being", "have", "has", "had", "do", "does", "did", "will", "would",
    "shall", "should", "may", "might", "can", "could", "not", "no", "nor",
    "so", "if", "then", "than", "that", "this", "these", "those", "it",
    "its", "we", "our", "you", "your", "they", "their", "he", "she",
    "him", "her", "who", "whom", "which", "what", "when", "where", "how",
    "all", "each", "every", "both", "few", "more", "most", "other", "some",
    "such", "only", "own", "same", "also", "as", "about", "up", "out",
    "into", "over", "after", "before", "between", "through", "during",
    "above", "below", "very", "just", "because", "while", "until",
    "able", "across", "along", "already", "among", "any", "around",
    "etc", "via", "per", "including", "within", "without",
})

_TOKEN_RE = re.compile(r"[a-z][a-z0-9+#./-]*", re.IGNORECASE)


# ---------------------------------------------------------------------------
# TF-IDF Engine (stdlib only)
# ---------------------------------------------------------------------------


def _tokenize(text: str) -> list[str]:
    """Tokenize and normalize text into terms."""
    tokens = _TOKEN_RE.findall(text.lower())
    return [normalize_term(t) for t in tokens if normalize_term(t) not in _STOPWORDS and len(t) > 1]


def _term_frequency(tokens: list[str]) -> dict[str, float]:
    """Compute normalized term frequency: count / total_tokens."""
    counts = Counter(tokens)
    total = len(tokens) if tokens else 1
    return {term: count / total for term, count in counts.items()}


def _inverse_document_frequency(
    documents: list[list[str]],
) -> dict[str, float]:
    """Compute IDF: log(N / df) for each term across the corpus."""
    n = len(documents)
    if n == 0:
        return {}

    # Document frequency: how many docs contain each term
    df: Counter[str] = Counter()
    for doc_tokens in documents:
        unique_terms = set(doc_tokens)
        for term in unique_terms:
            df[term] += 1

    # IDF with smoothing: log((N + 1) / (df + 1)) + 1
    return {term: math.log((n + 1) / (freq + 1)) + 1 for term, freq in df.items()}


def _tfidf_vector(
    tf: dict[str, float],
    idf: dict[str, float],
) -> dict[str, float]:
    """Compute TF-IDF vector for a single document."""
    return {term: tf_val * idf.get(term, 0.0) for term, tf_val in tf.items()}


def _cosine_similarity(vec_a: dict[str, float], vec_b: dict[str, float]) -> float:
    """Compute cosine similarity between two sparse vectors."""
    # Only iterate over shared terms (dot product)
    common_terms = set(vec_a) & set(vec_b)
    if not common_terms:
        return 0.0

    dot = sum(vec_a[t] * vec_b[t] for t in common_terms)
    norm_a = math.sqrt(sum(v * v for v in vec_a.values()))
    norm_b = math.sqrt(sum(v * v for v in vec_b.values()))

    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0

    return dot / (norm_a * norm_b)


def compute_tfidf_score(jd_text: str, entry_text: str) -> float:
    """Compute TF-IDF cosine similarity between a JD and a single entry.

    Useful for testing and one-off scoring.
    """
    jd_tokens = _tokenize(jd_text)
    entry_tokens = _tokenize(entry_text)

    if not jd_tokens or not entry_tokens:
        return 0.0

    corpus = [jd_tokens, entry_tokens]
    idf = _inverse_document_frequency(corpus)
    jd_vec = _tfidf_vector(_term_frequency(jd_tokens), idf)
    entry_vec = _tfidf_vector(_term_frequency(entry_tokens), idf)

    return _cosine_similarity(jd_vec, entry_vec)
