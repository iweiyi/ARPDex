from __future__ import annotations

import json
import sqlite3
import time
from collections.abc import Iterable
from contextlib import closing, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from importlib.resources import files
from math import fsum
from pathlib import Path
from typing import Any

from .config import DedupSettings, ModelRoute, Settings, Task
from .dedup import DedupMatch, IdentityConflictError, find_duplicate
from .models import (
    AcademicCallLog, ExternalCallLog, IngestionRun, LLMCallLog, LLMUsage, LogFilterKind, LogOrigin,
    Paper, PaperNote, ReadStatus, StorageCallLog, SummaryStatus,
)

MIGRATIONS = (
    "schema_v1.sql", "schema_v2.sql", "schema_v3.sql", "schema_v4.sql", "schema_v5.sql", "schema_v6.sql", "schema_v7.sql",
)
LOCK_TIMEOUT = 5.0
cloud_run_uuid: ContextVar[str | None] = ContextVar("cloud_run_uuid", default=None)


@contextmanager
def cloud_log_scope(run_uuid: str | None):
    token = cloud_run_uuid.set(run_uuid)
    try:
        yield
    finally:
        cloud_run_uuid.reset(token)


def connect(path: Path, *, read_only: bool = False) -> sqlite3.Connection:
    location = f"{path.resolve().as_uri()}?mode=ro" if read_only else path
    connection = sqlite3.connect(location, timeout=LOCK_TIMEOUT, uri=read_only)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def initialize_database(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(connect(path)) as connection:
        _enable_wal(connection)
        migrate_database(connection)


def migrate_database(connection: sqlite3.Connection) -> None:
    with connection:
        connection.execute("BEGIN IMMEDIATE")
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        if version > len(MIGRATIONS):
            raise RuntimeError(f"database schema version {version} is newer than this application")

        for next_version, migration in enumerate(MIGRATIONS[version:], start=version + 1):
            script = files("arpdex").joinpath(migration).read_text(encoding="utf-8")
            # sqlite3.executescript() would commit the open migration transaction.
            statement = ""
            for line in script.splitlines(keepends=True):
                statement += line
                if sqlite3.complete_statement(statement):
                    connection.execute(statement)
                    statement = ""
            if statement.strip():
                raise ValueError(f"incomplete SQL in {migration}")
            connection.execute(f"PRAGMA user_version = {next_version}")


def _enable_wal(connection: sqlite3.Connection) -> None:
    # A concurrent first open can return SQLITE_BUSY before the busy timeout runs.
    deadline = time.monotonic() + LOCK_TIMEOUT
    while True:
        try:
            mode = connection.execute("PRAGMA journal_mode = WAL").fetchone()[0]
            break
        except sqlite3.OperationalError as error:
            if error.sqlite_errorcode != sqlite3.SQLITE_BUSY or time.monotonic() >= deadline:
                raise
            time.sleep(0.025)
    if mode.casefold() != "wal":
        raise RuntimeError("SQLite could not enable WAL mode")


def insert_paper(connection: sqlite3.Connection, paper: Paper) -> int:
    values = _paper_values(paper)
    columns = ", ".join(values)
    parameters = ", ".join(f":{column}" for column in values)
    return connection.execute(f"INSERT INTO papers ({columns}) VALUES ({parameters}) RETURNING id", values).fetchone()[0]


def _paper_values(paper: Paper) -> dict:
    return paper.model_dump(mode="json") | {
        "authors": json.dumps(paper.authors, ensure_ascii=False),
        "tags": json.dumps(paper.tags, ensure_ascii=False),
        "normalized_title": paper.normalized_title,
        "dedup_fingerprint": paper.dedup_fingerprint,
    }


def paper_from_row(row: sqlite3.Row) -> Paper:
    values = {key: row[key] for key in Paper.model_fields if key in row.keys()}
    for key in ("authors", "tags"):
        values[key] = json.loads(values[key])
    return Paper.model_validate(values)


def get_paper(connection: sqlite3.Connection, paper_id: int) -> Paper | None:
    row = connection.execute("SELECT * FROM papers WHERE id = ?", (paper_id,)).fetchone()
    return paper_from_row(row) if row is not None else None


@dataclass(frozen=True)
class PaperImport:
    paper_id: int
    paper: Paper
    match: DedupMatch | None = None


@dataclass(frozen=True)
class CandidateBatch:
    papers: list[Paper]
    duplicates: int
    conflicts: int


def deduplicate_batch(papers: Iterable[Paper], settings: DedupSettings) -> CandidateBatch:
    duplicates = conflicts = 0
    with closing(sqlite3.connect(":memory:")) as connection:
        connection.row_factory = sqlite3.Row
        migrate_database(connection)
        with connection:
            for paper in papers:
                try:
                    imported = merge_paper(connection, paper, settings)
                except IdentityConflictError:
                    conflicts += 1
                else:
                    duplicates += imported.match is not None
        unique = [paper_from_row(row) for row in connection.execute("SELECT * FROM papers ORDER BY id")]
    return CandidateBatch(unique, duplicates, conflicts)


def merge_paper(connection: sqlite3.Connection, incoming: Paper, settings: DedupSettings) -> PaperImport:
    if not connection.in_transaction:
        connection.execute("BEGIN IMMEDIATE")
    match = find_duplicate(connection, incoming, settings)
    if match is None:
        return PaperImport(insert_paper(connection, incoming), incoming)

    stored = get_paper(connection, match.paper_id)
    assert stored is not None
    fill_fields = (
        "abstract", "authors", "published_date", "venue", "arxiv_id", "doi", "semantic_scholar_id", "openalex_id",
        "category", "code_url", "pdf_url", "pdf_path", "obsidian_note_path", "source_url",
    )
    values = {key: getattr(incoming, key) for key in fill_fields if not getattr(stored, key) and getattr(incoming, key)}
    values.update(
        citation_count=max(stored.citation_count, incoming.citation_count),
        influential_citation_count=max(stored.influential_citation_count, incoming.influential_citation_count),
        hf_upvotes=max(stored.hf_upvotes, incoming.hf_upvotes),
        tags=list(dict.fromkeys([*stored.tags, *incoming.tags])),
    )
    if incoming.score is not None and (stored.score is None or incoming.score > stored.score):
        values["score"] = incoming.score
    merged = Paper.model_validate(stored.model_dump() | values)
    previous = _paper_values(stored)
    changed = {key: value for key, value in _paper_values(merged).items() if value != previous[key]}
    if changed:
        assignments = ", ".join(f"{column} = :{column}" for column in changed)
        connection.execute(f"UPDATE papers SET {assignments} WHERE id = :id", changed | {"id": match.paper_id})
    return PaperImport(match.paper_id, merged, match)


def store_artifact(connection: sqlite3.Connection, paper_id: int, kind: str, path: Path | str) -> None:
    column = {"pdf": "pdf_path", "obsidian": "obsidian_note_path"}[kind]
    connection.execute(f"UPDATE papers SET {column} = ? WHERE id = ?", (str(path), paper_id))


def save_screening(connection: sqlite3.Connection, paper_id: int, score: float, category: str, tags: list[str]) -> bool:
    cursor = connection.execute(
        """UPDATE papers SET score = ?, category = ?, tags = ?, summary_status = 'screened', summary_error = NULL
           WHERE id = ? AND (summary_status = 'pending' OR
               (summary_status = 'failed' AND summary_error LIKE 'screen:%'))""",
        (score, category, json.dumps(tags, ensure_ascii=False), paper_id),
    )
    return cursor.rowcount == 1


def mark_screening_failure(connection: sqlite3.Connection, paper_id: int, error: str) -> None:
    connection.execute(
        """UPDATE papers SET summary_status = 'failed', summary_error = ?
           WHERE id = ? AND (summary_status = 'pending' OR
               (summary_status = 'failed' AND summary_error LIKE 'screen:%'))""",
        (error, paper_id),
    )


def set_summary_status(
    connection: sqlite3.Connection,
    paper_id: int,
    status: SummaryStatus,
    error: str | None = None,
    *,
    force: bool = False,
) -> None:
    if force:
        connection.execute(
            "UPDATE papers SET summary_status = ?, summary_error = ? WHERE id = ?",
            (status, error, paper_id),
        )
        return
    connection.execute(
        """UPDATE papers SET summary_status = ?, summary_error = ?
           WHERE id = ? AND summary_status != 'summarized'""",
        (status, error, paper_id),
    )


def papers_for_summary(
    connection: sqlite3.Connection, *, limit: int, retry_failed: bool, screened_min_score: float | None = None,
) -> list[int]:
    return [row[0] for row in connection.execute(
        """SELECT id FROM papers WHERE summary_status = 'pending' OR (? AND summary_status = 'failed')
           OR (summary_status = 'screened' AND score >= ?)
           ORDER BY score DESC NULLS LAST, id LIMIT ?""",
        (retry_failed, screened_min_score, limit),
    )]


def prepared_summary(connection: sqlite3.Connection, paper_id: int) -> PaperNote | None:
    row = connection.execute(
        """SELECT * FROM paper_notes WHERE paper_id = ? AND source_version GLOB 'deep-*'
           ORDER BY updated_at DESC, id DESC LIMIT 1""",
        (paper_id,),
    ).fetchone()
    return _paper_note(row) if row is not None else None


def get_latest_note(connection: sqlite3.Connection, paper_id: int) -> tuple[PaperNote, str] | None:
    row = connection.execute(
        """SELECT * FROM paper_notes WHERE paper_id = ?
           ORDER BY CASE WHEN source_version GLOB 'deep-*' THEN 0 ELSE 1 END, updated_at DESC, id DESC LIMIT 1""",
        (paper_id,),
    ).fetchone()
    if row is None:
        return None
    return _paper_note(row), row["updated_at"]


def _paper_note(row: sqlite3.Row) -> PaperNote:
    # Showcase can read a snapshot built before the language column was added.
    fields = {key: row[key] for key in row.keys() if key in PaperNote.model_fields}
    fields["related_topics"] = json.loads(fields["related_topics"])
    return PaperNote.model_validate(fields)


def save_ingestion_run(connection: sqlite3.Connection, run: IngestionRun, run_id: int | None = None) -> int:
    values = run.model_dump(mode="json")
    if run_id is None:
        columns = ", ".join(values)
        parameters = ", ".join(f":{column}" for column in values)
        return connection.execute(
            f"INSERT INTO ingestion_runs ({columns}) VALUES ({parameters}) RETURNING id", values
        ).fetchone()[0]
    assignments = ", ".join(f"{column} = :{column}" for column in values)
    connection.execute(f"UPDATE ingestion_runs SET {assignments} WHERE id = :id", values | {"id": run_id})
    return run_id


def save_paper_note(
    connection: sqlite3.Connection, paper_id: int, note: PaperNote, *, updated_at: str | None = None,
) -> None:
    connection.execute(
        """
        INSERT INTO paper_notes (paper_id, source_version, language, one_sentence, research_question, core_method,
                                 key_experiments, limitations_and_insights, related_topics, updated_at)
        VALUES (:paper_id, :source_version, :language, :one_sentence, :research_question, :core_method,
                :key_experiments, :limitations_and_insights, :related_topics, coalesce(:updated_at, CURRENT_TIMESTAMP))
        ON CONFLICT (paper_id, source_version) DO UPDATE SET
            language = excluded.language,
            one_sentence = excluded.one_sentence,
            research_question = excluded.research_question,
            core_method = excluded.core_method,
            key_experiments = excluded.key_experiments,
            limitations_and_insights = excluded.limitations_and_insights,
            related_topics = excluded.related_topics,
            updated_at = excluded.updated_at
        """,
        note.model_dump() | {
            "paper_id": paper_id,
            "updated_at": updated_at,
            "related_topics": json.dumps(note.related_topics, ensure_ascii=False),
        },
    )


def search_papers(connection: sqlite3.Connection, query: str, *, limit: int = 50) -> list[sqlite3.Row]:
    query = query.strip()
    if not query:
        return []
    if limit < 1 or "\0" in query:
        raise ValueError("search needs a positive limit and a query without NUL characters")
    if len(query) < 3:
        return connection.execute(
            """
            SELECT papers.* FROM papers_fts JOIN papers ON papers.id = papers_fts.rowid
            WHERE instr(lower(papers_fts.title), lower(?)) > 0
               OR instr(lower(papers_fts.abstract), lower(?)) > 0
               OR instr(lower(papers_fts.tags), lower(?)) > 0
               OR instr(lower(papers_fts.summary), lower(?)) > 0
            ORDER BY papers.id LIMIT ?
            """,
            (query, query, query, query, limit),
        ).fetchall()

    phrase = '"' + query.replace('"', '""') + '"'
    return connection.execute(
        """
        SELECT papers.* FROM papers_fts JOIN papers ON papers.id = papers_fts.rowid
        WHERE papers_fts MATCH ? ORDER BY rank, papers.id LIMIT ?
        """,
        (phrase, limit),
    ).fetchall()


LLM_LOG_COLUMNS = (
    "task, provider, model, status, status_code, input_tokens, output_tokens, "
    "estimated_cost_usd, duration_ms, error_type, created_at"
)
EXTERNAL_LOG_COLUMNS = "source, operation, method, status_code, status, duration_ms, error_type, created_at, category"


def _insert_call_logs(
    connection: sqlite3.Connection, table: str, columns: str, logs: Iterable[LLMCallLog | ExternalCallLog],
    origin: LogOrigin, run_uuid: str | None,
) -> None:
    keys = columns.split(", ")
    params = ", ".join("?" for _ in range(len(keys) + 2))
    rows = []
    for log in logs:
        data = log.model_dump()
        if isinstance(log, AcademicCallLog):
            data["category"] = "academic"
        data["created_at"] = log.created_at.astimezone(UTC).replace(tzinfo=None).isoformat(sep=" ")
        rows.append((*[data[key] for key in keys], origin, run_uuid))
    connection.executemany(f"INSERT INTO {table} ({columns}, origin, run_uuid) VALUES ({params})", rows)


def record_llm_usage(
    path: Path, task: Task, route: ModelRoute, usage: LLMUsage, *, error_type: str | None = None,
    status_code: int | None = None, duration_ms: int | None = None, run_uuid: str | None = None,
) -> None:
    log = LLMCallLog(
        task=task, provider=route.provider, model=route.model, status="error" if error_type else "ok",
        error_type=error_type, status_code=status_code, duration_ms=duration_ms,
        created_at=datetime.now(UTC), **usage.model_dump(),
    )
    with closing(connect(path)) as connection, connection:
        _insert_call_logs(connection, "llm_usage_logs", LLM_LOG_COLUMNS, [log], "cloud" if run_uuid else "local", run_uuid)


def record_external_call(path: Path, log: ExternalCallLog, *, run_uuid: str | None = None) -> None:
    with closing(connect(path)) as connection, connection:
        _insert_call_logs(connection, "external_api_logs", EXTERNAL_LOG_COLUMNS, [log], "cloud" if run_uuid else "local", run_uuid)


def cloud_call_logs(connection: sqlite3.Connection, run_uuid: str) -> tuple[list[LLMCallLog], list[ExternalCallLog]]:
    def records(table: str, columns: str) -> Iterable[dict]:
        for row in connection.execute(f"SELECT {columns} FROM {table} WHERE run_uuid = ? ORDER BY id", (run_uuid,)):
            data = dict(row)
            data["created_at"] = datetime.fromisoformat(data["created_at"]).replace(tzinfo=UTC)
            yield data

    llm = [LLMCallLog.model_validate(row) for row in records("llm_usage_logs", LLM_LOG_COLUMNS)]
    external: list[ExternalCallLog] = []
    for row in records("external_api_logs", EXTERNAL_LOG_COLUMNS):
        if row["category"] == "storage":
            external.append(StorageCallLog.model_validate(row))
        else:
            del row["category"]
            external.append(AcademicCallLog.model_validate(row))
    return llm, external


def import_cloud_call_logs(
    connection: sqlite3.Connection, run_uuid: str,
    llm: list[LLMCallLog] | None, academic: list[ExternalCallLog] | None,
) -> None:
    # Call within the import's write transaction so an entire run's log set is atomic.
    if llm and connection.execute("SELECT 1 FROM llm_usage_logs WHERE run_uuid = ? LIMIT 1", (run_uuid,)).fetchone() is None:
        _insert_call_logs(connection, "llm_usage_logs", LLM_LOG_COLUMNS, llm, "cloud", run_uuid)
    # The legacy academic argument now also carries storage calls from version 2 manifests.
    for category, log_type in (("academic", AcademicCallLog), ("storage", StorageCallLog)):
        logs = [log for log in academic or () if isinstance(log, log_type)]
        if logs and connection.execute(
            "SELECT 1 FROM external_api_logs WHERE run_uuid = ? AND category = ? LIMIT 1", (run_uuid, category),
        ).fetchone() is None:
            _insert_call_logs(connection, "external_api_logs", EXTERNAL_LOG_COLUMNS, logs, "cloud", run_uuid)


def budget_status(connection: sqlite3.Connection, daily_usd_limit: float | None) -> dict[str, Any]:
    today = datetime.now(UTC).date()
    tomorrow = today + timedelta(days=1)
    costs = connection.execute(
        """
        SELECT estimated_cost_usd FROM llm_usage_logs
        WHERE created_at >= ? AND created_at < ? AND estimated_cost_usd IS NOT NULL
        """,
        (today.isoformat(), tomorrow.isoformat()),
    )
    spent = fsum(row[0] for row in costs)
    return {
        "daily_usd_limit": daily_usd_limit,
        "spent_today_usd": spent,
        "remaining_usd": max(0.0, daily_usd_limit - spent) if daily_usd_limit is not None else None,
        "exceeded": daily_usd_limit is not None and spent >= daily_usd_limit,
    }


_UNSET: Any = object()

_ORDER_BY_CLAUSES = {
    ("score", "desc"): "score IS NULL, score DESC, id DESC",
    ("score", "asc"): "score IS NULL, score ASC, id ASC",
    ("published_date", "desc"): "published_date IS NULL, published_date DESC, id DESC",
    ("published_date", "asc"): "published_date IS NULL, published_date ASC, id ASC",
    ("citation_count", "desc"): "citation_count DESC, id DESC",
    ("citation_count", "asc"): "citation_count ASC, id ASC",
    ("hf_upvotes", "desc"): "hf_upvotes DESC, id DESC",
    ("hf_upvotes", "asc"): "hf_upvotes ASC, id ASC",
    ("created_at", "desc"): "created_at DESC, id DESC",
    ("created_at", "asc"): "created_at ASC, id ASC",
}


def update_paper_fields(
    connection: sqlite3.Connection,
    paper_id: int,
    *,
    read_status: ReadStatus | Any = _UNSET,
    category: str | None | Any = _UNSET,
    tags: list[str] | Any = _UNSET,
    score: float | None | Any = _UNSET,
) -> Paper | None:
    stored = get_paper(connection, paper_id)
    if stored is None:
        return None
    updates: dict[str, Any] = {}
    if read_status is not _UNSET:
        updates["read_status"] = read_status
    if category is not _UNSET:
        updates["category"] = category
    if tags is not _UNSET:
        updates["tags"] = list(dict.fromkeys(tags))
    if score is not _UNSET:
        updates["score"] = score

    updated = Paper.model_validate(stored.model_dump() | updates)
    previous = _paper_values(stored)
    changed = {key: value for key, value in _paper_values(updated).items() if value != previous[key]}
    if changed:
        assignments = ", ".join(f"{column} = :{column}" for column in changed)
        connection.execute(f"UPDATE papers SET {assignments} WHERE id = :id", changed | {"id": paper_id})
    return updated


def list_ingestion_runs(connection: sqlite3.Connection, *, limit: int = 10) -> list[dict[str, Any]]:
    if limit < 1:
        raise ValueError("limit must be positive")
    rows = connection.execute(
        "SELECT * FROM ingestion_runs ORDER BY id DESC LIMIT ?",
        (limit,),
    ).fetchall()
    return [dict(row) for row in rows]


def _usage_aggregate(connection: sqlite3.Connection, where_clause: str = "") -> tuple[dict[str, Any], list[dict[str, Any]]]:
    summary_row = connection.execute(
        f"""
        SELECT
            count(*) AS calls,
            coalesce(sum(CASE WHEN status = 'ok' THEN 1 ELSE 0 END), 0) AS ok_calls,
            coalesce(sum(CASE WHEN status = 'error' THEN 1 ELSE 0 END), 0) AS error_calls,
            coalesce(sum(coalesce(input_tokens, 0)), 0) AS input_tokens,
            coalesce(sum(coalesce(output_tokens, 0)), 0) AS output_tokens,
            coalesce(sum(coalesce(estimated_cost_usd, 0.0)), 0.0) AS estimated_cost_usd
        FROM llm_usage_logs
        {where_clause}
        """
    ).fetchone()
    summary = {
        "calls": int(summary_row["calls"]),
        "ok_calls": int(summary_row["ok_calls"]),
        "error_calls": int(summary_row["error_calls"]),
        "input_tokens": int(summary_row["input_tokens"]),
        "output_tokens": int(summary_row["output_tokens"]),
        "total_tokens": int(summary_row["input_tokens"]) + int(summary_row["output_tokens"]),
        "estimated_cost_usd": round(float(summary_row["estimated_cost_usd"]), 6),
    }

    grouped_rows = connection.execute(
        f"""
        SELECT
            provider,
            task,
            count(*) AS calls,
            coalesce(sum(CASE WHEN status = 'ok' THEN 1 ELSE 0 END), 0) AS ok_calls,
            coalesce(sum(CASE WHEN status = 'error' THEN 1 ELSE 0 END), 0) AS error_calls,
            coalesce(sum(coalesce(input_tokens, 0)), 0) AS input_tokens,
            coalesce(sum(coalesce(output_tokens, 0)), 0) AS output_tokens,
            coalesce(sum(coalesce(estimated_cost_usd, 0.0)), 0.0) AS estimated_cost_usd
        FROM llm_usage_logs
        {where_clause}
        GROUP BY provider, task
        ORDER BY estimated_cost_usd DESC, calls DESC, provider ASC, task ASC
        """
    ).fetchall()
    breakdown = [
        {
            "provider": row["provider"],
            "task": row["task"],
            "calls": int(row["calls"]),
            "ok_calls": int(row["ok_calls"]),
            "error_calls": int(row["error_calls"]),
            "input_tokens": int(row["input_tokens"]),
            "output_tokens": int(row["output_tokens"]),
            "total_tokens": int(row["input_tokens"]) + int(row["output_tokens"]),
            "estimated_cost_usd": round(float(row["estimated_cost_usd"]), 6),
        }
        for row in grouped_rows
    ]
    return summary, breakdown


def get_dashboard_overview(connection: sqlite3.Connection, settings: Settings) -> dict[str, Any]:
    total_papers = int(connection.execute("SELECT count(*) FROM papers").fetchone()[0])

    status_counts = {"pending": 0, "screened": 0, "summarized": 0, "failed": 0}
    for row in connection.execute("SELECT summary_status, count(*) AS cnt FROM papers GROUP BY summary_status"):
        if row["summary_status"] in status_counts:
            status_counts[row["summary_status"]] = int(row["cnt"])

    read_status_counts = {"unread": 0, "reading": 0, "read": 0, "archived": 0}
    for row in connection.execute("SELECT read_status, count(*) AS cnt FROM papers GROUP BY read_status"):
        if row["read_status"] in read_status_counts:
            read_status_counts[row["read_status"]] = int(row["cnt"])

    new_papers_7d = int(
        connection.execute("SELECT count(*) FROM papers WHERE datetime(created_at) >= datetime('now', '-7 days')").fetchone()[0]
    )
    new_papers_30d = int(
        connection.execute("SELECT count(*) FROM papers WHERE datetime(created_at) >= datetime('now', '-30 days')").fetchone()[0]
    )

    funnel_row = connection.execute(
        """
        SELECT
            count(*) AS total,
            coalesce(sum(CASE WHEN score IS NOT NULL THEN 1 ELSE 0 END), 0) AS scored,
            coalesce(sum(CASE WHEN score >= ? THEN 1 ELSE 0 END), 0) AS passed_screening,
            coalesce(sum(CASE WHEN score >= ? THEN 1 ELSE 0 END), 0) AS deep_summary_eligible,
            coalesce(sum(CASE WHEN summary_status = 'summarized' THEN 1 ELSE 0 END), 0) AS summarized,
            coalesce(sum(CASE WHEN pdf_path IS NOT NULL AND trim(pdf_path) != '' THEN 1 ELSE 0 END), 0) AS pdf_archived,
            coalesce(sum(CASE WHEN obsidian_note_path IS NOT NULL AND trim(obsidian_note_path) != '' THEN 1 ELSE 0 END), 0) AS obsidian_exported
        FROM papers
        """,
        (settings.screening.min_score, settings.screening.deep_summary_min_score),
    ).fetchone()
    funnel = {key: int(funnel_row[key]) for key in funnel_row.keys()}

    show_operations = settings.edition != "showcase"
    usage_total, breakdown_total = _usage_aggregate(connection, "" if show_operations else "WHERE 0")
    usage_30d, breakdown_30d = _usage_aggregate(
        connection, "WHERE datetime(created_at) >= datetime('now', '-30 days')" if show_operations else "WHERE 0",
    )

    embedding_count = 0
    if connection.execute(
        "SELECT 1 FROM sqlite_schema WHERE type = 'table' AND name = 'paper_embeddings'"
    ).fetchone():
        embedding_count = int(
            connection.execute(
                "SELECT count(*) FROM paper_embeddings WHERE model = ?",
                (settings.embedding_model,),
            ).fetchone()[0]
        )

    return {
        "total_papers": total_papers,
        "status_counts": status_counts,
        "read_status_counts": read_status_counts,
        "new_papers_7d": new_papers_7d,
        "new_papers_30d": new_papers_30d,
        "funnel": funnel,
        "llm_usage": {
            "total": usage_total,
            "last_30d": usage_30d,
            "by_provider_task_total": breakdown_total,
            "by_provider_task_30d": breakdown_30d,
        },
        "recent_runs": list_ingestion_runs(connection, limit=10) if show_operations else [],
        "embedding_count": embedding_count,
        "budget": budget_status(connection, settings.budget.daily_usd_limit) if show_operations else None,
    }


LOG_PERIOD_FORMATS = {"day": "%Y-%m-%d", "month": "%Y-%m", "year": "%Y"}


def query_api_logs(
    connection: sqlite3.Connection, settings: Settings, *,
    granularity: str, period: str | None, kind: LogFilterKind, provider: str | None,
    status: str | None, page: int, page_size: int,
) -> dict[str, Any]:
    if page < 1:
        raise ValueError("page must be at least 1")
    if not 1 <= page_size <= 200:
        raise ValueError("page_size must be between 1 and 200")
    llm = """
            SELECT id, 'llm' AS kind, created_at, origin, provider, model AS model_or_operation, task,
                   status, status_code, input_tokens, output_tokens, estimated_cost_usd, duration_ms, error_type
            FROM llm_usage_logs
        """
    external = """
            SELECT id, category AS kind, created_at, origin, source AS provider, operation AS model_or_operation,
                   NULL AS task, status, status_code, NULL AS input_tokens, NULL AS output_tokens,
                   NULL AS estimated_cost_usd, duration_ms, error_type
            FROM external_api_logs
        """
    unified = {"all": f"{llm} UNION ALL {external}", "llm": llm,
               "academic": external + " WHERE category = 'academic'",
               "storage": external + " WHERE category = 'storage'"}[kind]
    filters = []
    params = [LOG_PERIOD_FORMATS[granularity]]
    if provider is not None:
        filters.append("provider = ? COLLATE NOCASE")
        params.append(provider)
    if status is not None:
        filters.append("status = ?")
        params.append(status)
    where = " WHERE " + " AND ".join(filters) if filters else ""
    logs = f"WITH logs AS (SELECT *, strftime(?, created_at) AS period FROM ({unified}){where})"
    timeline = []
    for row in connection.execute(f"""
        {logs}
        SELECT period, count(*) AS total_calls, sum(kind = 'llm') AS llm_calls,
               sum(kind = 'academic') AS academic_calls, sum(kind = 'storage') AS storage_calls,
               sum(status = 'ok') AS ok_calls,
               sum(status = 'error') AS error_calls, coalesce(sum(input_tokens), 0) AS input_tokens,
               coalesce(sum(output_tokens), 0) AS output_tokens,
               coalesce(sum(estimated_cost_usd), 0.0) AS estimated_cost_usd,
               json_group_array(DISTINCT provider ORDER BY provider) AS apis
        FROM logs WHERE period IS NOT NULL GROUP BY period ORDER BY period DESC
        """, params):
        group = dict(row)
        group["apis"] = json.loads(group["apis"])
        timeline.append(group)

    if period is not None:
        where = " WHERE period = ?"
        params.append(period)
    else:
        where = ""
    total = connection.execute(f"{logs} SELECT count(*) FROM logs{where}", params).fetchone()[0]
    offset = (page - 1) * page_size
    items = []
    if offset < total:
        items = [dict(row) for row in connection.execute(f"""
            {logs}
            SELECT id, kind, created_at, origin, provider, model_or_operation, task, status, status_code,
                   input_tokens, output_tokens, estimated_cost_usd, duration_ms, error_type
            FROM logs{where}
            ORDER BY julianday(created_at) DESC, kind, id DESC LIMIT ? OFFSET ?
            """, [*params, page_size, offset])]
    return {
        "budget": budget_status(connection, settings.budget.daily_usd_limit),
        "timeline": timeline, "items": items, "total": total, "page": page, "page_size": page_size,
        "total_pages": (total + page_size - 1) // page_size,
    }


def query_papers(
    connection: sqlite3.Connection,
    *,
    q: str | None = None,
    embedder: Any = None,
    category: str | None = None,
    read_status: str | None = None,
    summary_status: str | None = None,
    year: int | None = None,
    min_score: float | None = None,
    source: str | None = None,
    sort_by: str | None = None,
    sort_order: str = "desc",
    page: int = 1,
    page_size: int = 20,
) -> dict[str, Any]:
    if page < 1:
        raise ValueError("page must be at least 1")
    if not 1 <= page_size <= 100:
        raise ValueError("page_size must be between 1 and 100")
    if sort_order not in {"asc", "desc"}:
        raise ValueError("sort_order must be 'asc' or 'desc'")
    allowed_sorts = {"relevance", "score", "published_date", "citation_count", "hf_upvotes", "created_at"}
    if sort_by is not None and sort_by not in allowed_sorts:
        raise ValueError(f"unsupported sort_by: {sort_by}")

    available_years = [
        int(row[0])
        for row in connection.execute(
            """SELECT DISTINCT substr(published_date, 1, 4) AS y
               FROM papers
               WHERE published_date IS NOT NULL AND length(published_date) >= 4
               ORDER BY y DESC"""
        )
        if row[0].isdigit()
    ]
    available_sources = [
        row[0]
        for row in connection.execute(
            "SELECT DISTINCT source FROM papers WHERE source IS NOT NULL AND trim(source) != '' ORDER BY source ASC"
        )
    ]

    cleaned_query = q.strip() if q and q.strip() else None
    offset = (page - 1) * page_size

    if cleaned_query is not None:
        from .search.hybrid import hybrid_search

        matched = hybrid_search(connection, cleaned_query, embedder=embedder, limit=500)
        filtered = [
            row
            for row in matched
            if (category is None or row["category"] == category)
            and (read_status is None or row["read_status"] == read_status)
            and (summary_status is None or row["summary_status"] == summary_status)
            and (year is None or (row["published_date"] is not None and str(row["published_date"])[:4] == f"{year:04d}"))
            and (min_score is None or (row["score"] is not None and float(row["score"]) >= min_score))
            and (source is None or row["source"] == source)
        ]
        effective_sort = sort_by or "relevance"
        if effective_sort == "relevance":
            if sort_order == "asc":
                filtered.reverse()
        else:
            non_null = [row for row in filtered if row[effective_sort] is not None]
            nulls = [row for row in filtered if row[effective_sort] is None]
            non_null.sort(key=lambda row: (row[effective_sort], row["id"]), reverse=(sort_order == "desc"))
            filtered = [*non_null, *nulls]
        total = len(filtered)
        page_rows = filtered[offset : offset + page_size]
    else:
        conditions: list[str] = []
        params: list[Any] = []
        if category is not None:
            conditions.append("category = ?")
            params.append(category)
        if read_status is not None:
            conditions.append("read_status = ?")
            params.append(read_status)
        if summary_status is not None:
            conditions.append("summary_status = ?")
            params.append(summary_status)
        if year is not None:
            conditions.append("substr(published_date, 1, 4) = ?")
            params.append(f"{year:04d}")
        if min_score is not None:
            conditions.append("score >= ?")
            params.append(min_score)
        if source is not None:
            conditions.append("source = ?")
            params.append(source)

        where_sql = f"WHERE {' AND '.join(conditions)}" if conditions else ""
        effective_sort = "score" if sort_by in (None, "relevance") else sort_by
        order_clause = _ORDER_BY_CLAUSES[(effective_sort, sort_order)]
        total = int(connection.execute(f"SELECT count(*) FROM papers {where_sql}", params).fetchone()[0])
        page_rows = []
        if offset < total:
            page_rows = connection.execute(
                f"SELECT * FROM papers {where_sql} ORDER BY {order_clause} LIMIT ? OFFSET ?",
                [*params, page_size, offset],
            ).fetchall()

    snippets: dict[int, str] = {}
    if page_rows:
        ids = [int(row["id"]) for row in page_rows]
        placeholders = ",".join("?" for _ in ids)
        note_rows = connection.execute(
            f"""SELECT paper_id, one_sentence
                FROM paper_notes
                WHERE paper_id IN ({placeholders})
                ORDER BY CASE WHEN source_version GLOB 'deep-*' THEN 0 ELSE 1 END, updated_at DESC, id DESC""",
            ids,
        ).fetchall()
        for note_row in note_rows:
            pid = int(note_row["paper_id"])
            if pid not in snippets and note_row["one_sentence"]:
                snippets[pid] = note_row["one_sentence"]

    items = [
        paper_from_row(row).model_dump(mode="json")
        | {
            "id": int(row["id"]),
            "created_at": row["created_at"],
            "one_sentence": snippets.get(int(row["id"]), ""),
        }
        for row in page_rows
    ]
    total_pages = (total + page_size - 1) // page_size
    return {
        "items": items,
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": total_pages,
        "query": cleaned_query,
        "available_years": available_years,
        "available_sources": available_sources,
    }
