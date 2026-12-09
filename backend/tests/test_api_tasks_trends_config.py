import json
import threading
import time
from contextlib import closing
from datetime import UTC, date, datetime, timedelta
from email.utils import format_datetime
from pathlib import Path

import httpx
import pytest
import yaml
from fastapi.testclient import TestClient

from arpdex.api.main import create_app
from arpdex.config import PROJECT_ROOT, load_settings
from arpdex.db import connect, initialize_database, insert_paper, save_paper_note
from arpdex.llm.router import LLMProvider, LLMResult, LLMRouter
from arpdex.models import LLMUsage, Paper, PaperNote
from arpdex.search import EmbeddingProvider, EmbeddingUnavailable
from arpdex.storage import LocalDriveAdapter


class FakeTrendAndDailyProvider(LLMProvider):
    async def generate(self, *, model, request):
        if "趋势指标" in request.prompt or "学术趋势" in request.prompt:
            payload = {
                "title": "AI 学术情报周报（测试期）",
                "executive_summary": "本周智能体记忆与推理加速成为核心焦点，高分论文集中于多智能体规划与量化部署。",
                "topic_highlights": [
                    {
                        "topic_key": "llm_agents",
                        "topic_name": "LLM 与 AI Agents",
                        "trend": "持续升温，聚焦长程记忆与工具编排。",
                        "key_takeaways": ["分层记忆显著减少工具调用失败", "多智能体协作强调确定性状态恢复"],
                    }
                ],
                "hot_keywords_analysis": "记忆机制与推理加速标签频次领跑，近期上升势头明显。",
                "featured_papers": [
                    {"title": "Agentic Memory Benchmark", "arxiv_id": "2612.00001", "reason": "在长周期基准取得领先表现。"}
                ],
                "outlook_and_actions": "建议下周优先精读多智能体状态恢复与 KV 量化相关论文。",
            }
            return LLMResult(
                text=json.dumps(payload, ensure_ascii=False),
                usage=LLMUsage(input_tokens=1800, output_tokens=640, estimated_cost_usd=0.0042),
            )
        if model == "deepseek-chat":
            return LLMResult(
                text=json.dumps({"score": 82, "category": "llm_agents", "tags": ["LLM", "Agents", "Planning"]}, ensure_ascii=False),
                usage=LLMUsage(input_tokens=300, output_tokens=60, estimated_cost_usd=0.0002),
            )
        return LLMResult(
            text=json.dumps(
                {
                    "one_sentence": "验证自动化每日精读流程。",
                    "research_question": "如何提升每日筛选与精读自动化程度？",
                    "core_method": "结合结构化打分与全文精读。",
                    "key_experiments": "摘要未给出对比基线。",
                    "limitations_and_insights": "需进一步扩充数据集验证。",
                    "related_topics": ["Agents", "自动化精读"],
                },
                ensure_ascii=False,
            ),
            usage=LLMUsage(input_tokens=900, output_tokens=280, estimated_cost_usd=0.0015),
        )


class FakeTaskEmbedder(EmbeddingProvider):
    model = "fake-task-embedder"

    def embed(self, texts):
        return [[1.0, 0.0] for _ in texts]


def _poll_task(client: TestClient, task_id: str, timeout: float = 5.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        res = client.get(f"/api/tasks/{task_id}")
        assert res.status_code == 200
        body = res.json()
        if body["status"] in {"completed", "failed"}:
            return body
        time.sleep(0.02)
    raise AssertionError(f"Task {task_id} did not finish within {timeout}s")


def _openalex_response(year: int) -> dict:
    return {
        "results": [
            {
                "id": f"https://openalex.org/W{year}01",
                "title": f"LLM Agents Planning Study {year}",
                "publication_date": f"{year}-06-15",
                "cited_by_count": 48,
                "doi": f"https://doi.org/10.1000/test.{year}",
                "primary_location": {
                    "source": {"display_name": "NeurIPS"},
                    "pdf_url": None,
                },
                "authorships": [{"author": {"display_name": "Ada Lovelace"}}],
                "abstract_inverted_index": {"LLM": [0], "agents": [1], "planning": [2], "memory": [3]},
            }
        ]
    }


def _arxiv_rss() -> str:
    published = format_datetime(datetime.now(UTC))
    return (
        '<rss version="2.0"><channel><item>'
        "<link>https://arxiv.org/abs/2612.00777v1</link>"
        "<title>Daily Agentic Harness</title>"
        "<description>Agent planning and tool calling abstract.</description>"
        f"<pubDate>{published}</pubDate>"
        "</item></channel></rss>"
    )


def test_tasks_lifecycle_and_conflict_protection(settings, monkeypatch):
    settings.default_language = "en"
    monkeypatch.setattr("arpdex.fetchers.http.RateLimit.wait", lambda _: None)

    gate = threading.Event()
    gate_armed = False
    entered_gate = threading.Event()

    def respond(req):
        nonlocal gate_armed
        if req.url.host == "api.openalex.org":
            if gate_armed:
                entered_gate.set()
                gate.wait(timeout=5.0)
            year = date.today().year
            return httpx.Response(200, json=_openalex_response(year))
        if req.url.host == "rss.arxiv.org":
            return httpx.Response(200, text=_arxiv_rss())
        if req.url.host == "huggingface.co":
            return httpx.Response(200, json=[])
        return httpx.Response(404)

    provider = FakeTrendAndDailyProvider()
    app = create_app(
        settings,
        sync_http_factory=lambda: httpx.Client(transport=httpx.MockTransport(respond)),
        async_http_factory=lambda: httpx.AsyncClient(transport=httpx.MockTransport(respond)),
        router_factory=lambda s, _: LLMRouter(s, {"deepseek": provider, "gemini": provider}),
        embedder_factory=lambda *_: FakeTaskEmbedder(),
    )

    with TestClient(app) as client:
        dry = client.post(
            "/api/tasks/backfill",
            json={"years": 1, "target": 2, "topic": "llm_agents", "dry_run": True, "skip_s2": True},
        )
        assert dry.status_code == 202
        dry_done = _poll_task(client, dry.json()["task_id"])
        assert dry_done["status"] == "completed"
        assert dry_done["result"]["selected_count"] >= 1
        assert len(dry_done["result"]["preview"]) >= 1

        daily_dry = client.post("/api/tasks/daily", json={"days": 1, "dry_run": True})
        assert daily_dry.status_code == 202
        daily_dry_done = _poll_task(client, daily_dry.json()["task_id"])
        assert daily_dry_done["status"] == "completed"
        assert daily_dry_done["result"]["arxiv_count"] == 1
        assert all(message.isascii() for message in daily_dry_done["logs"])

        daily_real = client.post("/api/tasks/daily", json={"days": 1, "dry_run": False})
        assert daily_real.status_code == 202
        daily_real_done = _poll_task(client, daily_real.json()["task_id"])
        assert daily_real_done["status"] == "completed"
        assert daily_real_done["result"]["inserted"] == 1
        assert daily_real_done["result"]["summarized"] == 1

        with closing(connect(settings.paths.sqlite_path)) as conn, conn:
            insert_paper(
                conn,
                Paper(title="Pending Summary Paper", abstract="Needs summary.", score=84, source="openalex"),
            )
        sum_task = client.post("/api/tasks/summarize", json={"limit": 5, "retry_failed": False})
        assert sum_task.status_code == 202
        sum_done = _poll_task(client, sum_task.json()["task_id"])
        assert sum_done["status"] == "completed"
        assert sum_done["result"]["summarized"] == 1

        idx = client.post("/api/tasks/index-embeddings", json={"limit": 10})
        assert idx.status_code == 202
        idx_done = _poll_task(client, idx.json()["task_id"])
        assert idx_done["status"] == "completed"
        assert idx_done["result"]["indexed_count"] == 2

        gate_armed = True
        write_bf = client.post(
            "/api/tasks/backfill",
            json={"years": 1, "target": 2, "topic": "llm_agents", "dry_run": False, "skip_s2": True},
        )
        assert write_bf.status_code == 202
        assert entered_gate.wait(timeout=3.0)

        conflict = client.post(
            "/api/tasks/backfill",
            json={"years": 1, "target": 2, "topic": "llm_agents", "dry_run": False, "skip_s2": True},
        )
        assert conflict.status_code == 409
        assert isinstance(conflict.json()["detail"], str) and conflict.json()["detail"].isascii()
        assert conflict.json()["error_code"] == "TASK_CONFLICT"
        assert conflict.json()["error_params"] == {
            "task_type": "backfill", "active_task_id": write_bf.json()["task_id"],
        }

        dry_while_busy = client.post(
            "/api/tasks/backfill",
            json={"years": 1, "target": 1, "topic": "llm_agents", "dry_run": True, "skip_s2": True},
        )
        assert dry_while_busy.status_code == 202

        gate.set()
        write_done = _poll_task(client, write_bf.json()["task_id"])
        assert write_done["status"] == "completed"
        _poll_task(client, dry_while_busy.json()["task_id"])

        overview = client.get("/api/tasks")
        assert overview.status_code == 200
        assert len(overview.json()["tasks"]) >= 5
        assert len(overview.json()["ingestion_runs"]) >= 2

    unavailable_app = create_app(
        settings,
        embedder_factory=lambda *_: (_ for _ in ()).throw(EmbeddingUnavailable("torch missing")),
    )
    with TestClient(unavailable_app) as client:
        bad_idx = client.post("/api/tasks/index-embeddings", json={"limit": 5})
        assert bad_idx.status_code == 202
        bad_done = _poll_task(client, bad_idx.json()["task_id"])
        assert bad_done["status"] == "failed"
        assert bad_done["error"] == "torch missing"
        assert bad_done["error_code"] == "EMBEDDING_UNAVAILABLE"
        assert bad_done["error_params"] == {}
        assert all(message.isascii() for message in bad_done["logs"])


def test_cloud_sync_task_reports_drive_mount_error(settings):
    with TestClient(create_app(settings)) as client:
        response = client.post("/api/tasks/sync-cloud", json={"dry_run": True})
        assert response.status_code == 202
        record = _poll_task(client, response.json()["task_id"])
        assert record["status"] == "failed"
        assert record["error_code"] == "DRIVE_DIR_UNAVAILABLE"
        assert record["error_params"] == {}
        assert record["error"] == "The Google Drive mount is unavailable."


def test_trend_errors_distinguish_generation_and_export(settings):
    initialize_database(settings.paths.sqlite_path)
    with closing(connect(settings.paths.sqlite_path)) as conn, conn:
        insert_paper(conn, Paper(title="Report candidate", source="fixture", published_date=date.today()))

    class InvalidModel(LLMProvider):
        async def generate(self, *, model, request):
            return LLMResult(text='{"unexpected": "fixture private response"}')

    class FailingExport(LocalDriveAdapter):
        def write_obsidian_report(self, filename, markdown):
            raise OSError("fixture private path")

    for provider, storage, expected in (
        (InvalidModel(), LocalDriveAdapter, (502, "TREND_REPORT_FAILED")),
        (FakeTrendAndDailyProvider(), FailingExport, (500, "TREND_EXPORT_FAILED")),
    ):
        app = create_app(
            settings, router_factory=lambda s, _: LLMRouter(s, {"deepseek": provider}),
            storage_factory=lambda s: storage(s.paths),
        )
        with TestClient(app) as client:
            response = client.post("/api/trends/report", json={})
            assert (response.status_code, response.json()["error_code"]) == expected
            assert response.json()["detail"].isascii()
            assert "fixture private" not in response.text


def test_trends_metrics_and_report_export(settings):
    initialize_database(settings.paths.sqlite_path)
    today = date.today()
    with closing(connect(settings.paths.sqlite_path)) as conn, conn:
        p1 = insert_paper(
            conn,
            Paper(
                title="Agentic Memory Benchmark",
                abstract="Long-term memory benchmark for agents.",
                published_date=today - timedelta(days=2),
                arxiv_id="2612.00001",
                venue="Advances in Neural Information Processing Systems",
                score=94,
                category="llm_agents",
                citation_count=35,
                hf_upvotes=60,
                tags=["Agent", "Memory", "Benchmark"],
                source="arxiv",
            ),
        )
        save_paper_note(conn, p1, PaperNote(source_version="deep-pdf", one_sentence="构建长程智能体记忆基准。"))
        insert_paper(
            conn,
            Paper(
                title="Fast Speculative Decoding",
                abstract="Draft verification for serving speedups.",
                published_date=today - timedelta(days=4),
                venue="ICLR",
                score=86,
                category="ai_engineering_systems",
                citation_count=90,
                hf_upvotes=22,
                tags=["agent", "Inference", "Quantization"],
                source="openalex",
            ),
        )
        insert_paper(
            conn,
            Paper(
                title="Older Alignment Study",
                abstract="Preference tuning across multiple iterations.",
                published_date=today - timedelta(days=50),
                venue="ACL",
                score=78,
                category="nlp_reasoning_alignment",
                citation_count=110,
                hf_upvotes=10,
                tags=["RLHF", "Alignment"],
                source="openalex",
            ),
        )

    provider = FakeTrendAndDailyProvider()
    app = create_app(
        settings,
        async_http_factory=lambda: httpx.AsyncClient(transport=httpx.MockTransport(lambda _: pytest.fail("no network"))),
        router_factory=lambda s, _: LLMRouter(s, {"deepseek": provider}),
    )
    with TestClient(app) as client:
        weekly = client.get("/api/trends/metrics", params={"granularity": "week", "days": 90})
        assert weekly.status_code == 200
        w_data = weekly.json()
        assert w_data["window"]["total_papers"] == 3
        assert len(w_data["series"]) >= 12
        assert w_data["topic_totals"]["llm_agents"] == 1
        assert w_data["topic_totals"]["ai_engineering_systems"] == 1
        assert w_data["topic_totals"]["nlp_reasoning_alignment"] == 1
        assert w_data["top_keywords"][0]["keyword"].lower() == "agent"
        assert w_data["top_keywords"][0]["count"] == 2
        assert w_data["top_keywords"][0]["delta"] == 2
        assert {item["venue"]: item["count"] for item in w_data["venue_distribution"]} == {
            "NeurIPS": 1,
            "ICLR": 1,
            "ACL": 1,
        }
        assert w_data["top_papers"]["by_score"][0]["id"] == p1
        assert w_data["top_papers"]["by_citations"][0]["title"] == "Older Alignment Study"

        monthly = client.get("/api/trends/metrics", params={"granularity": "month", "days": 90})
        assert monthly.status_code == 200
        assert len(monthly.json()["series"]) >= 3

        report = client.post(
            "/api/trends/report",
            json={"granularity": "week", "days": 14, "top_n": 10, "export_obsidian": True},
        )
        assert report.status_code == 200
        r_body = report.json()
        assert r_body["exported"] is True
        assert r_body["paper_count"] == 2
        report_path = Path(r_body["report_path"])
        assert report_path.is_file()
        assert report_path.is_relative_to(settings.paths.obsidian_dir / "Reports")
        markdown = report_path.read_text(encoding="utf-8")
        header = yaml.safe_load(markdown.split("---\n", 2)[1])
        assert header["report_type"] == "weekly"
        assert header["paper_count"] == 2
        for section in ("核心洞察", "领域动态", "高频关键词与技术演进", "重点推荐论文", "后续跟踪建议"):
            assert f"## {section}\n" in markdown

        empty = client.post("/api/trends/report", json={"granularity": "week", "days": 1, "export_obsidian": False})
        assert empty.status_code == 400


def test_config_get_masked_and_patch_topics(project_root):
    real_topics = PROJECT_ROOT / "config" / "topics.yaml"
    real_before = real_topics.read_bytes()

    settings = load_settings(
        project_root,
        environ={"DEEPSEEK_API_KEY": "mock-deepseek-key-999", "GEMINI_API_KEY": "mock-gemini-key-888"},
    )
    app = create_app(settings)
    with TestClient(app) as client:
        cfg = client.get("/api/config")
        assert cfg.status_code == 200
        assert "mock-deepseek-key-999" not in cfg.text
        assert "mock-gemini-key-888" not in cfg.text
        body = cfg.json()
        assert body["credentials_status"] == {
            "deepseek_api_key": True,
            "gemini_api_key": True,
            "openalex_email": False,
            "openalex_api_key": False,
            "s2_api_key": False,
        }
        assert body["paths"]["obsidian_dir"]["exists"] is False
        assert body["paths"]["gdrive_dir"]["exists"] is False
        assert body["paths"]["sqlite_path"]["exists"] is True
        assert not settings.paths.obsidian_dir.exists()
        assert not settings.paths.gdrive_dir.exists()

        updated_topics = dict(body["topics"])
        updated_topics["llm_agents"] = {
            **updated_topics["llm_agents"],
            "keywords": [*updated_topics["llm_agents"]["keywords"], "Computer Use"],
        }
        patched = client.patch(
            "/api/config/topics",
            json={
                "screening": {"min_score": 65, "deep_summary_min_score": 82},
                "model_routes": {
                    "screen": {"provider": "deepseek", "model": "deepseek-chat"},
                    "deep_summary": {"provider": "gemini", "model": "gemini-2.5-flash"},
                    "trend_report": {"provider": "deepseek", "model": "deepseek-reasoner"},
                },
                "topics": updated_topics,
            },
        )
        assert patched.status_code == 200
        p_body = patched.json()
        assert p_body["screening"] == {"min_score": 65.0, "deep_summary_min_score": 82.0, "daily_max_summaries": 25}
        assert "Computer Use" in p_body["topics"]["llm_agents"]["keywords"]

        topics_only = client.get("/api/config/topics")
        assert "Computer Use" in topics_only.json()["topics"]["llm_agents"]["keywords"]

        persisted = yaml.safe_load((project_root / "config" / "topics.yaml").read_text(encoding="utf-8"))
        assert persisted["screening"]["deep_summary_min_score"] == 82.0
        assert "Computer Use" in persisted["topics"]["llm_agents"]["keywords"]

        bad = client.patch(
            "/api/config/topics",
            json={"screening": {"min_score": 90, "deep_summary_min_score": 70}},
        )
        assert bad.status_code == 422
        after_bad = yaml.safe_load((project_root / "config" / "topics.yaml").read_text(encoding="utf-8"))
        assert after_bad["screening"]["min_score"] == 65.0

    assert real_topics.read_bytes() == real_before
