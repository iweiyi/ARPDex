from contextlib import closing
from datetime import date
from io import BytesIO, TextIOWrapper
from pathlib import Path

import httpx
import pytest
import yaml

from arpdex import cli, config
from arpdex.db import connect, get_paper
from arpdex.models import Paper
from arpdex.pipelines.backfill import BackfillOptions, BackfillPipeline, year_quotas
from arpdex.pipelines.pdf import PDFDownloadError, download_pdf
from arpdex.pipelines.scoring import score_paper
from arpdex.storage import LocalDriveAdapter


def test_weighted_years_and_citation_score_favor_recent_papers(settings):
    today = date(2026, 9, 15)
    assert year_quotas(2026, 3, 300, settings.backfill.year_weights) == {2026: 135, 2025: 105, 2024: 60}
    data = Paper(
        title="LLM agents with tool calling and persistent memory", source="openalex", citation_count=20,
        influential_citation_count=5, published_date=date(2026, 3, 1),
    )
    scoring = {"today": today, "venues": {"ICLR", "NeurIPS"}}
    newer = score_paper(data, settings.topics, **scoring)
    older = score_paper(data.model_copy(update={"published_date": date(2024, 3, 1)}), settings.topics, **scoring)
    better = score_paper(data.model_copy(update={
        "venue": "International Conference on Learning Representations (ICLR)",
        "code_url": "https://github.com/author/repo",
    }), settings.topics, **scoring)
    assert 0 <= older.score < newer.score < better.score <= 100
    assert better.score - newer.score == pytest.approx(20)
    assert better.category == "llm_agents"
    assert {"tool calling", "memory"} <= set(better.tags)


@pytest.mark.parametrize(("status", "content", "error"), [
    (200, b"<html>not a PDF</html>", "signature"),
    (204, b"", "HTTP 204"),
    (206, b"%PDF-", "HTTP 206"),
])
def test_pdf_checks_status_and_magic_before_archival(settings, status, content, error):
    paper = Paper(title="A paper", source="openalex", pdf_url="https://example.org/one.pdf")
    adapter = LocalDriveAdapter(settings.paths)
    with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(status, content=content))) as client:
        with pytest.raises(PDFDownloadError, match=error):
            download_pdf(client, adapter, paper)
    assert not settings.paths.gdrive_dir.exists()


def test_formal_run_merges_and_resumes_valid_pdf_and_exports_pending_note(settings):
    calls = {"pdf": 0, "metadata": 0}
    today = date(2026, 9, 15)
    settings.screening.min_score = 0

    def fetch(req):
        if req.url.host == "api.openalex.org":
            calls["metadata"] += 1
            return httpx.Response(200, json={"results": [_work(2026, citations=100 * calls["metadata"])]})
        assert req.url == httpx.URL("https://example.org/one.pdf")
        calls["pdf"] += 1
        return httpx.Response(200, content=b"%PDF-1.7\ncontents")

    options = BackfillOptions(years=1, target=1, topic="llm_agents", skip_s2=True)
    with httpx.Client(transport=httpx.MockTransport(fetch)) as client:
        pipeline = BackfillPipeline(settings, client, LocalDriveAdapter(settings.paths))
        first = pipeline.run(options, today=today)
        second = pipeline.run(options, today=today)

    assert calls == {"pdf": 1, "metadata": 2}
    assert (first.audit.inserted_count, first.audit.duplicate_count, first.audit.pdf_download_count) == (1, 0, 1)
    assert (second.audit.inserted_count, second.audit.duplicate_count, second.audit.pdf_download_count) == (0, 1, 0)
    with closing(connect(settings.paths.sqlite_path)) as conn:
        paper = get_paper(conn, 1)
        assert paper.citation_count == 200
        records = conn.execute("SELECT status, fetched_count, inserted_count, duplicate_count, pdf_download_count FROM ingestion_runs ORDER BY id")
        assert [tuple(row) for row in records] == [("completed", 1, 1, 0, 1), ("completed", 1, 0, 1, 0)]
    assert Path(paper.pdf_path).read_bytes() == b"%PDF-1.7\ncontents"
    assert Path(paper.pdf_path).is_relative_to(settings.paths.gdrive_dir)
    assert Path(paper.obsidian_note_path).is_relative_to(settings.paths.obsidian_dir)
    text = Path(paper.obsidian_note_path).read_text(encoding="utf-8")
    assert yaml.safe_load(text.split("---\n", 2)[1])["summary_status"] == "pending"
    assert "## 核心方法\n\n待补充" in text
    assert "## 英文摘要\n\nAgents use tools." in text


def test_cli_dry_run_does_not_open_database_or_create_exports(project_root, settings, monkeypatch):
    monkeypatch.setattr(config, "PROJECT_ROOT", project_root)
    path = settings.paths.sqlite_path
    path.parent.mkdir()
    path.write_bytes(b"do not even open this existing database")
    names_before = {file.relative_to(project_root) for file in project_root.rglob("*")}
    calls = []

    def fetch(req):
        calls.append(req.url.host)
        return httpx.Response(200, json={"results": [_work(date.today().year), _work(date.today().year)]})

    with TextIOWrapper(BytesIO(), encoding="gbk") as output, monkeypatch.context() as capture:
        capture.setattr("sys.stdout", output)
        with httpx.Client(transport=httpx.MockTransport(fetch)) as client:
            code = cli.main(["backfill", "--years", "1", "--target", "1", "--topic", "llm_agents", "--dry-run", "--skip-s2"], client=client)
        output.flush()
        out = output.buffer.getvalue().decode("utf-8")
    assert code == 0
    assert calls == ["api.openalex.org"]
    assert "只读干跑" in out and "候选去重合并 1 条" in out
    assert "llm_agents 1/1" in out and "Top 10" in out
    assert "LLM agents with tool calling π₀" in out
    assert names_before == {file.relative_to(project_root) for file in project_root.rglob("*")}
    assert path.read_bytes() == b"do not even open this existing database"


def test_optional_source_failure_is_audited_and_import_continues(settings, monkeypatch):
    today = date(2026, 9, 15)
    monkeypatch.setattr("arpdex.fetchers.http.time.sleep", lambda _: None)

    def fetch(req):
        if req.url.host == "api.openalex.org":
            work = _work(2026)
            work["best_oa_location"] = None
            return httpx.Response(200, json={"results": [work]})
        assert req.url.host == "api.semanticscholar.org"
        return httpx.Response(429)

    with httpx.Client(transport=httpx.MockTransport(fetch)) as client:
        result = BackfillPipeline(settings, client, LocalDriveAdapter(settings.paths)).run(
            BackfillOptions(years=1, target=1, topic="llm_agents"), today=today,
        )
    assert result.audit.status == "partial" and result.audit.inserted_count == 1
    assert result.audit.error == "Semantic Scholar: HTTP 429"
    with closing(connect(settings.paths.sqlite_path)) as conn:
        assert conn.execute("SELECT error FROM ingestion_runs").fetchone()[0] == result.audit.error


def _work(year: int, citations: int = 100) -> dict:
    return {
        "id": "https://openalex.org/W1000", "title": "LLM agents with tool calling π₀",
        "publication_date": f"{year}-01-02", "doi": "https://doi.org/10.1234/paper",
        "primary_location": {"source": {"display_name": "ICLR"}},
        "authorships": [{"author": {"display_name": "A Author"}}],
        "abstract_inverted_index": {"Agents": [0], "use": [1], "tools.": [2]},
        "best_oa_location": {"pdf_url": "https://example.org/one.pdf"}, "cited_by_count": citations,
    }
