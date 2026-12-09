from contextlib import closing

import httpx
import pytest
import yaml
from fastapi import HTTPException

from arpdex.api.main import create_app
from arpdex.api.routes.papers import stream_paper_pdf
from arpdex.config import load_settings
from arpdex.db import connect, initialize_database, insert_paper
from arpdex.models import Paper


@pytest.mark.asyncio
async def test_showcase_blocks_operations_and_redacts_paths(project_root):
    settings = load_settings(project_root, environ={"APP_EDITION": "showcase", "OPENAI_API_KEY": "mock-private-key"})
    sqlite = settings.paths.sqlite_path
    initialize_database(sqlite)
    pdf = settings.paths.gdrive_dir / "private-filename.pdf"
    pdf.parent.mkdir()
    pdf.write_bytes(b"%PDF-1.7\npublic paper")
    note = project_root / "private-note.md"
    note.write_text("Private note", encoding="utf-8")
    with closing(connect(sqlite)) as connection, connection:
        valid_id = insert_paper(connection, Paper(
            title="Public paper", source="arxiv", obsidian_note_path=str(note),
            pdf_path=str(pdf), summary_error=f"Cannot export to {project_root}",
            pdf_url="https://papers.example/pdf?id=123", source_url="https://papers.example/abstract#paper",
        ))
        invalid_id = insert_paper(connection, Paper(
            title="Unavailable paper", source="arxiv", pdf_path=str(project_root / "outside.pdf"),
            pdf_url="http://papers.example/old", source_url="https://example.test@papers.example/hidden",
        ))
        connection.execute("""
            INSERT INTO llm_usage_logs (task, provider, model, status, estimated_cost_usd)
            VALUES ('screen', 'private-provider-name', 'private-model-name', 'ok', 1.1)
        """)
    before_db = sqlite.read_bytes()
    before_topics = settings.config_path.read_bytes()

    def forbidden(*_args):
        pytest.fail("showcase attempted to use a model or storage adapter")

    app = create_app(settings, router_factory=forbidden, storage_factory=forbidden)
    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test",
    ) as client:
        capabilities = (await client.get("/api/capabilities")).json()
        assert capabilities["edition"] == "showcase" and capabilities["read_only"]
        assert capabilities["available_providers"] == []
        assert capabilities["features"] == dict.fromkeys([
            "tasks", "settings", "edit_paper", "resummarize", "generate_report", "api_logs", "obsidian_export",
        ], False)
        for method, path in [
            ("GET", "/api/config"), ("PATCH", "/api/config/"), ("PATCH", "/api/config/topics"),
            ("GET", "/api/tasks"), ("GET", "/api/tasks/any-id"), ("GET", "/api/tasks/unknown/descendant"),
            *[("POST", f"/api/tasks/{name}") for name in (
                "daily", "backfill", "summarize", "index-embeddings", "sync-cloud", "future-task",
            )],
            ("PATCH", f"/api/papers/{valid_id}"), ("POST", f"/api/papers/{valid_id}/resummarize"),
            ("GET", f"/api/papers/{valid_id}/pdf?download=true"),
            ("GET", f"/api/papers/{invalid_id}/pdf"), ("GET", "/api/papers/non-integer/pdf/"),
            ("HEAD", f"/api/papers/{valid_id}/pdf"),
            ("POST", "/api/trends/report"), ("GET", "/api/dashboard/api-logs?period=invalid"),
        ]:
            response = await client.request(method, path, content="{malformed-json")
            assert response.status_code == 403, (method, path, response.text)
            if method != "HEAD":
                assert response.json() == {
                    "detail": "showcase mode is read-only", "error_code": "SHOWCASE_READ_ONLY", "error_params": {},
                }

        for path in ("/api/health", "/api/config/topics", "/api/trends/metrics"):
            assert (await client.get(path)).status_code == 200
        overview = (await client.get("/api/dashboard/overview")).json()
        assert overview["budget"] is None and overview["recent_runs"] == []
        assert overview["llm_usage"]["total"]["calls"] == 0

        papers = {item["id"]: item for item in (await client.get("/api/papers")).json()["items"]}
        detail = (await client.get(f"/api/papers/{valid_id}")).json()
        for item in (*papers.values(), detail):
            assert item["pdf_exists"] is item["obsidian_exists"] is False
        for item in (*papers.values(), detail["paper"]):
            assert item["obsidian_note_path"] is item["pdf_path"] is item["summary_error"] is None
        for item in (papers[valid_id], detail["paper"]):
            assert item["pdf_url"] == "https://papers.example/pdf?id=123"
            assert item["source_url"] == "https://papers.example/abstract#paper"
        other = (await client.get(f"/api/papers/{invalid_id}")).json()["paper"]
        for item in (papers[invalid_id], other):
            assert item["pdf_url"] is item["source_url"] is None
    assert sqlite.read_bytes() == before_db
    assert settings.config_path.read_bytes() == before_topics


def test_showcase_pdf_route_rejects_before_opening_database(project_root):
    settings = load_settings(project_root, environ={"APP_EDITION": "showcase"})
    state = create_app(settings).state.intel
    with pytest.raises(HTTPException) as error:
        stream_paper_pdf(1, state=state)
    assert error.value.status_code == 403
    assert not settings.paths.sqlite_path.exists()


@pytest.mark.parametrize("edition", ["private", "opensource"])
@pytest.mark.asyncio
async def test_local_editions_serve_pdf_inline_and_as_attachment(project_root, edition):
    settings = load_settings(project_root, environ={"APP_EDITION": edition})
    pdf = settings.paths.gdrive_dir / "local-paper.pdf"
    pdf.parent.mkdir()
    pdf.write_bytes(b"%PDF-1.7\nlocal paper")
    app = create_app(settings)
    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test",
    ) as client:
        with closing(connect(settings.paths.sqlite_path)) as connection, connection:
            paper_id = insert_paper(connection, Paper(title="Local paper", source="arxiv", pdf_path=str(pdf)))
        detail = await client.get(f"/api/papers/{paper_id}")
        assert detail.json()["pdf_exists"] is True
        for query, disposition in (("", "inline"), ("?download=true", "attachment")):
            response = await client.get(f"/api/papers/{paper_id}/pdf{query}")
            assert response.status_code == 200
            assert response.headers["content-type"] == "application/pdf"
            assert response.headers["content-disposition"] == f'{disposition}; filename="{pdf.name}"'
            assert response.content == pdf.read_bytes()


@pytest.mark.asyncio
async def test_config_and_capabilities_expose_safe_settings_and_patch_only_requested_fields(project_root):
    settings = load_settings(project_root, environ={
        "APP_EDITION": "opensource", "OBSIDIAN_ENABLED": "false", "DRIVE_ENABLED": "false",
        "DAILY_MAX_SUMMARIES": "7", "GEMINI_API_KEY": "fixture-only-value",
    })
    app = create_app(settings)
    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test",
    ) as client:
        capabilities = (await client.get("/api/capabilities")).json()
        assert capabilities["edition"] == "opensource" and not capabilities["read_only"]
        assert capabilities["available_providers"] == ["gemini", "ollama"]
        assert capabilities["features"]["api_logs"] and not capabilities["features"]["obsidian_export"]
        response = await client.get("/api/config")
        assert response.status_code == 200 and "fixture-only-value" not in response.text
        config = response.json()
        assert config["available_providers"] == capabilities["available_providers"]
        assert config["screening"]["daily_max_summaries"] == 7
        assert config["integrations"] == {"obsidian_enabled": False, "drive_enabled": False}
        assert config["budget"]["daily_usd_limit"] == 2

        endpoint = "/api/config/topics"
        response = await client.patch(endpoint, json={
            "screening": {"daily_max_summaries": None},
            "budget": {"daily_usd_limit": 1.5, "max_calls_per_run": 0, "unpriced_policy": "block_when_budget_enabled"},
        })
        assert response.status_code == 200, response.text
        updated = response.json()
        assert updated["screening"] == {"min_score": 60, "deep_summary_min_score": 70, "daily_max_summaries": None}
        assert updated["budget"]["daily_usd_limit"] == 1.5
        assert updated["budget"]["max_calls_per_run"] == 0
        assert updated["budget"]["unpriced_policy"] == "block_when_budget_enabled"
        response = await client.patch(endpoint, json={"budget": {"daily_usd_limit": None}})
        assert response.status_code == 200 and response.json()["budget"]["daily_usd_limit"] is None
        assert response.json()["budget"]["max_calls_per_run"] == 0
        response = await client.patch(endpoint, json={"budget": {"max_calls_per_run": None}})
        assert response.status_code == 200 and response.json()["budget"]["max_calls_per_run"] is None
        assert (await client.patch(endpoint, json={"budget": {"daily_usd_limit": 0}})).status_code == 422
        assert (await client.patch(endpoint, json={"budget": {"unpriced_policy": "unknown"}})).status_code == 422
        assert (await client.patch(endpoint, json={"screening": {"min_score": None}})).status_code == 422
        assert (await client.patch(endpoint, json={"budget": {}})).status_code == 422

    saved = yaml.safe_load(settings.config_path.read_text(encoding="utf-8"))
    assert saved["screening"]["daily_max_summaries"] is None
    assert saved["budget"]["daily_usd_limit"] is None
    assert saved["budget"]["max_calls_per_run"] is None
    assert saved["budget"]["unpriced_policy"] == "block_when_budget_enabled"
