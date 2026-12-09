import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from importlib.resources import files
from threading import Barrier

import pytest

from arpdex.db import connect, initialize_database, insert_paper, query_api_logs, query_papers, save_paper_note, search_papers
from arpdex.models import Paper, PaperNote


def test_database_initialization_is_repeatable_and_preserves_data(settings):
    path = settings.paths.sqlite_path
    initialize_database(path)
    with closing(connect(path)) as connection, connection:
        paper_id = insert_paper(connection, Paper(title="Memory agents", source="arxiv"))
    initialize_database(path)

    with closing(connect(path)) as connection:
        assert connection.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert connection.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 7
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_schema WHERE type = 'table'")}
        assert {"papers", "paper_notes", "ingestion_runs", "llm_usage_logs", "papers_fts"} <= tables
        assert [row["id"] for row in search_papers(connection, "Memory")] == [paper_id]
        with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
            save_paper_note(connection, 500, PaperNote(source_version="v1"))


def test_v5_migration_keeps_v4_usage_and_import_history(tmp_path):
    path = tmp_path / "v4.db"
    with closing(connect(path)) as connection, connection:
        for version in (1, 2, 3, 4):
            connection.executescript(files("arpdex").joinpath(f"schema_v{version}.sql").read_text(encoding="utf-8"))
        connection.execute("PRAGMA user_version = 4")
        connection.execute("""
            INSERT INTO llm_usage_logs (id, task, provider, model, status, estimated_cost_usd, created_at)
            VALUES (17, 'screen', 'deepseek', 'deepseek-chat', 'ok', 0.125, '2026-12-07 01:00:00')
        """)
        connection.execute("INSERT INTO cloud_sync_manifests (filename) VALUES ('previous.json')")
    initialize_database(path)
    initialize_database(path)
    with closing(connect(path)) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 7
        assert tuple(connection.execute("""
            SELECT id, estimated_cost_usd, created_at, origin, run_uuid FROM llm_usage_logs
        """).fetchone()) == (17, 0.125, "2026-12-07 01:00:00", "local", None)
        assert connection.execute("SELECT filename FROM cloud_sync_manifests").fetchone()[0] == "previous.json"
        assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert [row["name"] for row in connection.execute("PRAGMA index_info(llm_usage_created_origin_idx)")] == [
            "created_at", "origin",
        ]
        assert [row["name"] for row in connection.execute("PRAGMA index_info(external_api_created_source_origin_idx)")] == [
            "created_at", "source", "origin",
        ]
        with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
            connection.execute("UPDATE llm_usage_logs SET origin = 'invalid'")


def test_v7_migration_keeps_v6_external_logs_and_enforces_categories(tmp_path):
    path = tmp_path / "v6.db"
    with closing(connect(path)) as connection, connection:
        for version in range(1, 7):
            connection.executescript(files("arpdex").joinpath(f"schema_v{version}.sql").read_text(encoding="utf-8"))
        connection.execute("PRAGMA user_version = 6")
        connection.execute("""
            INSERT INTO external_api_logs (id, source, operation, method, status, duration_ms, origin, run_uuid)
            VALUES (27, 'OpenAlex', 'works', 'GET', 'ok', 12, 'cloud', 'legacy-run')
        """)
    initialize_database(path)
    initialize_database(path)
    with closing(connect(path)) as connection, connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 7
        assert tuple(connection.execute("""
            SELECT id, category, source, origin, run_uuid FROM external_api_logs
        """).fetchone()) == (27, "academic", "OpenAlex", "cloud", "legacy-run")
        assert [row["name"] for row in connection.execute("PRAGMA index_info(external_api_run_category_idx)")] == [
            "run_uuid", "category",
        ]
        with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
            connection.execute("UPDATE external_api_logs SET category = 'unknown'")
        assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"


def test_concurrent_initialization(tmp_path):
    count = 4
    barrier = Barrier(count)
    path = tmp_path / "concurrent" / "papers.db"

    def start():
        barrier.wait(timeout=5)
        initialize_database(path)

    with ThreadPoolExecutor(max_workers=count) as pool:
        attempts = [pool.submit(start) for _ in range(count)]
        for attempt in attempts:
            attempt.result(timeout=10)
    with closing(connect(path)) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 7


def test_newer_schema_is_refused(settings):
    path = settings.paths.sqlite_path
    initialize_database(path)
    with closing(connect(path)) as connection:
        connection.execute("PRAGMA user_version = 99")
    with pytest.raises(RuntimeError, match="newer"):
        initialize_database(path)


@pytest.mark.parametrize("page", [3, 2**63])
@pytest.mark.parametrize("q", [None, "quartz"])
def test_query_papers_preserves_empty_out_of_range_page(db, page, q):
    insert_paper(db, Paper(title="Quartz retrieval", source="arxiv"))
    insert_paper(db, Paper(title="Quartz indexing", source="arxiv"))
    insert_paper(db, Paper(title="Unrelated survey", source="openalex"))
    result = query_papers(db, q=q, source="arxiv", page=page, page_size=1)
    assert (result["total"], result["page"], result["page_size"], result["total_pages"]) == (2, page, 1, 2)
    assert result["items"] == []
    assert len(query_papers(db, q=q, source="arxiv", page=2, page_size=1)["items"]) == 1


@pytest.mark.parametrize("page", [3, 2**63])
def test_query_api_logs_preserves_empty_out_of_range_page(db, settings, page):
    db.executemany("""
        INSERT INTO external_api_logs (source, operation, method, status, duration_ms, category, created_at)
        VALUES ('PDF Fetch', 'download_pdf', 'GET', 'ok', 5, 'storage', ?)
    """, [("2025-01-02 12:00:00",), ("2025-01-02 13:00:00",), ("2025-01-03 12:00:00",)])
    filters = {"granularity": "day", "period": "2025-01-02", "kind": "storage", "provider": None, "status": "ok"}
    result = query_api_logs(db, settings, **filters, page=page, page_size=1)
    assert (result["total"], result["page"], result["page_size"], result["total_pages"]) == (2, page, 1, 2)
    assert result["items"] == []
    assert sum(bucket["total_calls"] for bucket in result["timeline"]) == 3
    assert len(query_api_logs(db, settings, **filters, page=2, page_size=1)["items"]) == 1


def test_fts_sync_for_paper_and_versioned_notes(db):
    paper_id = insert_paper(db, Paper(
        title='Tools for "Planning"', abstract="Hierarchical execution", source="arxiv", tags=["工具调用", "RAG"],
    ))
    save_paper_note(db, paper_id, PaperNote(
        source_version="v1", one_sentence="知识推理提升", related_topics=["任务分解"],
    ))
    save_paper_note(db, paper_id, PaperNote(source_version="v2", core_method="循环检索过程"))

    for query in ('"Planning"', "execution", "工具调用", "推理", "知识推理", "任务分解", "循环检索"):
        assert [row["id"] for row in search_papers(db, query)] == [paper_id], query
    assert db.execute("SELECT rowid FROM papers_fts WHERE papers_fts MATCH '知识推理'").fetchone()[0] == paper_id
    assert search_papers(db, "%") == []
    assert search_papers(db, "   ") == []

    save_paper_note(db, paper_id, PaperNote(source_version="v1", one_sentence="新的学习方法"))
    assert search_papers(db, "知识推理") == []
    assert [row["id"] for row in search_papers(db, "学习方法")] == [paper_id]
    assert db.execute("SELECT count(*) FROM paper_notes WHERE paper_id = ?", (paper_id,)).fetchone()[0] == 2

    db.execute("UPDATE papers SET title = 'New title', abstract = '', tags = '[\"memory\"]' WHERE id = ?", (paper_id,))
    for old_term in ("Planning", "execution", "工具调用"):
        assert search_papers(db, old_term) == []
    assert [row["id"] for row in search_papers(db, "memory")] == [paper_id]

    db.execute("DELETE FROM paper_notes WHERE paper_id = ? AND source_version = 'v2'", (paper_id,))
    assert search_papers(db, "循环检索") == []
    assert [row["id"] for row in search_papers(db, "学习方法")] == [paper_id]
    db.execute("DELETE FROM papers WHERE id = ?", (paper_id,))
    assert db.execute("SELECT count(*) FROM papers_fts").fetchone()[0] == 0
    assert db.execute("SELECT count(*) FROM paper_notes").fetchone()[0] == 0
