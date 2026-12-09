import asyncio
from contextlib import closing
from datetime import date
from pathlib import Path
from threading import Event

import httpx
import pytest

from arpdex import cli, config
from arpdex.api.main import create_app
from arpdex.db import connect, get_paper, initialize_database, insert_paper
from arpdex.fetchers.http import RateLimit
from arpdex.models import Paper
from arpdex.pipelines.venues import SUPPORTED_VENUE_SOURCES, VenueSyncOptions, VenueSyncPipeline
from test_venue_fetchers import YEAR, venue_fixture


@pytest.fixture(autouse=True)
def no_rate_limit_wait(monkeypatch):
    monkeypatch.setattr(RateLimit, "wait", lambda self: None)


def test_venue_sync_dry_run_combines_all_sources_without_writes(settings):
    choices = VenueSyncOptions(list(SUPPORTED_VENUE_SOURCES), YEAR, limit_per_source=1, dry_run=True)
    with httpx.Client(transport=httpx.MockTransport(venue_fixture)) as client:
        result = VenueSyncPipeline(settings, client).run(choices, today=date(2025, 12, 1))
    assert result.audit.status == "completed" and result.audit.fetched_count == 4
    assert result.source_counts == dict.fromkeys(SUPPORTED_VENUE_SOURCES, 1)
    assert result.candidate_duplicates == 3 and result.run_id is None
    paper, = result.papers
    assert paper.score >= 15 and paper.category in settings.topics
    assert not settings.paths.sqlite_path.exists()
    assert not settings.paths.gdrive_dir.exists() and not settings.paths.obsidian_dir.exists()


def test_venue_sync_cli_dry_run_accepts_source_subset(project_root, settings, monkeypatch, capsys):
    monkeypatch.setattr(config, "PROJECT_ROOT", project_root)
    with httpx.Client(transport=httpx.MockTransport(venue_fixture)) as client:
        result = cli.main(["sync-venues", "--sources", "acl_anthology, openreview", "--year", str(YEAR),
                           "--limit", "1", "--dry-run"], client=client)
    output = capsys.readouterr()
    assert result == 0 and "acl_anthology=1  openreview=1" in output.out
    assert "Agent Research" in output.out and not settings.paths.sqlite_path.exists()


@pytest.mark.parametrize("notes_enabled", [True, False])
def test_venue_sync_merges_local_doi_and_title_and_isolates_failed_source(settings, notes_enabled):
    settings.integrations.obsidian_enabled = notes_enabled
    settings.integrations.drive_enabled = False
    path = settings.paths.sqlite_path
    initialize_database(path)
    with closing(connect(path)) as connection, connection:
        arxiv = insert_paper(connection, Paper(
            title="Original arXiv preprint title", source="arxiv", doi="10.1000/shared",
            arxiv_id="2501.12345", read_status="read", score=82,
        ))
        openalex = insert_paper(connection, Paper(
            title="Agent planning without a DOI!", source="openalex", openalex_id="W1234", score=70,
        ))
    downloaded = []

    def respond(request):
        if request.url.host == "proceedings.mlr.press":
            return httpx.Response(403)
        if request.url.path == "/pdf" or request.url.path.endswith(".pdf"):
            downloaded.append(str(request.url))
            return httpx.Response(200, content=b"%PDF-1.7\nexample")
        return venue_fixture(request)

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        selected = VenueSyncOptions(list(SUPPORTED_VENUE_SOURCES), YEAR, limit_per_source=2)
        pipeline = VenueSyncPipeline(settings, client)
        first = pipeline.run(selected)
        second = pipeline.run(selected)
    assert first.audit.status == "partial" and first.failed_sources == ["pmlr"]
    assert first.source_counts == {"openreview": 1, "acl_anthology": 2, "pmlr": 0, "cvf": 1}
    assert first.candidate_duplicates == 2 and first.audit.inserted_count == 0 and first.audit.duplicate_count == 2
    assert first.audit.pdf_download_count == len(downloaded) == 2 and second.audit.pdf_download_count == 0
    assert first.notes == (2 if notes_enabled else 0) and second.notes == 0
    with closing(connect(path)) as connection:
        assert connection.execute("SELECT count(*) FROM papers").fetchone()[0] == 2
        a, b = get_paper(connection, arxiv), get_paper(connection, openalex)
        assert (a.source, a.read_status, a.venue, a.score) == ("arxiv", "read", "ICLR", 82)
        assert (b.source, b.venue, b.openalex_id) == ("openalex", "ACL", "w1234")
        for paper in (a, b):
            assert Path(paper.pdf_path).is_file() and paper.summary_status == "pending"
            if notes_enabled:
                assert Path(paper.obsidian_note_path).is_file()
            else:
                assert paper.obsidian_note_path is None
        assert connection.execute("SELECT task FROM ingestion_runs WHERE id = ?", (first.run_id,)).fetchone()[0] == "venue_sync"
        logged_sources = {row[0] for row in connection.execute(
            "SELECT DISTINCT source FROM external_api_logs WHERE category = 'academic'"
        )}
        assert logged_sources == set(SUPPORTED_VENUE_SOURCES)
        assert [tuple(row) for row in connection.execute("""
            SELECT source, operation, status_code FROM external_api_logs WHERE category = 'storage' ORDER BY id
        """)] == [("PDF Fetch", "download_pdf", 200)] * len(downloaded)


def test_venue_sync_all_sources_fail_and_records_audit(settings):
    selected = VenueSyncOptions(["openreview", "pmlr"], YEAR, limit_per_source=1)
    with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(403))) as client:
        result = VenueSyncPipeline(settings, client).run(selected)
    assert result.audit.status == "failed" and result.failed_sources == selected.sources
    with closing(connect(settings.paths.sqlite_path)) as connection:
        assert tuple(connection.execute(
            "SELECT task, status, fetched_count FROM ingestion_runs WHERE id = ?", (result.run_id,)
        ).fetchone()) == ("venue_sync", "failed", 0)
        assert connection.execute("SELECT count(*) FROM papers").fetchone()[0] == 0


@pytest.mark.asyncio
async def test_venue_sync_api_queues_task_checks_inputs_and_prevents_concurrent_writes(settings):
    started_fetch = Event()
    release_fetch = Event()

    def respond(request):
        started_fetch.set()
        assert release_fetch.wait(5), "test did not release the first sync"
        return venue_fixture(request)

    app = create_app(settings, sync_http_factory=lambda: httpx.Client(transport=httpx.MockTransport(respond)))
    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test",
    ) as client:
        endpoint = "/api/tasks/sync-venues"
        capabilities = (await client.get("/api/capabilities")).json()
        assert capabilities["supported_venue_sources"] == list(SUPPORTED_VENUE_SOURCES)
        for invalid in ({"sources": []}, {"sources": ["missing"]}, {"year": 0}, {"limit_per_source": 201}):
            assert (await client.post(endpoint, json=invalid)).status_code == 422
        payload = {"sources": ["openreview"], "year": YEAR, "limit_per_source": 1}
        response = await client.post(endpoint, json=payload)
        try:
            assert response.status_code == 202
            assert await asyncio.to_thread(started_fetch.wait, 4)
            assert (await client.post(endpoint, json=payload)).status_code == 409
        finally:
            release_fetch.set()
        job = response.json()
        assert job["task_type"] == "venue_sync" and job["params"] == payload | {"dry_run": False}
        for _ in range(100):
            job = (await client.get(f"/api/tasks/{job['task_id']}")).json()
            if job["status"] not in {"queued", "running"}:
                break
            await asyncio.sleep(0.025)
        assert job["status"] == "completed", job
        assert job["result"]["source_counts"] == {"openreview": 1}
        assert job["result"]["inserted_count"] == 1 and job["result"]["preview"][0]["venue"] == "ICLR"


@pytest.mark.asyncio
async def test_venue_sync_showcase_denies_task_before_processing(settings):
    settings.edition = "showcase"
    app = create_app(settings, sync_http_factory=lambda: pytest.fail("request should have been rejected"))
    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test",
    ) as client:
        capabilities = (await client.get("/api/capabilities")).json()
        assert capabilities["supported_venue_sources"] == list(SUPPORTED_VENUE_SOURCES)
        assert not capabilities["features"]["tasks"]
        for dry_run in (False, True):
            response = await client.post("/api/tasks/sync-venues", json={"dry_run": dry_run})
            assert response.status_code == 403
    assert not settings.paths.sqlite_path.exists()
