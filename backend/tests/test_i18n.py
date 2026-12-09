import json
from contextlib import closing
from datetime import date
from pathlib import Path

import httpx
import pytest
import yaml
from pydantic import ValidationError

from arpdex.api.main import create_app
from arpdex.config import load_settings
from arpdex.db import connect, get_latest_note, get_paper, initialize_database, insert_paper
from arpdex.fetchers.http import USER_AGENT
from arpdex.llm.router import LLMProvider, LLMResult, LLMRouter
from arpdex.models import Paper, PaperNote
from arpdex.obsidian import render_note
from arpdex.pipelines.daily import DailyPipeline
from arpdex.pipelines.summarize import SummaryPipeline
from arpdex.storage import LocalDriveAdapter

LANGUAGES = ["en", "zh-CN", "zh-TW", "ja"]
EXAMPLES = [
    ("en", "English", ["Memory", "Planning", "Retrieval"], "Research Question", "To be completed",
     "Executive Summary", "Papers included", "The method improves recall."),
    ("zh-CN", "简体中文", ["记忆", "规划", "检索"], "研究问题", "待补充",
     "核心洞察", "纳入论文", "该方法提高了召回率。"),
    ("zh-TW", "繁體中文", ["記憶", "規劃", "檢索"], "研究問題", "待補充",
     "核心洞察", "納入論文", "該方法提升了召回率。"),
    ("ja", "日本語", ["記憶", "計画", "検索"], "研究課題", "未記入",
     "要約", "対象論文", "提案手法で再現率が向上した。"),
]


@pytest.mark.parametrize(("edition", "expected"), [("private", "zh-CN"), ("opensource", "en"), ("showcase", "en")])
def test_edition_language_default_and_override(project_root, edition, expected):
    settings = load_settings(project_root, environ={"APP_EDITION": edition})
    assert settings.default_language is None and settings.effective_language == expected
    overridden = load_settings(project_root, environ={"APP_EDITION": edition, "APP_LANGUAGE": "ja"})
    assert overridden.default_language == overridden.effective_language == "ja"
    with pytest.raises(ValidationError):
        load_settings(project_root, environ={"APP_LANGUAGE": "fr"})


@pytest.mark.asyncio
async def test_capabilities_brand_and_config_language_roundtrip(project_root, settings):
    app = create_app(settings)
    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test",
    ) as client:
        caps = (await client.get("/api/capabilities")).json()
        assert (caps["brand_name"], caps["default_language"], caps["supported_languages"]) == (
            "ARPDex", "zh-CN", LANGUAGES,
        )
        assert (await client.get("/openapi.json")).json()["info"]["title"] == "ARPDex"
        assert USER_AGENT == "ARPDex/0.1.1 (AI research paper digest and explorer)"
        assert (await client.get("/api/config")).json()["default_language"] is None
        endpoint = "/api/config/topics"
        changed = await client.patch(endpoint, json={"default_language": "zh-TW"})
        assert changed.status_code == 200 and changed.json()["default_language"] == "zh-TW"
        assert (await client.get("/api/capabilities")).json()["default_language"] == "zh-TW"
        assert load_settings(project_root, environ={}).effective_language == "zh-TW"
        assert load_settings(project_root, environ={"APP_LANGUAGE": "en"}).effective_language == "en"
        assert (await client.patch(endpoint, json={"default_language": "es"})).status_code == 422
        cleared = await client.patch(endpoint, json={"default_language": None})
        assert cleared.status_code == 200 and cleared.json()["default_language"] is None
        assert (await client.get("/api/capabilities")).json()["default_language"] == "zh-CN"
    assert yaml.safe_load(settings.config_path.read_text(encoding="utf-8"))["default_language"] is None


@pytest.mark.asyncio
@pytest.mark.parametrize(("language", "marker", "tags", "heading", "placeholder", "report_heading", "metadata", "text"), EXAMPLES)
async def test_four_languages_reach_models_exports_and_api(settings, monkeypatch, language, marker, tags, heading, placeholder,
                                                     report_heading, metadata, text):
    calls = []
    summary_fields = dict.fromkeys((
        "one_sentence", "research_question", "core_method", "key_experiments", "limitations_and_insights",
    ), text) | {"related_topics": tags}
    report_fields = {
        "title": text, "executive_summary": text, "topic_highlights": [],
        "hot_keywords_analysis": text, "featured_papers": [], "outlook_and_actions": text,
    }
    paper = Paper(title="A Study of Agent Memory", source="arxiv", published_date=date.today(), abstract="Original abstract.")

    class Provider(LLMProvider):
        async def generate(self, *, model, request):
            assert request.target_language == language
            assert marker in request.system_prompt
            assert request.json_response
            calls.append(model)
            if model == "deepseek-chat":
                fields = {"score": 35, "category": "llm_agents", "tags": tags}
            else:
                fields = report_fields if model == "deepseek-reasoner" else summary_fields
            assert all(key in request.system_prompt for key in fields)
            return LLMResult(text=json.dumps(fields, ensure_ascii=False))

    def collect(_pipeline, result):
        result.arxiv_ok, result.arxiv_count, result.papers = True, 1, [paper]

    def no_http(_request):
        pytest.fail("this test uses a deterministic model and paper source")

    provider = Provider()
    local_router = LLMRouter(settings, {"deepseek": provider, "gemini": provider})
    settings.default_language = language
    monkeypatch.setattr(DailyPipeline, "_collect", collect)
    with httpx.Client(transport=httpx.MockTransport(no_http)) as client:
        result = await DailyPipeline(settings, client, local_router, LocalDriveAdapter(settings.paths)).run()
    assert result.screened == 1 and calls == ["deepseek-chat"]
    with closing(connect(settings.paths.sqlite_path)) as connection:
        paper_id = connection.execute("SELECT id FROM papers").fetchone()[0]
        assert get_paper(connection, paper_id).tags == tags

    settings.default_language = "en" if language != "en" else "ja"
    app = create_app(settings, router_factory=lambda supplied, _: LLMRouter(supplied, {"deepseek": provider, "gemini": provider}))
    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test",
    ) as client:
        summary_path = f"/api/papers/{paper_id}/resummarize"
        report_path = "/api/trends/report"
        for endpoint in (summary_path, report_path):
            assert (await client.post(endpoint, json={"language": "zh-Hant"})).status_code == 422
        assert calls == ["deepseek-chat"]
        summary = await client.post(summary_path, json={"language": language})
        assert summary.status_code == 200, summary.text
        payload = summary.json()
        assert payload["note"] == {"source_version": "deep-abstract", **summary_fields}
        note_path = Path(payload["paper"]["obsidian_note_path"])
        assert f"## {heading}\n\n{text}" in note_path.read_text(encoding="utf-8")

        updated = await client.patch(f"/api/papers/{paper_id}", json={"read_status": "read"})
        assert updated.status_code == 200 and updated.json()["obsidian_synced"]
        assert f"## {heading}\n\n{text}" in note_path.read_text(encoding="utf-8")

        report = await client.post(report_path, json={"language": language})
        assert report.status_code == 200, report.text
        report = report.json()
        assert report["structured"] == report_fields and report["exported"]
        assert Path(report["report_path"]).read_text(encoding="utf-8") == report["markdown"]
        assert f"## {report_heading}\n\n{text}" in report["markdown"] and metadata in report["markdown"]
        report_header = yaml.safe_load(report["markdown"].split("---\n", 2)[1])
        assert report_header["report_type"] == "weekly" and report_header["tags"][0] == "ARPDex"
        assert "language" not in report_header
        assert (await client.get("/api/capabilities")).json()["default_language"] == settings.default_language
    assert calls == ["deepseek-chat", "gemini-3.5-flash-lite", "deepseek-reasoner"]
    with closing(connect(settings.paths.sqlite_path)) as connection:
        assert get_latest_note(connection, paper_id)[0].language == language
    markdown = render_note(paper, PaperNote(source_version="metadata"), target_language=language)
    assert f"## {heading}\n\n{placeholder}" in markdown
    assert "language" not in yaml.safe_load(markdown.split("---\n", 2)[1])


@pytest.mark.asyncio
async def test_prepared_summary_can_retry_without_losing_language(settings):
    settings.default_language = "ja"
    initialize_database(settings.paths.sqlite_path)
    payload = {
        "one_sentence": "検証結果", "research_question": "研究課題", "core_method": "主要な手法",
        "key_experiments": "評価", "limitations_and_insights": "限界", "related_topics": ["検証"],
    }
    calls = []

    class Provider(LLMProvider):
        async def generate(self, *, model, request):
            calls.append(request.target_language)
            return LLMResult(text=json.dumps(payload))

    class FlakyVault(LocalDriveAdapter):
        def write_obsidian_note(self, paper, markdown):
            if not self.paths.obsidian_dir.exists():
                self.paths.obsidian_dir.mkdir()
                raise OSError("not writable yet")
            return super().write_obsidian_note(paper, markdown)

    models = LLMRouter(settings, {"gemini": Provider()})
    with closing(connect(settings.paths.sqlite_path)) as connection, httpx.Client() as client:
        with connection:
            paper_id = insert_paper(connection, Paper(title="Agent Memory", source="arxiv"))
        pipeline = SummaryPipeline(settings, client, models, FlakyVault(settings.paths))
        assert (await pipeline.summarize(connection, paper_id)).error
        assert (await pipeline.summarize(connection, paper_id)).summarized
        paper = get_paper(connection, paper_id)
        assert "## 研究課題" in Path(paper.obsidian_note_path).read_text(encoding="utf-8")
        assert get_latest_note(connection, paper_id)[0].language == "ja"
    assert calls == ["ja"]
