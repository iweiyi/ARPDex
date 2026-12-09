from __future__ import annotations

import asyncio
import json
from contextlib import closing
from datetime import UTC, date, datetime, timedelta
from importlib.resources import files
from pathlib import Path
from uuid import uuid4

import httpx
import pytest

from arpdex import cli, config
from arpdex.api.main import create_app
from arpdex.db import connect, get_latest_note, get_paper, initialize_database, insert_paper
from arpdex.models import AcademicCallLog, LLMCallLog, Paper, PaperNote, StorageCallLog
from arpdex.pipelines.cloud_sync import CloudPaper, DailyManifest, sync_cloud
from arpdex.storage import LocalDriveAdapter

RELATIVE_PDF = "PDFs/2026/llm_agents/cloud-paper.pdf"
PAPER = Paper(
    title="Cloud paper", source="arxiv", arxiv_id="2612.12345", published_date=date(2026, 12, 5),
    category="llm_agents", tags=["agents"], score=93, summary_status="summarized",
)


def _manifest(settings, *, relative=RELATIVE_PDF, text="云端中文精读", year=2026, language=None):
    when = datetime(year, 12, 6, tzinfo=UTC)
    manifest = DailyManifest(date=when.date(), run_uuid=uuid4(), created_at=when, papers=[
        CloudPaper(
            paper=PAPER, pdf_relative_path=relative,
            note=PaperNote(source_version="deep-pdf", language=language, one_sentence=text), note_updated_at=when,
        )
    ])
    path = settings.paths.gdrive_dir / "SyncState" / manifest.filename
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(manifest.model_dump_json(), encoding="utf-8")
    return path


def _mounted_pdf(settings):
    path = settings.paths.gdrive_dir / RELATIVE_PDF
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"%PDF-1.7\nmounted")
    return path


def test_v3_database_migration_preserves_papers_and_notes(tmp_path):
    path = tmp_path / "old-v3.db"
    with closing(connect(path)) as connection, connection:
        for version in (1, 2, 3):
            script = files("arpdex").joinpath(f"schema_v{version}.sql").read_text(encoding="utf-8")
            connection.executescript(script)
        connection.execute("PRAGMA user_version = 3")
        paper_id = insert_paper(connection, PAPER)
        connection.execute(
            "INSERT INTO paper_notes (paper_id, source_version, one_sentence) VALUES (?, 'deep-pdf', ?)",
            (paper_id, "迁移前已保存"),
        )

    initialize_database(path)
    initialize_database(path)
    with closing(connect(path)) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 7
        assert get_paper(connection, paper_id) == PAPER
        assert get_latest_note(connection, paper_id)[0].one_sentence == "迁移前已保存"
        assert get_latest_note(connection, paper_id)[0].language is None
        assert connection.execute("SELECT count(*) FROM cloud_sync_manifests").fetchone()[0] == 0
        assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"


def test_sync_cloud_cli_dry_run_and_idempotent_real_import(project_root, settings, monkeypatch, capsys):
    monkeypatch.setattr(config, "PROJECT_ROOT", project_root)
    pdf = _mounted_pdf(settings)
    manifest = _manifest(settings)
    assert cli.main(["sync-cloud", "--dry-run"]) == 0
    assert "已就绪 1 份，导入 0 份" in capsys.readouterr().out
    assert not settings.paths.sqlite_path.exists() and not settings.paths.obsidian_dir.exists()

    initialize_database(settings.paths.sqlite_path)
    with closing(connect(settings.paths.sqlite_path)) as connection, connection:
        paper_id = insert_paper(connection, Paper(title="Existing paper", source="arxiv", arxiv_id=PAPER.arxiv_id, read_status="read"))
    assert cli.main(["sync-cloud"]) == 0
    note_path = settings.paths.obsidian_dir / "Papers" / "2026" / "2612.12345.md"
    assert "云端中文精读" in note_path.read_text(encoding="utf-8")
    assert str(pdf) == str(pdf.resolve())
    assert "summary_basis: pdf" in note_path.read_text(encoding="utf-8")
    note_path.write_text("用户已有本地编辑", encoding="utf-8")

    assert cli.main(["sync-cloud"]) == 0
    assert "导入 0 份，跳过 1 份" in capsys.readouterr().out
    assert note_path.read_text(encoding="utf-8") == "用户已有本地编辑"
    with closing(connect(settings.paths.sqlite_path)) as connection:
        paper = get_paper(connection, paper_id)
        assert (paper.pdf_path, paper.obsidian_note_path, paper.read_status, paper.summary_status) == (
            str(pdf.resolve()), str(note_path), "read", "summarized",
        )
        assert get_latest_note(connection, paper_id)[0].one_sentence == "云端中文精读"
        assert connection.execute("SELECT count(*) FROM papers").fetchone()[0] == 1
        assert connection.execute("SELECT count(*) FROM paper_notes").fetchone()[0] == 1
        filename, imported_at = connection.execute("SELECT filename, imported_at FROM cloud_sync_manifests").fetchone()
        assert filename == manifest.name and imported_at


def test_missing_pdf_defers_manifest_and_unsafe_paths_are_rejected(settings):
    manifest = _manifest(settings)
    bad = json.loads(manifest.read_text(encoding="utf-8"))
    bad["run_uuid"] = str(uuid4())
    bad["papers"][0]["pdf_relative_path"] = "PDFs/2026/../private.pdf"
    manifest.with_name(f"daily_manifest_{bad['date']}_{bad['run_uuid']}.json").write_text(
        json.dumps(bad), encoding="utf-8",
    )
    result = sync_cloud(settings)
    assert (result.deferred, result.imported, len(result.errors)) == (1, 0, 1)
    assert not settings.paths.obsidian_dir.exists()
    with closing(connect(settings.paths.sqlite_path)) as connection:
        assert connection.execute("SELECT count(*) FROM cloud_sync_manifests").fetchone()[0] == 0
        assert connection.execute("SELECT count(*) FROM papers").fetchone()[0] == 0
    _mounted_pdf(settings)
    second = sync_cloud(settings)
    assert (second.imported, second.deferred, len(second.errors)) == (1, 0, 1)


def test_sync_cloud_merges_paper_from_overlapping_utc_windows(settings):
    overlap = date(2026, 12, 5)
    state = settings.paths.gdrive_dir / "SyncState"
    state.mkdir(parents=True)

    first_paper = Paper(title="Shared paper", source="arxiv", arxiv_id="2612.12345", published_date=overlap)
    first = DailyManifest(
        date=overlap, created_at=datetime(2026, 12, 5, 9, tzinfo=UTC), run_uuid=uuid4(),
        window_start=overlap - timedelta(days=1), window_end=overlap, papers=[CloudPaper(paper=first_paper)],
    )
    (state / first.filename).write_text(first.model_dump_json(), encoding="utf-8")
    assert sync_cloud(settings).imported == 1
    with closing(connect(settings.paths.sqlite_path)) as connection:
        shared_id = connection.execute("SELECT id FROM papers WHERE arxiv_id = ?", (first_paper.arxiv_id,)).fetchone()[0]

    next_day = overlap + timedelta(days=1)
    second = DailyManifest(
        date=next_day, created_at=datetime(2026, 12, 6, 9, tzinfo=UTC), run_uuid=uuid4(),
        window_start=overlap, window_end=next_day, papers=[
            CloudPaper(paper=Paper(
                title=first_paper.title, source="huggingface", arxiv_id="2612.12345v2", published_date=overlap,
                abstract="Metadata from a second source.", hf_upvotes=12,
            )),
            CloudPaper(paper=Paper(title="Next day's paper", source="arxiv", arxiv_id="2612.12346", published_date=next_day)),
        ],
    )
    (state / second.filename).write_text(second.model_dump_json(), encoding="utf-8")
    result = sync_cloud(settings)
    assert (result.imported, result.skipped, result.papers, result.errors) == (1, 1, 2, [])
    with closing(connect(settings.paths.sqlite_path)) as connection:
        rows = connection.execute("SELECT id, arxiv_id FROM papers ORDER BY arxiv_id").fetchall()
        assert [row["arxiv_id"] for row in rows] == ["2612.12345", "2612.12346"]
        assert rows[0]["id"] == shared_id
        shared = get_paper(connection, shared_id)
        assert (shared.abstract, shared.hf_upvotes) == ("Metadata from a second source.", 12)


def test_sync_cloud_replaying_same_manifest_keeps_paper_and_all_call_logs(settings):
    when = datetime(2026, 12, 6, 8, tzinfo=UTC)
    manifest = DailyManifest(
        version=2, date=when.date(), created_at=when, run_uuid=uuid4(),
        papers=[CloudPaper(
            paper=PAPER, note=PaperNote(source_version="deep-abstract", one_sentence="Synthetic note"), note_updated_at=when,
        )],
        llm_usage_logs=[LLMCallLog(
            task="deep_summary", provider="synthetic", model="mock-model", status="ok",
            created_at=when, estimated_cost_usd=0.25,
        )],
        external_api_logs=[
            AcademicCallLog(source="Hugging Face", operation="daily", method="GET", status="ok", duration_ms=15, created_at=when),
            StorageCallLog(source="PDF Fetch", operation="download_pdf", method="GET", status="ok", duration_ms=30, created_at=when),
        ],
    )
    state = settings.paths.gdrive_dir / "SyncState"
    state.mkdir(parents=True)
    (state / manifest.filename).write_text(manifest.model_dump_json(), encoding="utf-8")

    first = sync_cloud(settings)
    assert (first.imported, first.papers, first.notes, first.errors) == (1, 1, 1, [])
    with closing(connect(settings.paths.sqlite_path)) as connection:
        tables = ("papers", "paper_notes", "llm_usage_logs", "external_api_logs", "cloud_sync_manifests")
        before = [connection.execute(f"SELECT * FROM {table} ORDER BY rowid").fetchall() for table in tables]
        assert list(map(len, before)) == [1, 1, 1, 2, 1]
        assert before[2][0]["estimated_cost_usd"] == 0.25
        assert [row["category"] for row in before[3]] == ["academic", "storage"]
        assert all(row["run_uuid"] == str(manifest.run_uuid) for row in before[2] + before[3])

    replay = sync_cloud(settings)
    assert (replay.imported, replay.skipped, replay.papers, replay.notes, replay.errors) == (0, 1, 0, 0, [])
    with closing(connect(settings.paths.sqlite_path)) as connection:
        after = [connection.execute(f"SELECT * FROM {table} ORDER BY rowid").fetchall() for table in tables]
    assert after == before


def test_manifest_usage_import_is_idempotent_by_run_uuid_and_accepts_v1(settings):
    when = datetime(2026, 12, 6, 8, tzinfo=UTC)
    old = {"version": 1, "date": when.date().isoformat(), "created_at": when.isoformat(),
           "run_uuid": str(uuid4()), "papers": []}
    legacy = DailyManifest.model_validate(old)
    assert legacy.llm_usage_logs is None and legacy.external_api_logs is None
    manifest = DailyManifest(
        date=when.date(), created_at=when, run_uuid=uuid4(), papers=[],
        llm_usage_logs=[
            LLMCallLog(task="screen", provider="deepseek", model="model", status="ok",
                       created_at=when, estimated_cost_usd=0.25, input_tokens=10, output_tokens=2),
            LLMCallLog(task="screen", provider="deepseek", model="model", status="error",
                       created_at=when, error_type="BudgetExceededError"),
        ],
        external_api_logs=[AcademicCallLog(
            source="OpenAlex", operation="works", method="GET", status="ok", status_code=200,
            duration_ms=20, created_at=when,
        )],
    )
    state = settings.paths.gdrive_dir / "SyncState"
    state.mkdir(parents=True)
    (state / legacy.filename).write_text(json.dumps(old), encoding="utf-8")
    (state / manifest.filename).write_text(manifest.model_dump_json(), encoding="utf-8")
    upgraded = manifest.model_copy(update={
        "version": 2, "date": manifest.date + timedelta(days=1),
        "external_api_logs": [*manifest.external_api_logs, StorageCallLog(
            source="Google Drive", operation="upload", method="POST", status="ok", status_code=200,
            duration_ms=30, created_at=when,
        )],
    })
    (state / upgraded.filename).write_text(upgraded.model_dump_json(), encoding="utf-8")
    duplicate = upgraded.model_copy(update={"date": manifest.date + timedelta(days=2)})
    (state / duplicate.filename).write_text(duplicate.model_dump_json(), encoding="utf-8")
    preview = sync_cloud(settings, dry_run=True)
    assert preview.ready == 4 and not settings.paths.sqlite_path.exists()
    assert sync_cloud(settings).imported == 4
    assert sync_cloud(settings).skipped == 4
    with closing(connect(settings.paths.sqlite_path)) as connection:
        assert [tuple(row) for row in connection.execute(
            "SELECT origin, run_uuid, status, estimated_cost_usd FROM llm_usage_logs ORDER BY id"
        )] == [("cloud", str(manifest.run_uuid), "ok", 0.25), ("cloud", str(manifest.run_uuid), "error", None)]
        assert [tuple(row) for row in connection.execute(
            "SELECT origin, run_uuid, category, source, created_at FROM external_api_logs ORDER BY id"
        )] == [
            ("cloud", str(manifest.run_uuid), "academic", "OpenAlex", "2026-12-06 08:00:00"),
            ("cloud", str(manifest.run_uuid), "storage", "Google Drive", "2026-12-06 08:00:00"),
        ]


def test_out_of_order_manifests_preserve_newer_notes(settings):
    _manifest(settings, relative=None, text="较新的精读", year=2026)
    assert sync_cloud(settings).notes == 1
    _manifest(settings, relative=None, text="过时精读", year=2025)
    result = sync_cloud(settings)
    assert (result.imported, result.skipped, result.notes) == (1, 1, 0)
    with closing(connect(settings.paths.sqlite_path)) as connection:
        paper = get_paper(connection, 1)
        assert get_latest_note(connection, 1)[0].one_sentence == "较新的精读"
        assert "较新的精读" in Path(paper.obsidian_note_path).read_text(encoding="utf-8")


def test_cloud_note_exports_in_its_saved_language(settings):
    _manifest(settings, relative=None, text="保存済みの日本語要約", language="ja")
    assert sync_cloud(settings).notes == 1
    with closing(connect(settings.paths.sqlite_path)) as connection:
        paper = get_paper(connection, 1)
        assert get_latest_note(connection, 1)[0].language == "ja"
        markdown = Path(paper.obsidian_note_path).read_text(encoding="utf-8")
        assert "## 研究課題\n\n未記入" in markdown
        assert "保存済みの日本語要約" in markdown


def test_export_error_leaves_manifest_retryable(settings):
    class BrokenVault(LocalDriveAdapter):
        def write_obsidian_note(self, paper, markdown):
            raise PermissionError("vault temporarily unavailable")

    _manifest(settings, relative=None)
    result = sync_cloud(settings, storage=BrokenVault(settings.paths))
    assert result.imported == 0 and "Could not read or import the sync manifest." in result.errors[0]
    assert result.error_info is not None and result.error_info.error_code == "CLOUD_SYNC_FAILED"
    with closing(connect(settings.paths.sqlite_path)) as connection:
        assert connection.execute("SELECT count(*) FROM cloud_sync_manifests").fetchone()[0] == 0
        assert connection.execute("SELECT count(*) FROM papers").fetchone()[0] == 0
    assert sync_cloud(settings).imported == 1


@pytest.mark.asyncio
async def test_cloud_sync_api_queues_import_and_reports_result(settings):
    _mounted_pdf(settings)
    manifest = _manifest(settings)
    app = create_app(settings)
    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test",
    ) as client:
        response = await client.post("/api/tasks/sync-cloud", json={})
        assert response.status_code == 202
        task = response.json()
        assert task["task_type"] == "sync_cloud" and task["status"] == "queued"
        for _ in range(80):
            task = (await client.get(f"/api/tasks/{task['task_id']}")).json()
            if task["status"] in {"completed", "failed"}:
                break
            await asyncio.sleep(0.025)
    assert task["status"] == "completed", task
    assert task["result"]["imported"] == 1 and task["result"]["notes"] == 1
    with closing(connect(settings.paths.sqlite_path)) as connection:
        assert connection.execute("SELECT filename FROM cloud_sync_manifests").fetchone()[0] == manifest.name
