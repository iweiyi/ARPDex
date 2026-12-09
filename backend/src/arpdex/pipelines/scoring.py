from __future__ import annotations

import math
import re
from collections.abc import Mapping
from datetime import date

from ..config import Topic
from ..dedup import normalize_title
from ..models import Paper

VENUE_ALIASES = {
    "NeurIPS": ("NIPS", "Neural Information Processing Systems", "Advances in Neural Information Processing Systems"),
    "ICML": ("International Conference on Machine Learning",),
    "ICLR": ("International Conference on Learning Representations",),
    "ACL": ("Annual Meeting of the Association for Computational Linguistics", "Association for Computational Linguistics"),
    "EMNLP": ("Empirical Methods in Natural Language Processing",),
    "CVPR": ("Conference on Computer Vision and Pattern Recognition", "Computer Vision and Pattern Recognition"),
}


def top_venue(value: str | None, configured: set[str]) -> bool:
    name = normalize_title(value or "")
    if name in {"acl anthology", "association for computational linguistics (acl)"}:
        return False
    return any(
        _contains(name, normalize_title(alias))
        for venue in configured for alias in (venue, *VENUE_ALIASES.get(venue, ()))
    )


def score_paper(paper: Paper, topics: Mapping[str, Topic], *, today: date, venues: set[str]) -> Paper:
    title = normalize_title(paper.title)
    abstract = normalize_title(paper.abstract)
    strength = -1
    category = None
    tags = []
    for key, topic in topics.items():
        curated = {normalize_title(term) for term in topic.search_terms}
        terms = {normalize_title(term): term for term in [*topic.keywords, *topic.search_terms]}
        matches = []
        relevance = 0
        for normalized, term in terms.items():
            title_hit = _contains(title, normalized)
            if title_hit or _contains(abstract, normalized):
                relevance += (2 if title_hit else 1) * (2 if normalized in curated else 1)
                matches.append(term)
        if relevance > strength:
            strength, category, tags = relevance, key, matches

    age = max(0.5, (today - paper.published_date).days / 365.25) if paper.published_date else 3.0
    citations = 40 * min(1.0, math.log1p(paper.citation_count / age) / math.log1p(100))
    influential = 15 * min(1.0, math.log1p(paper.influential_citation_count / age) / math.log1p(20))
    score = citations + influential + min(25, max(0, strength) * 4)
    score += 15 if top_venue(paper.venue, venues) else 0
    score += 5 if paper.code_url else 0
    return paper.model_copy(update={"score": round(score, 2), "category": category, "tags": tags[:8]})


def _contains(text: str, term: str) -> bool:
    if not term:
        return False
    if re.search(r"[\u3400-\u9fff]", term):
        return term in text
    return re.search(rf"(?<!\w){re.escape(term)}(?!\w)", text) is not None
