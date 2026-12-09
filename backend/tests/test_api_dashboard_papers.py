import json
from contextlib import closing
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import httpx
import pytest
import yaml
from fastapi.testclient import TestClient

from arpdex.api.main import create_app
from arpdex.config import ModelRoute
from arpdex.db import (
    connect,
    initialize_database,
    insert_paper,
    record_llm_usage,
    save_ingestion_run,
    save_paper_note,
)
from arpdex.llm.router import LLMProvider, LLMProviderError, LLMResult, LLMRouter
from arpdex.models import IngestionRun, LLMUsage, Paper, PaperNote
from arpdex.obsidian import export_note
from arpdex.search import EmbeddingProvider, index_embeddings
from arpdex.storage import LocalDriveAdapter


class FakeSummaryProvider(LLMProvider):
    def __init__(self, *, fail: bool = False):
        self.fail = fail
        self.calls = 0

    async def generate(self, *, model, request):
        self.calls += 1
        if self.fail:
            raise LLMProviderError("Gemini upstream 503")
        payload = {
            "one_sentence": f"重生成第 {self.calls} 版：通过分层记忆提升多智能体规划准确率。",
            "research_question": "如何缓解长周期任务中的上下文遗忘？",
            "core_method": "构建分层情景记忆与语义索引检索。",
            "key_experiments": "在 WebArena 上达到 48.2% 成功率。",
            "limitations_and_insights": "检索延迟随记忆库增长略有上升。",
            "related_topics": ["分层记忆", "智能体规划"],
        }
        return LLMResult(
            text=json.dumps(payload, ensure_ascii=False),
            usage=LLMUsage(input_tokens=1200, output_tokens=320, estimated_cost_usd=0.0021),
            document_used=request.document_path is not None,
        )


class FakeSearchEmbedder(EmbeddingProvider):
    model = "fake-search-embedder"

    def embed(self, texts):
        vectors = []
        for text in texts:
            lowered = text.lower()
            if "memory" in lowered or "记忆" in lowered:
                vectors.append([1.0, 0.0])
            elif "quantization" in lowered or "推理加速" in lowered:
                vectors.append([0.0, 1.0])
            else:
                vectors.append([0.2, 0.2])
        return vectors


def test_dashboard_overview_aggregates_papers_funnel_usage_and_runs(settings):
    initialize_database(settings.paths.sqlite_path)
    pdf_file = settings.paths.gdrive_dir / "PDFs" / "2026" / "a.pdf"
    pdf_file.parent.mkdir(parents=True)
    pdf_file.write_bytes(b"%PDF-1.7\nok")
    obs_file = settings.paths.obsidian_dir / "Papers" / "2026" / "a.md"
    obs_file.parent.mkdir(parents=True)
    obs_file.write_text("# note", encoding="utf-8")

    now = datetime.now(UTC)
    with closing(connect(settings.paths.sqlite_path)) as conn, conn:
        p1 = insert_paper(
            conn,
            Paper(
                title="Summarized High",
                source="arxiv",
                score=88,
                category="llm_agents",
                summary_status="summarized",
                read_status="read",
                pdf_path=str(pdf_file),
                obsidian_note_path=str(obs_file),
            ),
        )
        insert_paper(
            conn,
            Paper(
                title="Screened Eligible",
                source="huggingface",
                score=72,
                category="llm_agents",
                summary_status="screened",
                read_status="reading",
            ),
        )
        insert_paper(
            conn,
            Paper(
                title="Pending Above Min",
                source="openalex",
                score=62,
                category="ai_engineering_systems",
                summary_status="pending",
            ),
        )
        insert_paper(
            conn,
            Paper(
                title="Failed Low",
                source="arxiv",
                score=40,
                category="nlp_reasoning_alignment",
                summary_status="failed",
                summary_error="screen: timeout",
            ),
        )
        conn.execute("UPDATE papers SET created_at = ? WHERE id = ?", ((now - timedelta(days=2)).strftime("%Y-%m-%d %H:%M:%S"), p1))
        conn.execute("UPDATE papers SET created_at = ? WHERE id = 2", ((now - timedelta(days=12)).strftime("%Y-%m-%d %H:%M:%S"),))
        conn.execute("UPDATE papers SET created_at = ? WHERE id IN (3, 4)", ((now - timedelta(days=45)).strftime("%Y-%m-%d %H:%M:%S"),))

        for i in range(12):
            save_ingestion_run(
                conn,
                IngestionRun(
                    task="daily" if i % 2 == 0 else "backfill",
                    source="arxiv",
                    status="completed",
                    started_at=now - timedelta(hours=12 - i),
                    finished_at=now - timedelta(hours=11 - i),
                    fetched_count=10 + i,
                    inserted_count=i,
                ),
            )
        conn.execute(
            "INSERT INTO paper_embeddings (paper_id, model, dims, vector, content_hash) VALUES (?, ?, 2, zeroblob(8), 'h')",
            (p1, settings.embedding_model),
        )

    record_llm_usage(
        settings.paths.sqlite_path,
        "screen",
        ModelRoute(provider="deepseek", model="deepseek-chat"),
        LLMUsage(input_tokens=500, output_tokens=100, estimated_cost_usd=0.001),
    )
    record_llm_usage(
        settings.paths.sqlite_path,
        "deep_summary",
        ModelRoute(provider="gemini", model="gemini-2.5-flash"),
        LLMUsage(input_tokens=2000, output_tokens=500, estimated_cost_usd=0.005),
    )
    with closing(connect(settings.paths.sqlite_path)) as conn, conn:
        conn.execute(
            """INSERT INTO llm_usage_logs (task, provider, model, status, input_tokens, output_tokens, estimated_cost_usd, error_type, created_at)
               VALUES ('screen', 'deepseek', 'deepseek-chat', 'error', 100, 0, 0.0, 'Timeout', ?)""",
            ((now - timedelta(days=45)).strftime("%Y-%m-%d %H:%M:%S"),),
        )

    app = create_app(settings)
    with TestClient(app) as client:
        resp = client.get("/api/dashboard/overview")
    assert resp.status_code == 200
    data = resp.json()
    assert data["total_papers"] == 4
    assert data["status_counts"] == {"pending": 1, "screened": 1, "summarized": 1, "failed": 1}
    assert data["read_status_counts"] == {"unread": 2, "reading": 1, "read": 1, "archived": 0}
    assert data["new_papers_7d"] == 1
    assert data["new_papers_30d"] == 2
    assert data["funnel"] == {
        "total": 4,
        "scored": 4,
        "passed_screening": 3,
        "deep_summary_eligible": 2,
        "summarized": 1,
        "pdf_archived": 1,
        "obsidian_exported": 1,
    }
    assert data["llm_usage"]["total"]["calls"] == 3
    assert data["llm_usage"]["total"]["error_calls"] == 1
    assert data["llm_usage"]["last_30d"]["calls"] == 2
    assert data["llm_usage"]["last_30d"]["estimated_cost_usd"] == pytest.approx(0.006)
    assert len(data["llm_usage"]["by_provider_task_total"]) == 2
    assert len(data["recent_runs"]) == 10
    assert data["recent_runs"][0]["fetched_count"] == 21
    assert data["embedding_count"] == 1


def test_papers_listing_filters_sorting_and_hybrid_search(settings):
    initialize_database(settings.paths.sqlite_path)
    embedder = FakeSearchEmbedder()
    with closing(connect(settings.paths.sqlite_path)) as conn, conn:
        p1 = insert_paper(
            conn,
            Paper(
                title="Agent Memory Architecture",
                abstract="Long-horizon memory for autonomous LLM agents.",
                published_date=date(2026, 5, 10),
                score=92,
                category="llm_agents",
                read_status="reading",
                summary_status="summarized",
                citation_count=40,
                hf_upvotes=55,
                source="arxiv",
                tags=["memory", "agents"],
            ),
        )
        save_paper_note(conn, p1, PaperNote(source_version="deep-pdf", one_sentence="长程记忆架构显著提升任务成功率。"))
        insert_paper(
            conn,
            Paper(
                title="Fast KV Quantization",
                abstract="4-bit quantization for inference acceleration.",
                published_date=date(2025, 8, 1),
                score=81,
                category="ai_engineering_systems",
                read_status="unread",
                summary_status="screened",
                citation_count=120,
                hf_upvotes=12,
                source="openalex",
                tags=["quantization"],
            ),
        )
        insert_paper(
            conn,
            Paper(
                title="Episodic Recall Benchmark",
                abstract="Evaluating recall in interactive environments.",
                published_date=date(2026, 2, 1),
                score=70,
                category="llm_agents",
                read_status="unread",
                summary_status="pending",
                citation_count=5,
                hf_upvotes=80,
                source="huggingface",
                tags=["memory"],
            ),
        )
        insert_paper(
            conn,
            Paper(
                title="Unscored Draft",
                published_date=date(2024, 3, 15),
                score=None,
                category="nlp_reasoning_alignment",
                source="arxiv",
            ),
        )
        index_embeddings(conn, embedder, limit=10)

    app = create_app(settings, embedder_factory=lambda *_: embedder)
    with TestClient(app) as client:
        page1 = client.get("/api/papers", params={"page": 1, "page_size": 2, "sort_by": "score", "sort_order": "desc"})
        assert page1.status_code == 200
        body = page1.json()
        assert body["total"] == 4
        assert body["total_pages"] == 2
        assert [item["title"] for item in body["items"]] == ["Agent Memory Architecture", "Fast KV Quantization"]
        assert body["items"][0]["one_sentence"] == "长程记忆架构显著提升任务成功率。"
        assert body["available_years"] == [2026, 2025, 2024]
        assert body["available_sources"] == ["arxiv", "huggingface", "openalex"]

        page2 = client.get("/api/papers", params={"page": 2, "page_size": 2, "sort_by": "score", "sort_order": "desc"})
        assert [item["title"] for item in page2.json()["items"]] == ["Episodic Recall Benchmark", "Unscored Draft"]

        filtered = client.get(
            "/api/papers",
            params={"category": "llm_agents", "year": 2026, "min_score": 75, "read_status": "reading", "source": "arxiv"},
        )
        assert filtered.status_code == 200
        assert [item["id"] for item in filtered.json()["items"]] == [p1]

        by_upvotes = client.get("/api/papers", params={"sort_by": "hf_upvotes", "sort_order": "desc"})
        assert by_upvotes.json()["items"][0]["title"] == "Episodic Recall Benchmark"

        by_citations = client.get("/api/papers", params={"sort_by": "citation_count", "sort_order": "desc"})
        assert by_citations.json()["items"][0]["title"] == "Fast KV Quantization"

        searched = client.get("/api/papers", params={"q": "memory"})
        assert searched.status_code == 200
        assert [item["title"] for item in searched.json()["items"]][:2] == [
            "Agent Memory Architecture",
            "Episodic Recall Benchmark",
        ]

    fallback_app = create_app(settings, embedder_factory=lambda *_: None)
    with TestClient(fallback_app) as client:
        fts_only = client.get("/api/papers", params={"q": "Quantization"})
        assert fts_only.status_code == 200
        assert [item["title"] for item in fts_only.json()["items"]] == ["Fast KV Quantization"]


def test_paper_detail_patch_and_obsidian_sync(settings):
    initialize_database(settings.paths.sqlite_path)
    storage = LocalDriveAdapter(settings.paths)
    paper = Paper(
        title="Tool-Use Memory Agents",
        abstract="Memory and tool calling study.",
        published_date=date(2026, 4, 12),
        arxiv_id="2604.12345v1",
        score=78,
        category="llm_agents",
        tags=["Agents"],
        source="arxiv",
    )
    note = PaperNote(source_version="deep-abstract", one_sentence="工具与记忆协同。", related_topics=["Agents"])
    note_path = export_note(storage, paper, note)

    with closing(connect(settings.paths.sqlite_path)) as conn, conn:
        paper.obsidian_note_path = str(note_path)
        pid = insert_paper(conn, paper)
        save_paper_note(conn, pid, note)

    app = create_app(settings, embedder_factory=lambda *_: None)
    with TestClient(app) as client:
        missing = client.get("/api/papers/999")
        assert missing.status_code == 404

        detail = client.get(f"/api/papers/{pid}")
        assert detail.status_code == 200
        assert detail.json()["obsidian_exists"] is True
        assert detail.json()["pdf_exists"] is False
        assert detail.json()["note"]["one_sentence"] == "工具与记忆协同。"

        patched = client.patch(
            f"/api/papers/{pid}",
            json={"read_status": "reading", "tags": ["Agents", "分层规划"], "score": 90, "sync_obsidian": True},
        )
        assert patched.status_code == 200
        assert patched.json()["obsidian_synced"] is True
        assert patched.json()["paper"]["read_status"] == "reading"
        assert patched.json()["paper"]["score"] == 90

        md_text = Path(note_path).read_text(encoding="utf-8")
        header = yaml.safe_load(md_text.split("---\n", 2)[1])
        assert header["read_status"] == "reading"
        assert header["score"] == 90
        assert header["tags"] == ["Agents", "分层规划"]

        fts_hit = client.get("/api/papers", params={"q": "分层规划"})
        assert [item["id"] for item in fts_hit.json()["items"]] == [pid]

        patched_no_sync = client.patch(
            f"/api/papers/{pid}",
            json={"read_status": "read", "sync_obsidian": False},
        )
        assert patched_no_sync.status_code == 200
        assert patched_no_sync.json()["obsidian_synced"] is False
        header_after = yaml.safe_load(Path(note_path).read_text(encoding="utf-8").split("---\n", 2)[1])
        assert header_after["read_status"] == "reading"


def test_paper_resummarize_replaces_note_and_preserves_on_failure(settings):
    initialize_database(settings.paths.sqlite_path)
    storage = LocalDriveAdapter(settings.paths)
    temp_pdf = settings.paths.sqlite_path.parent / "src.pdf"
    temp_pdf.parent.mkdir(parents=True, exist_ok=True)
    temp_pdf.write_bytes(b"%PDF-1.7\nbody")

    paper = Paper(
        title="Resummarize Me",
        abstract="Original abstract.",
        published_date=date(2026, 6, 1),
        arxiv_id="2606.00011",
        score=85,
        category="llm_agents",
        summary_status="summarized",
        source="arxiv",
    )
    archived_pdf = storage.archive_pdf(temp_pdf, paper)
    paper.pdf_path = str(archived_pdf)
    old_note = PaperNote(source_version="deep-abstract", one_sentence="旧版摘要结论", related_topics=["旧主题"])
    obs_path = export_note(storage, paper, old_note)
    paper.obsidian_note_path = str(obs_path)

    with closing(connect(settings.paths.sqlite_path)) as conn, conn:
        pid = insert_paper(conn, paper)
        save_paper_note(conn, pid, old_note)

    good_provider = FakeSummaryProvider()
    app = create_app(
        settings,
        sync_http_factory=lambda: httpx.Client(transport=httpx.MockTransport(lambda _: pytest.fail("no network"))),
        async_http_factory=lambda: httpx.AsyncClient(transport=httpx.MockTransport(lambda _: pytest.fail("no network"))),
        router_factory=lambda s, _: LLMRouter(s, {"gemini": good_provider}),
    )
    with TestClient(app) as client:
        res = client.post(f"/api/papers/{pid}/resummarize")
    assert res.status_code == 200
    body = res.json()
    assert body["note"]["source_version"] == "deep-pdf"
    assert "重生成第 1 版" in body["note"]["one_sentence"]
    assert "重生成第 1 版" in Path(obs_path).read_text(encoding="utf-8")

    with closing(connect(settings.paths.sqlite_path)) as conn:
        notes = conn.execute("SELECT source_version FROM paper_notes WHERE paper_id = ?", (pid,)).fetchall()
        assert [row[0] for row in notes] == ["deep-pdf"]
        assert conn.execute("SELECT count(*) FROM llm_usage_logs WHERE task = 'deep_summary'").fetchone()[0] == 1

    bad_provider = FakeSummaryProvider(fail=True)
    failing_app = create_app(
        settings,
        sync_http_factory=lambda: httpx.Client(transport=httpx.MockTransport(lambda _: pytest.fail("no network"))),
        async_http_factory=lambda: httpx.AsyncClient(transport=httpx.MockTransport(lambda _: pytest.fail("no network"))),
        router_factory=lambda s, _: LLMRouter(s, {"gemini": bad_provider}),
    )
    with TestClient(failing_app) as client:
        err = client.post(f"/api/papers/{pid}/resummarize")
        assert err.status_code == 502
        after = client.get(f"/api/papers/{pid}")
        assert after.json()["paper"]["summary_status"] == "summarized"
        assert "重生成第 1 版" in after.json()["note"]["one_sentence"]


def test_pdf_streaming_security_and_cors(project_root, settings):
    initialize_database(settings.paths.sqlite_path)
    valid_pdf = settings.paths.gdrive_dir / "PDFs" / "2026" / "llm_agents" / "paper.pdf"
    valid_pdf.parent.mkdir(parents=True)
    valid_pdf.write_bytes(b"%PDF-1.7\nstream")

    outside_pdf = project_root / "outside_secret.pdf"
    outside_pdf.write_bytes(b"%PDF-1.7\nsecret")
    traversal_path = settings.paths.gdrive_dir / "PDFs" / ".." / ".." / "outside_secret.pdf"

    with closing(connect(settings.paths.sqlite_path)) as conn, conn:
        ok_id = insert_paper(conn, Paper(title="Safe PDF", source="arxiv", pdf_path=str(valid_pdf)))
        outside_id = insert_paper(conn, Paper(title="Outside PDF", source="arxiv", pdf_path=str(outside_pdf)))
        traversal_id = insert_paper(conn, Paper(title="Traversal PDF", source="arxiv", pdf_path=str(traversal_path)))
        missing_id = insert_paper(conn, Paper(title="Missing PDF", source="arxiv", pdf_path=str(valid_pdf.parent / "missing.pdf")))

    app = create_app(settings)
    with TestClient(app) as client:
        ok = client.get(f"/api/papers/{ok_id}/pdf")
        assert ok.status_code == 200
        assert ok.headers["content-type"] == "application/pdf"
        assert ok.headers["content-disposition"].startswith("inline")
        assert ok.content == b"%PDF-1.7\nstream"

        dl = client.get(f"/api/papers/{ok_id}/pdf", params={"download": "true"})
        assert dl.status_code == 200
        assert dl.headers["content-disposition"].startswith("attachment")

        assert client.get(f"/api/papers/{outside_id}/pdf").status_code == 403
        assert client.get(f"/api/papers/{traversal_id}/pdf").status_code == 403
        assert client.get(f"/api/papers/{missing_id}/pdf").status_code == 404

        preflight = client.options(
            "/api/papers/1",
            headers={
                "Origin": "http://localhost:5173",
                "Access-Control-Request-Method": "PATCH",
            },
        )
        assert preflight.status_code == 200
        assert preflight.headers["access-control-allow-origin"] == "http://localhost:5173"
        allowed_methods = preflight.headers["access-control-allow-methods"]
        for method in ("GET", "POST", "PATCH", "DELETE"):
            assert method in allowed_methods

        denied = client.options(
            "/api/papers/1",
            headers={
                "Origin": "https://evil.example",
                "Access-Control-Request-Method": "DELETE",
            },
        )
        assert "access-control-allow-origin" not in denied.headers
