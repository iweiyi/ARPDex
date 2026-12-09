import asyncio
import json
from argparse import Namespace
from contextlib import closing
from datetime import UTC, date, datetime, timedelta
from pathlib import Path, PurePosixPath

import httpx
import pytest
import yaml

from arpdex import cli, config
from arpdex.api.main import create_app
from arpdex.config import BudgetSettings, Credentials, Integrations
from arpdex.db import connect, initialize_database, insert_paper, papers_for_summary
from arpdex.fetchers.http import FetchError
from arpdex.fetchers.huggingface import HuggingFaceClient
from arpdex.llm.router import LLMProvider, LLMProviderError, LLMResult, LLMRouter
from arpdex.models import Paper
from arpdex.pipelines.cloud_sync import CLOUD_STATE_PATH, CloudState, DailyManifest
from arpdex.pipelines.daily import DailyPipeline, DailyResult
from arpdex.pipelines.summarize import SummaryPipeline
from arpdex.storage import GoogleDriveAPIAdapter, LocalDriveAdapter

DAY = date(2026, 12, 4)
FIELDS = {
    "one_sentence": "方法改善了智能体表现。", "research_question": "怎样改善决策？", "core_method": "使用可检索历史。",
    "key_experiments": "摘要未提供基线数字。", "limitations_and_insights": "结论局限于已报告任务。", "related_topics": ["智能体", "记忆"],
}


class FakeLLMProvider(LLMProvider):
    def __init__(self):
        self.screened = []
        self.summarized = []

    async def generate(self, *, model, request):
        assert request.json_response
        if model == "deepseek-chat":
            paper = json.loads(request.prompt)["paper"]
            self.screened.append(paper)
            score = 39 if "Zeta" in paper["title"] else 91
            category = "bad-key" if "Invalid" in paper["title"] else "llm_agents"
            return LLMResult(text=json.dumps({"score": score, "category": category, "tags": ["LLM", "记忆", "工具"]}))

        paper = json.loads(request.prompt.split("\n", 1)[1])
        self.summarized.append((paper["title"], request.document_path))
        if "Failure" in paper["title"]:
            raise LLMProviderError("Gemini HTTP 503")
        return LLMResult(text=json.dumps(FIELDS, ensure_ascii=False), document_used=request.document_path is not None)


def _rss_feed(*titles):
    entries = "".join(
        f"<item><link>https://arxiv.org/abs/2612.{index:05d}v2</link><title>{title}</title>"
        f"<description>{title} abstract about agents.</description>"
        "<arxiv:announce_type>new</arxiv:announce_type></item>"
        for index, title in enumerate(titles, 1)
    )
    return (
        '<rss version="2.0" xmlns:arxiv="http://arxiv.org/schemas/atom">'
        f"<channel><pubDate>Fri, 04 Dec 2026 00:00:00 -0500</pubDate>{entries}</channel></rss>"
    )


def _oai_feed(title, *, created=DAY):
    return (
        '<OAI-PMH xmlns="http://www.openarchives.org/OAI/2.0/"><ListRecords><record><metadata>'
        '<arXiv xmlns="http://arxiv.org/OAI/arXiv/"><id>2612.00001v2</id><categories>cs.AI</categories>'
        f"<created>{created}</created><title>{title}</title><abstract>Research abstract.</abstract>"
        "</arXiv></metadata></record></ListRecords></OAI-PMH>"
    )


def _hf():
    return [{
        "paper": {"id": "2612.00001v3", "title": "Alpha High", "summary": "An abstract", "publishedAt": f"{DAY}T00:00:00Z",
                  "authors": [{"name": "Ada L."}], "upvotes": 24},
        "githubRepo": "https://github.com/example/project",
    }]


def test_huggingface_rest_parses_live_shape(tmp_path):
    def respond(req):
        assert req.url == httpx.URL(f"https://huggingface.co/api/daily_papers?date={DAY}")
        return httpx.Response(200, json=[*_hf(), {"paper": {"id": None}}])

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        papers = HuggingFaceClient(client).daily(DAY)
    assert len(papers) == 1
    paper = papers[0]
    assert (paper.arxiv_id, paper.hf_upvotes, paper.abstract, paper.authors, paper.published_date) == (
        "2612.00001", 24, "An abstract", ["Ada L."], DAY,
    )
    assert paper.code_url == "https://github.com/example/project"
    assert paper.pdf_url == "https://arxiv.org/pdf/2612.00001.pdf"


def test_huggingface_unpublished_date_400_returns_empty():
    def respond(_req):
        return httpx.Response(
            400,
            json={"error": '✖ "date" must be less than or equal to "2026-12-04T00:00:00.000Z"\n  → at date'},
        )

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        assert HuggingFaceClient(client).daily(date(2026, 12, 7)) == []


def test_huggingface_unrelated_400_raises_fetch_error():
    def respond(_req):
        return httpx.Response(400, json={"error": "invalid parameter"})

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        with pytest.raises(FetchError, match="Hugging Face: HTTP 400"):
            HuggingFaceClient(client).daily(date(2026, 12, 7))


@pytest.mark.asyncio
async def test_cloud_daily_catches_late_hf_paper_after_partial_without_resummarizing(settings, monkeypatch):
    settings.budget = BudgetSettings(daily_usd_limit=None)
    settings.integrations.obsidian_enabled = False
    monkeypatch.setattr("arpdex.fetchers.http.RateLimit.wait", lambda _: None)

    first_day = datetime.now(UTC).date() - timedelta(days=7)
    shared_day = first_day + timedelta(days=1)
    interrupted_day = first_day + timedelta(days=2)
    manual_day = first_day + timedelta(days=4)
    catchup_day = first_day + timedelta(days=6)
    next_day = catchup_day + timedelta(days=1)
    released = False
    hf_requests = []
    drive_json = {}

    def hf_record(identifier, title):
        return {"paper": {
            "id": identifier, "title": title, "summary": "Synthetic research abstract.",
            "publishedAt": f"{shared_day}T12:00:00Z",
        }}

    shared = hf_record("2612.10001", "Shared research")
    late = hf_record("2612.10002", "Late research")

    def respond(request):
        if request.url.host == "rss.arxiv.org":
            return httpx.Response(200, text=_rss_feed())
        if request.url.host == "oaipmh.arxiv.org":
            return httpx.Response(200, text=(
                '<OAI-PMH xmlns="http://www.openarchives.org/OAI/2.0/">'
                '<error code="noRecordsMatch"/></OAI-PMH>'
            ))
        if request.url.host == "huggingface.co":
            day = date.fromisoformat(request.url.params["date"])
            hf_requests.append(day)
            if day == interrupted_day and not released:
                return httpx.Response(403)
            if day == shared_day:
                return httpx.Response(200, json=[shared, late] if released else [shared])
            return httpx.Response(200, json=[])
        assert request.url.host == "arxiv.org"
        assert request.url.path in {"/pdf/2612.10001.pdf", "/pdf/2612.10002.pdf"}
        return httpx.Response(200, content=b"%PDF-1.7\nsynthetic paper")

    def upload(path, content, content_type):
        if content_type == "application/pdf":
            assert content.read_bytes().startswith(b"%PDF-")
        else:
            assert path.parent == CLOUD_STATE_PATH.parent
            drive_json[path] = json.loads(content)
        return path.as_posix()

    def watermark():
        state = CloudState.model_validate(drive_json[CLOUD_STATE_PATH])
        return state.last_completed_utc_date, state.retry_from_utc_date

    credentials = Credentials(
        google_drive_client_id="mock-client", google_drive_client_secret="mock-secret",
        google_drive_refresh_token="mock-refresh", google_drive_root_folder_id="mock-root",
    )
    provider = FakeLLMProvider()
    router = LLMRouter(settings, {"deepseek": provider, "gemini": provider})
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        storage = GoogleDriveAPIAdapter(client, credentials)
        monkeypatch.setattr(storage.drive, "read_json", drive_json.get)
        monkeypatch.setattr(storage.drive, "upload", upload)
        pipeline = DailyPipeline(settings, client, router, storage)

        assert (await pipeline.run(today=first_day)).status == "completed"
        assert watermark() == (first_day, None)

        partial = await pipeline.run(today=interrupted_day, days=2, exact_window=True)
        assert (partial.status, partial.hf_days_ok, partial.inserted, partial.summarized) == ("partial", 1, 1, 1)
        assert watermark() == (first_day, shared_day)
        assert [title for title, _ in provider.summarized] == ["Shared research"]
        with closing(connect(settings.paths.sqlite_path)) as connection:
            assert [tuple(row) for row in connection.execute("SELECT arxiv_id, summary_status FROM papers")] == [
                ("2612.10001", "summarized"),
            ]

        manual = await pipeline.run(today=manual_day, exact_window=True)
        assert (manual.status, manual.start, manual.end) == ("completed", manual_day, manual_day)
        assert watermark() == (first_day, shared_day)

        released = True
        hf_requests.clear()
        catchup = await pipeline.run(today=catchup_day)
        assert (catchup.status, catchup.start, catchup.end) == ("completed", first_day, catchup_day)
        assert hf_requests == [first_day + timedelta(days=offset) for offset in range(7)]
        assert (catchup.hf_count, catchup.inserted, catchup.summarized) == (2, 1, 1)
        manifest = DailyManifest.model_validate(drive_json[PurePosixPath(catchup.manifest_path)])
        assert (manifest.window_start, manifest.window_end) == (first_day, catchup_day)
        assert [(entry.paper.arxiv_id, entry.paper.published_date) for entry in manifest.papers] == [
            ("2612.10002", shared_day),
        ]
        assert watermark() == (catchup_day, None)

        hf_requests.clear()
        following = await pipeline.run(today=next_day)
        assert (following.status, following.inserted, following.summarized) == ("completed", 0, 0)
        assert hf_requests == [catchup_day, next_day]
        assert watermark() == (next_day, None)

    assert [title for title, _ in provider.summarized] == ["Shared research", "Late research"]
    with closing(connect(settings.paths.sqlite_path)) as connection:
        assert [tuple(row) for row in connection.execute(
            "SELECT arxiv_id, summary_status FROM papers ORDER BY arxiv_id"
        )] == [("2612.10001", "summarized"), ("2612.10002", "summarized")]
        assert connection.execute("SELECT count(*) FROM paper_notes").fetchone()[0] == 2


@pytest.mark.asyncio
async def test_daily_budget_preserves_pdf_and_unfinished_screened_state(settings):
    settings.budget = BudgetSettings(daily_usd_limit=None, max_calls_per_run=2)

    def respond(request):
        if request.url.host == "rss.arxiv.org":
            return httpx.Response(200, text=_rss_feed("Alpha High", "Beta High"))
        if request.url.host == "huggingface.co":
            return httpx.Response(200, json=[])
        assert request.url.path == "/pdf/2612.00001.pdf"
        return httpx.Response(200, content=b"%PDF-1.7\nexample")

    provider = FakeLLMProvider()
    router = LLMRouter(settings, {"deepseek": provider, "gemini": provider})
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        result = await DailyPipeline(settings, client, router, LocalDriveAdapter(settings.paths)).run(today=DAY)
    assert (result.status, result.archived, result.screened, result.summarized) == ("partial", 1, 2, 0)
    assert result.budget_exceeded and "BudgetExceededError" in result.errors[0]
    assert len(provider.screened) == 2 and not provider.summarized
    with closing(connect(settings.paths.sqlite_path)) as connection:
        rows = connection.execute("SELECT summary_status, pdf_path FROM papers ORDER BY title").fetchall()
        assert rows[0][0] == "screened" and Path(rows[0][1]).is_file()
        assert tuple(rows[1]) == ("screened", None)
        assert connection.execute("SELECT status FROM ingestion_runs").fetchone()[0] == "partial"


@pytest.mark.asyncio
async def test_daily_screens_before_ranked_top_n_and_can_summarize_remaining_without_obsidian(settings):
    settings.screening.daily_max_summaries = 2
    settings.integrations = Integrations(obsidian_enabled=False, drive_enabled=False)
    scores = {"Alpha": 75, "Beta": 90, "Gamma": 38, "Zeta": 99}
    scheduled = []
    pdfs = []
    progress = []

    class Models(LLMProvider):
        async def generate(self, *, model, request):
            if model == "deepseek-chat":
                title = json.loads(request.prompt)["paper"]["title"]
                scheduled.append(("screen", title))
                return LLMResult(text=json.dumps({
                    "score": scores[title], "category": "llm_agents", "tags": ["one", "two", "three"],
                }))
            title = json.loads(request.prompt.split("\n", 1)[1])["title"]
            scheduled.append(("summary", title))
            return LLMResult(text=json.dumps(FIELDS), document_used=True)

    class NoObsidianStorage(LocalDriveAdapter):
        def write_obsidian_note(self, *_):
            pytest.fail("Obsidian export was disabled")

    def respond(request):
        if request.url.host == "rss.arxiv.org":
            return httpx.Response(200, text=_rss_feed(*scores))
        if request.url.host == "huggingface.co":
            return httpx.Response(200, json=[])
        assert request.url.host == "arxiv.org"
        pdfs.append(request.url.path)
        assert sum(task == "screen" for task, _ in scheduled) == 4
        return httpx.Response(200, content=b"%PDF-1.7\nexample")

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        model = Models()
        router = LLMRouter(settings, {"deepseek": model, "gemini": model})
        storage = NoObsidianStorage(settings.paths)
        daily = await DailyPipeline(settings, client, router, storage).run(today=DAY, progress=progress.append)
        assert (daily.status, daily.screened, daily.summarized, daily.archived) == ("completed", 4, 2, 2)
        assert scheduled == [("screen", title) for title in scores] + [("summary", "Zeta"), ("summary", "Beta")]
        assert pdfs == ["/pdf/2612.00004.pdf", "/pdf/2612.00002.pdf"]
        assert any("Screening 4/4" in line for line in progress) and any("Summarizing 2/2" in line for line in progress)
        with closing(connect(settings.paths.sqlite_path)) as connection:
            rows = connection.execute("SELECT title, summary_status FROM papers ORDER BY title")
            assert [tuple(row) for row in rows] == [
                ("Alpha", "screened"), ("Beta", "summarized"), ("Gamma", "screened"), ("Zeta", "summarized"),
            ]
        outcomes = await SummaryPipeline(settings, client, router, storage).run(limit=10)
        assert len(outcomes) == 1 and outcomes[0].summarized
        assert scheduled[-1] == ("summary", "Alpha")

    assert not settings.paths.obsidian_dir.exists()
    with closing(connect(settings.paths.sqlite_path)) as connection:
        assert connection.execute("SELECT count(*) FROM paper_notes").fetchone()[0] == 3
        assert connection.execute("SELECT count(*) FROM papers WHERE obsidian_note_path IS NOT NULL").fetchone()[0] == 0
        assert connection.execute("SELECT count(*) FROM papers WHERE pdf_path IS NOT NULL").fetchone()[0] == 3


@pytest.mark.asyncio
@pytest.mark.parametrize(("manifest", "arxiv_ok", "hf_ok", "status", "expected"), [
    ("SyncState/test.json", True, 0, "partial", 0),
    ("SyncState/test.json", False, 1, "partial", 0),
    ("SyncState/test.json", False, 0, "failed", 1),
    (None, True, 1, "failed", 1),
])
async def test_cloud_cli_exit_status_with_partial_manifest(settings, monkeypatch, capsys, manifest, arxiv_ok, hf_ok, status, expected):
    class Pipeline:
        def __init__(self, *_):
            pass

        async def run(self, **_):
            return DailyResult(
                DAY, DAY, arxiv_ok=arxiv_ok, hf_days_ok=hf_ok, manifest_path=manifest, run_id=1,
                status=status, errors=["预算熔断" if status == "partial" else "抓取或上传失败"],
            )

    monkeypatch.setattr(cli, "DailyPipeline", Pipeline)
    monkeypatch.setattr(cli, "daily_storage", lambda *_args, **_kwargs: None)
    args = Namespace(command="daily", storage="gdrive-api", dry_run=False, days=1, exact_window=False)
    with httpx.Client(transport=httpx.MockTransport(lambda _: pytest.fail("unexpected outbound call"))) as client:
        assert await cli._model_command(settings, client, args) == expected
    if status == "partial":
        capture = capsys.readouterr()
        assert "部分完成" in capture.err and "预算熔断" in capture.err


@pytest.mark.asyncio
async def test_summary_task_reports_partial_and_preserves_completed_notes(settings):
    settings.budget = BudgetSettings(daily_usd_limit=None, max_calls_per_run=1)
    initialize_database(settings.paths.sqlite_path)
    with closing(connect(settings.paths.sqlite_path)) as connection, connection:
        for score, title in ((91, "Alpha High"), (90, "Beta High"), (89, "Gamma High")):
            insert_paper(connection, Paper(title=title, source="arxiv", score=score))

    provider = FakeLLMProvider()
    app = create_app(settings, router_factory=lambda supplied, _: LLMRouter(supplied, {"gemini": provider}))
    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test",
    ) as client:
        started = await client.post("/api/tasks/summarize", json={"limit": 3})
        assert started.status_code == 202
        task_path = f"/api/tasks/{started.json()['task_id']}"
        for _ in range(100):
            record = (await client.get(task_path)).json()
            if record["status"] not in {"queued", "running"}:
                break
            await asyncio.sleep(0.02)
    assert record["status"] == "partial", record
    assert record["result"]["summarized"] == 1 and record["result"]["budget_exceeded"]
    assert record["error_code"] == "BUDGET_CALL_LIMIT_EXCEEDED"
    assert record["error_params"] == {"max_calls_per_run": 1}
    assert "BudgetExceededError" in record["result"]["errors"][0]
    assert provider.summarized == [("Alpha High", None)]
    with closing(connect(settings.paths.sqlite_path)) as connection:
        rows = connection.execute("SELECT summary_status, obsidian_note_path FROM papers ORDER BY title").fetchall()
        assert rows[0][0] == "summarized" and Path(rows[0][1]).is_file()
        assert [row[0] for row in rows[1:]] == ["pending", "pending"]
        assert connection.execute("SELECT status FROM ingestion_runs").fetchone()[0] == "partial"


@pytest.mark.asyncio
async def test_daily_funnel_enriches_duplicates_and_isolates_both_failure_stages(settings):
    pdf_requests = []

    def respond(req):
        if req.url.host == "rss.arxiv.org":
            categories = req.url.path.removeprefix("/rss/").split("+")
            assert {"cs.AI", "cs.CV"} <= set(categories)
            return httpx.Response(200, text=_rss_feed("Alpha High", "Beta Failure", "Delta High", "Invalid screen", "Zeta Low"))
        if req.url.host == "huggingface.co":
            return httpx.Response(200, json=_hf())
        assert req.url.host == "arxiv.org"
        pdf_requests.append(req.url.path)
        if "00001" in req.url.path:
            return httpx.Response(200, content=b"%PDF-1.7\nexample")
        return httpx.Response(404)

    provider = FakeLLMProvider()
    router = LLMRouter(settings, {"deepseek": provider, "gemini": provider})
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        pipeline = DailyPipeline(settings, client, router, LocalDriveAdapter(settings.paths))
        result = await pipeline.run(days=1, today=DAY)
    assert (result.arxiv_count, result.hf_count, result.duplicates, result.inserted) == (5, 1, 1, 5)
    assert (result.screened, result.summarized, result.failed, result.archived) == (4, 2, 2, 1)
    assert provider.screened[0]["upvotes"] == 24
    assert len(provider.summarized) == 3 and provider.summarized[0][1].is_file()
    assert ("Delta High", None) in provider.summarized
    assert not any("00004" in path or "00005" in path for path in pdf_requests)

    with closing(connect(settings.paths.sqlite_path)) as connection:
        rows = connection.execute("SELECT * FROM papers ORDER BY title").fetchall()
        assert [row["summary_status"] for row in rows] == ["summarized", "failed", "summarized", "failed", "screened"]
        assert [row["summary_error"] for row in rows if row["summary_status"] == "failed"] == [
            "deep_summary: Gemini HTTP 503", "screen: The screening result selected an unknown topic.",
        ]
        assert rows[0]["hf_upvotes"] == 24 and rows[0]["code_url"] == "https://github.com/example/project"
        assert connection.execute("SELECT count(*) FROM paper_notes").fetchone()[0] == 2
        assert connection.execute("SELECT status FROM ingestion_runs").fetchone()[0] == "partial"
    for row, basis in ((rows[0], "pdf"), (rows[2], "abstract")):
        markdown = Path(row["obsidian_note_path"]).read_text(encoding="utf-8")
        header = yaml.safe_load(markdown.split("---\n", 2)[1])
        assert header["summary_status"] == "summarized" and header["summary_basis"] == basis
        for section in ("一句话核心结论", "研究问题", "核心方法", "关键实验与数据", "局限性与启发", "相关主题双链"):
            assert f"## {section}\n" in markdown


def test_daily_cli_dry_run_stays_in_memory_and_never_builds_router(project_root, settings, monkeypatch, capsys):
    monkeypatch.setattr(config, "PROJECT_ROOT", project_root)
    monkeypatch.setattr(cli, "build_router", lambda *a, **kw: pytest.fail("dry-run constructed a paid model router"))
    settings.paths.sqlite_path.parent.mkdir()
    settings.paths.sqlite_path.write_bytes(b"unopened sentinel")
    before = sorted(path.relative_to(project_root) for path in project_root.rglob("*"))
    dates = []

    def respond(req):
        if req.url.host == "oaipmh.arxiv.org":
            return httpx.Response(200, text=_oai_feed("Alpha High", created=date.fromisoformat(req.url.params["until"])))
        assert req.url.host == "huggingface.co"
        dates.append(req.url.params["date"])
        return httpx.Response(200, json=_hf())

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        assert cli.main(["daily", "--days", "2", "--dry-run"], client=client) == 0
    output = capsys.readouterr().out
    assert len(set(dates)) == 2 and "Hugging Face 2/2 天成功" in output
    assert "候选去重合并 2 条，保留 1 篇" in output
    assert settings.paths.sqlite_path.read_bytes() == b"unopened sentinel"
    assert before == sorted(path.relative_to(project_root) for path in project_root.rglob("*"))


@pytest.mark.asyncio
async def test_daily_multiday_uses_oai_without_rss_or_atom(settings, monkeypatch):
    hosts = []
    monkeypatch.setattr("arpdex.fetchers.http.RateLimit.wait", lambda _: None)

    def respond(req):
        hosts.append(req.url.host)
        if req.url.host == "huggingface.co":
            return httpx.Response(200, json=[])
        assert req.url.host == "oaipmh.arxiv.org"
        assert req.url.params["from"] == (DAY - timedelta(days=3)).isoformat()
        assert req.url.params["until"] == DAY.isoformat()
        assert req.url.params["set"] == "cs"
        return httpx.Response(200, text=_oai_feed("Candidate"))

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        result = await DailyPipeline(settings, client).run(days=4, dry_run=True, today=DAY)
    assert hosts == ["oaipmh.arxiv.org", *["huggingface.co"] * 4]
    assert result.arxiv_ok and result.arxiv_count == 1 and result.hf_days_ok == 4


@pytest.mark.asyncio
async def test_daily_single_day_rss_failure_falls_back_to_oai(settings, caplog):
    hosts = []

    def respond(req):
        hosts.append(req.url.host)
        if req.url.host == "rss.arxiv.org":
            return httpx.Response(200, text="<html>Not RSS</html>")
        if req.url.host == "oaipmh.arxiv.org":
            assert req.url.params["from"] == req.url.params["until"] == DAY.isoformat()
            return httpx.Response(200, text=_oai_feed("Fallback candidate"))
        assert req.url.host == "huggingface.co"
        return httpx.Response(200, json=[])

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        result = await DailyPipeline(settings, client).run(days=1, dry_run=True, today=DAY)
    assert hosts == ["rss.arxiv.org", "oaipmh.arxiv.org", "huggingface.co"]
    assert result.arxiv_ok and result.arxiv_count == 1 and result.errors == []
    assert "OAI-PMH provided the fallback" in caplog.text


@pytest.mark.asyncio
async def test_daily_single_day_empty_rss_does_not_trigger_fallback(settings):
    hosts = []

    def respond(req):
        hosts.append(req.url.host)
        if req.url.host == "rss.arxiv.org":
            return httpx.Response(200, text=_rss_feed())
        assert req.url.host == "huggingface.co"
        return httpx.Response(200, json=[])

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        result = await DailyPipeline(settings, client).run(days=1, dry_run=True, today=DAY)
    assert hosts == ["rss.arxiv.org", "huggingface.co"]
    assert result.arxiv_ok and result.arxiv_count == 0 and result.errors == []


def test_history_cli_prioritizes_rated_papers_and_refreshes_existing_note(project_root, settings, monkeypatch, capsys):
    monkeypatch.setattr(config, "PROJECT_ROOT", project_root)
    provider = FakeLLMProvider()
    route = LLMRouter(settings, {"gemini": provider})
    monkeypatch.setattr(cli, "build_router", lambda *args, **kwargs: route)
    original = settings.paths.obsidian_dir / "Papers" / "2025" / "previous-identifier.md"
    original.parent.mkdir(parents=True)
    original.write_text("阶段二初始占位", encoding="utf-8")
    init = settings.paths.sqlite_path
    initialize_database(init)
    with closing(connect(init)) as connection, connection:
        ready = insert_paper(connection, Paper(title="History Ready", source="openalex", score=81, obsidian_note_path=str(original)))
        insert_paper(connection, Paper(title="History Failure", source="openalex", score=99, summary_status="failed"))
        insert_paper(connection, Paper(title="History Later", source="openalex", score=31))
        assert papers_for_summary(connection, limit=1, retry_failed=False) == [ready]

    with httpx.Client(transport=httpx.MockTransport(lambda _: pytest.fail("no PDF URLs"))) as client:
        assert cli.main(["summarize", "--limit", "2", "--retry-failed"], client=client) == 0
    assert [title for title, _ in provider.summarized] == ["History Failure", "History Ready"]
    assert "完成 1 篇，失败 1 篇" in capsys.readouterr().out
    assert "## 核心方法\n\n使用可检索历史。" in original.read_text(encoding="utf-8")
    assert list(original.parent.iterdir()) == [original]
    with closing(connect(init)) as connection:
        rows = connection.execute("SELECT summary_status, summary_error FROM papers ORDER BY id").fetchall()
        assert [tuple(row) for row in rows] == [("summarized", None), ("failed", "deep_summary: Gemini HTTP 503"), ("pending", None)]


@pytest.mark.asyncio
async def test_failed_export_reuses_prepared_summary_without_paying_again(settings):
    class IntermittentStorage(LocalDriveAdapter):
        def __init__(self, paths):
            super().__init__(paths)
            self.attempts = 0

        def write_obsidian_note(self, paper, markdown):
            self.attempts += 1
            if self.attempts == 1:
                raise PermissionError("directory not available")
            return super().write_obsidian_note(paper, markdown)

    initialize_database(settings.paths.sqlite_path)
    with closing(connect(settings.paths.sqlite_path)) as connection, connection:
        insert_paper(connection, Paper(title="Retry only the export", source="arxiv", score=91))
    provider = FakeLLMProvider()
    router = LLMRouter(settings, {"gemini": provider})
    storage = IntermittentStorage(settings.paths)
    with httpx.Client(transport=httpx.MockTransport(lambda _: pytest.fail("no PDF URLs"))) as client:
        pipeline = SummaryPipeline(settings, client, router, storage)
        first, = await pipeline.run(limit=1)
        second, = await pipeline.run(limit=1, retry_failed=True)
    assert "obsidian: PermissionError" in first.error
    assert second.summarized and len(provider.summarized) == 1
