from contextlib import closing
from importlib.resources import files

import pytest

from arpdex.db import connect, get_paper, initialize_database, insert_paper, merge_paper, search_papers
from arpdex.models import Paper


def test_migrates_real_v1_schema_without_losing_rows_or_fts(tmp_path):
    path = tmp_path / "legacy.db"
    paper = Paper(title="Agent memory before upgrade", source="arxiv", score=71, read_status="read")
    with closing(connect(path)) as connection, connection:
        connection.executescript(files("arpdex").joinpath("schema_v1.sql").read_text(encoding="utf-8"))
        connection.execute("PRAGMA user_version = 1")
        connection.execute(
            """INSERT INTO papers (id, title, source, normalized_title, dedup_fingerprint, score, read_status)
               VALUES (42, ?, ?, ?, ?, 71, 'read')""",
            (paper.title, paper.source, paper.normalized_title, paper.dedup_fingerprint),
        )
        connection.execute(
            "INSERT INTO paper_notes (paper_id, source_version, one_sentence) VALUES (42, 'v1', ?)",
            ("保留中文总结",),
        )
        connection.execute("INSERT INTO ingestion_runs (id, task, source, status) VALUES (3, 'import', 'arxiv', 'completed')")
        connection.execute(
            "INSERT INTO llm_usage_logs (id, task, provider, model, status) VALUES (7, 'screen', 'deepseek', 'sample', 'ok')"
        )

    initialize_database(path)
    initialize_database(path)
    with closing(connect(path)) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 7
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        assert get_paper(connection, 42) == paper
        assert get_paper(connection, 42).summary_status == "pending"
        assert [row["id"] for row in search_papers(connection, "中文总结")] == [42]
        assert connection.execute("SELECT pdf_download_count FROM ingestion_runs WHERE id = 3").fetchone()[0] == 0
        assert connection.execute("SELECT model FROM llm_usage_logs WHERE id = 7").fetchone()[0] == "sample"


@pytest.mark.parametrize(("stored_ids", "incoming_ids", "title", "method"), [
    ({"arxiv_id": "2401.12345v1"}, {"arxiv_id": "2401.12345v2"}, "Paper renamed", "arxiv_id"),
    ({"openalex_id": "W1234"}, {"openalex_id": "https://openalex.org/W1234"}, "Paper renamed", "openalex_id"),
    ({}, {}, "Tool-using agents develop a robust memory", "title_exact"),
    ({}, {}, "Tool using agents develop a robust memoryy", "title_similar"),
])
def test_merges_enrichment_without_replacing_reader_state(db, settings, stored_ids, incoming_ids, title, method):
    original = Paper(
        title="Tool using agents develop a robust memory", source="arxiv", score=42,
        read_status="reading", pdf_path="retained.pdf", summary_status="summarized", tags=["old"], **stored_ids,
    )
    paper_id = insert_paper(db, original)
    incoming = Paper(
        title=title, source="openalex", pdf_url="https://example.org/paper.pdf", code_url="https://github.com/org/repo",
        doi="https://doi.org/10.1234/a", citation_count=25, influential_citation_count=4, venue="ACL", score=85,
        abstract="Retrieved memory summary", tags=["old", "new"], **incoming_ids,
    )
    result = merge_paper(db, incoming, settings.dedup)
    assert result.paper_id == paper_id
    assert result.match.method == method
    merged = get_paper(db, paper_id)
    assert (merged.citation_count, merged.influential_citation_count, merged.score) == (25, 4, 85)
    assert (merged.venue, merged.doi, merged.pdf_url, merged.code_url) == (
        "ACL", "10.1234/a", "https://example.org/paper.pdf", "https://github.com/org/repo",
    )
    assert (merged.read_status, merged.pdf_path, merged.summary_status, merged.tags) == (
        "reading", "retained.pdf", "summarized", ["old", "new"],
    )
    assert [row["id"] for row in search_papers(db, "Retrieved memory")] == [paper_id]
    merge_paper(db, incoming.model_copy(update={"citation_count": 2, "score": 5, "tags": []}), settings.dedup)
    assert get_paper(db, paper_id) == merged
