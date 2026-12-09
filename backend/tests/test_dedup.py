import sqlite3

import pytest
from pydantic import ValidationError

from arpdex.db import insert_paper
from arpdex.dedup import IdentityConflictError, find_duplicate, normalize_arxiv_id
from arpdex.models import Paper


@pytest.mark.parametrize(("raw", "canonical"), [
    ("arXiv: 2401.01234v2", "2401.01234"),
    ("https://arxiv.org/pdf/2401.01234v12.pdf?download=1", "2401.01234"),
    ("https://export.arxiv.org/abs/hep-th/9901001v3", "hep-th/9901001"),
    ("https://arxiv.org/html/math.GT/0309136v1", "math.gt/0309136"),
    (" ", None),
])
def test_normalizes_arxiv_ids(raw, canonical):
    assert normalize_arxiv_id(raw) == canonical


def test_invalid_identifier_rejected():
    with pytest.raises(ValidationError):
        Paper(title="A paper", source="arxiv", arxiv_id="https://elsewhere.example/abs/2401.01234")


def test_arxiv_version_match_beats_other_evidence(db, settings):
    paper_id = insert_paper(db, Paper(title="Old title", source="arxiv", arxiv_id="2401.01234v1", doi="10.1234/a"))
    incoming = Paper(title="Renamed paper", source="arxiv", arxiv_id="2401.01234v2", doi="https://doi.org/10.1234/A")
    match = find_duplicate(db, incoming, settings.dedup)
    assert (match.paper_id, match.method) == (paper_id, "arxiv_id")
    with pytest.raises(sqlite3.IntegrityError):
        insert_paper(db, incoming)


@pytest.mark.parametrize(("key", "stored", "incoming"), [
    ("doi", "DOI:10.1000/ABC", "https://doi.org/10.1000/abc"),
    ("semantic_scholar_id", "abc123", "https://www.semanticscholar.org/paper/a-title/ABC123"),
    ("openalex_id", "W123456789", "https://openalex.org/W123456789"),
])
def test_external_ids_deduplicate_across_sources(db, settings, key, stored, incoming):
    paper_id = insert_paper(db, Paper(title="Published title", source="journal", **{key: stored}))
    match = find_duplicate(db, Paper(title="Preprint title", source="arxiv", **{key: incoming}), settings.dedup)
    assert (match.paper_id, match.method) == (paper_id, key)


def test_inconsistent_strong_ids_report_conflict(db, settings):
    insert_paper(db, Paper(title="First paper", source="arxiv", arxiv_id="2401.01234"))
    insert_paper(db, Paper(title="Second paper", source="journal", doi="10.1234/two"))
    with pytest.raises(IdentityConflictError):
        find_duplicate(db, Paper(
            title="Mixed record", source="crossref", arxiv_id="2401.01234", doi="10.1234/two",
        ), settings.dedup)


def test_normalized_title_exact_and_fuzzy_match(db, settings):
    paper = Paper(title="Ｆast Memory-Augmented Agents: A Longitudinal Study!", source="arxiv")
    paper_id = insert_paper(db, paper)
    exact = Paper(title="fast  memory augmented agents — a longitudinal study", source="journal")
    assert exact.dedup_fingerprint == paper.dedup_fingerprint
    match = find_duplicate(db, exact, settings.dedup)
    assert (match.paper_id, match.method) == (paper_id, "title_exact")

    typo = Paper(title="Fast Memory Augmented Agents A Longitudinal Studyy", source="arxiv")
    fuzzy = find_duplicate(db, typo, settings.dedup)
    assert (fuzzy.paper_id, fuzzy.method) == (paper_id, "title_similar")
    assert settings.dedup.title_similarity_threshold <= fuzzy.similarity < 1


def test_title_matching_avoids_short_fuzzy_and_conflicting_ids(db, settings):
    insert_paper(db, Paper(title="AI Agents", source="arxiv"))
    insert_paper(db, Paper(title="Long title for the same task in AI systems", source="arxiv", arxiv_id="2401.01234"))
    for paper in (
        Paper(title="AI Agent", source="journal"),
        Paper(title="Long title for the same task in AI systems", source="arxiv", arxiv_id="2401.01235"),
        Paper(title="Protein Folding for Articulated Robots", source="journal"),
    ):
        assert find_duplicate(db, paper, settings.dedup) is None
