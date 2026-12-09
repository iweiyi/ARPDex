from __future__ import annotations

import json
import re
import runpy
from contextlib import closing
from datetime import UTC, date, datetime, timedelta
from email import policy
from email.parser import BytesParser
from email.utils import format_datetime
from pathlib import Path, PurePosixPath
from urllib.parse import parse_qs

import httpx
import pytest
from pydantic import SecretStr

from arpdex import cli, config
from arpdex.config import BudgetSettings, Credentials
from arpdex.db import connect, initialize_database
from arpdex.drive_api import FOLDER_MIME_TYPE, DriveAPIError
from arpdex.llm.router import LLMProvider, LLMResult, LLMRouter
from arpdex.fetchers import http as academic_http
from arpdex.models import AcademicCallLog, LLMUsage, Paper, StorageCallLog
from arpdex.pipelines.cloud_sync import CLOUD_STATE_PATH, CloudState, DailyManifest, ProcessedPaper
from arpdex.pipelines.daily import DailyPipeline
from arpdex.pipelines.pdf import PDFDownloadError, download_pdf
from arpdex.storage import GoogleDriveAPIAdapter, LocalDriveAdapter

PDF = b"%PDF-1.7\nFake PDF bytes"


def _credentials() -> Credentials:
    return Credentials(
        google_drive_client_id="mock-client", google_drive_client_secret=SecretStr("mock-secret"),
        google_drive_refresh_token=SecretStr("mock-refresh"), google_drive_root_folder_id="mock-root",
    )


class DriveMock:
    def __init__(self, *, expire_first_upload: bool = False):
        self.token_calls = 0
        self.files = {}
        self.folder_list_calls = []
        self.uploads = []
        self.expire_first_upload = expire_first_upload
        self.denied = None

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.host == "oauth2.googleapis.com":
            assert request.method == "POST" and request.url.path == "/token"
            assert parse_qs(request.content.decode()) == {
                "grant_type": ["refresh_token"], "client_id": ["mock-client"],
                "client_secret": ["mock-secret"], "refresh_token": ["mock-refresh"],
            }
            self.token_calls += 1
            return httpx.Response(200, json={"access_token": f"token-{self.token_calls}", "expires_in": 3600})
        assert request.url.host == "www.googleapis.com"
        assert request.headers["Authorization"] == f"Bearer token-{self.token_calls}"

        if request.url.path.startswith("/upload/"):
            return self._upload(request)
        if request.url.params.get("alt") == "media":
            identifier = request.url.path.rsplit("/", 1)[-1]
            if identifier not in self.files:
                return httpx.Response(404)
            return httpx.Response(200, content=self.files[identifier][1])
        assert request.url.path == "/drive/v3/files"
        if request.method == "POST":
            data = json.loads(request.content)
            assert data["mimeType"] == FOLDER_MIME_TYPE
            identifier = self._create(data, None)
            return httpx.Response(200, json={"id": identifier})

        assert request.method == "GET"
        query = request.url.params["q"]
        if "name contains " in query:
            parent, prefix = re.search(r"'([^']+)' in parents and name contains '([^']+)'", query).groups()
            return httpx.Response(200, json={"files": [
                {"id": identifier, "name": metadata["name"]} for identifier, (metadata, _) in self.files.items()
                if metadata["parents"] == [parent] and metadata["name"].startswith(prefix)
            ]})
        parent, name, operator = re.fullmatch(
            r"'([^']+)' in parents and name = '((?:\\.|[^'])*)' and trashed = false and mimeType (!?=) 'application/vnd.google-apps.folder'",
            query,
        ).groups()
        name = name.replace("\\'", "'")
        if operator == "=":
            self.folder_list_calls.append((parent, name))
        matches = [
            {"id": identifier} for identifier, (metadata, _) in self.files.items()
            if metadata["parents"] == [parent] and metadata["name"] == name
            and (metadata["mimeType"] == FOLDER_MIME_TYPE) == (operator == "=")
        ]
        return httpx.Response(200, json={"files": matches[:1]})

    def _create(self, metadata, binary):
        identifier = f"mock-file-{len(self.files) + 1}"
        self.files[identifier] = (metadata, binary)
        return identifier

    def _upload(self, request):
        assert request.url.params["uploadType"] == "multipart"
        assert request.headers["content-type"].startswith("multipart/related; boundary=")
        assert int(request.headers["content-length"]) == len(request.content)
        parser = BytesParser(policy=policy.default)
        message = parser.parsebytes(b"Content-Type: " + request.headers["content-type"].encode() + b"\r\n\r\n" + request.content)
        metadata, media = message.iter_parts()
        data = json.loads(metadata.get_payload(decode=True))
        binary = media.get_payload(decode=True)
        if self.expire_first_upload:
            self.expire_first_upload = False
            self.denied = request.content
            return httpx.Response(401, json={"error": "expired"})
        if self.denied is not None:
            assert self.denied == request.content
            self.denied = None
        if request.method == "POST":
            identifier = self._create(data, binary)
        else:
            assert request.method == "PATCH" and "parents" not in data
            identifier = request.url.path.rsplit("/", 1)[-1]
            old, _ = self.files[identifier]
            self.files[identifier] = (old | data, binary)
        self.uploads.append((request.method, identifier, data["name"], binary))
        return httpx.Response(200, json={"id": identifier})


def test_drive_archival_refreshes_401_and_updates_existing_names(tmp_path):
    drive = DriveMock(expire_first_upload=True)
    pdf = tmp_path / "local.pdf"
    pdf.write_bytes(PDF)
    paper = Paper(
        title="Researcher's path", source="arxiv", arxiv_id="2612.00001",
        published_date=date(2026, 12, 5), category="llm_agents",
    )
    with httpx.Client(transport=httpx.MockTransport(drive)) as client:
        adapter = GoogleDriveAPIAdapter(client, _credentials())
        first = adapter.archive_pdf(pdf, paper)
        pdf.write_bytes(PDF + b"\nupdated")
        assert adapter.archive_pdf(pdf, paper) == first
        assert adapter.write_obsidian_note(paper, "初次精读") == "ObsidianNotes/Papers/2026/2612.00001.md"
        assert adapter.write_obsidian_note(paper, "精读更新") == "ObsidianNotes/Papers/2026/2612.00001.md"
        assert adapter.write_sync_manifest("daily_manifest_test.json", {"papers": []}) == "SyncState/daily_manifest_test.json"
    assert first == "PDFs/2026/llm_agents/2026_unknown-author_Researcher's_path_2612.00001.pdf"
    assert drive.token_calls == 2
    assert len(drive.folder_list_calls) == len(set(drive.folder_list_calls)) == 7
    assert [operation[0] for operation in drive.uploads] == ["POST", "PATCH", "POST", "PATCH", "POST"]
    assert drive.uploads[0][1] == drive.uploads[1][1]
    assert drive.uploads[1][3] == PDF + b"\nupdated"
    assert drive.uploads[2][1] == drive.uploads[3][1] and drive.uploads[3][3].decode() == "精读更新"


def test_drive_token_failure_does_not_expose_response_credentials(tmp_path):
    def reject(request):
        assert request.url.host == "oauth2.googleapis.com"
        return httpx.Response(400, json={"error_description": "mock-refresh mock-secret"})

    with httpx.Client(transport=httpx.MockTransport(reject)) as client:
        adapter = GoogleDriveAPIAdapter(client, _credentials())
        with pytest.raises(DriveAPIError) as error:
            adapter.write_sync_manifest("test.json", {})
    assert str(error.value) == "Google OAuth HTTP 400"


def test_storage_audit_redacts_drive_credentials_signed_pdf_urls_and_local_paths(settings):
    db_path = settings.paths.sqlite_path
    initialize_database(db_path)
    drive = DriveMock(expire_first_upload=True)
    pdf_url = "https://papers.example/file.pdf?signature=" + "fixture-url-signature"
    pdf = settings.paths.gdrive_dir / "local-private-file.pdf"
    pdf.parent.mkdir()
    pdf.write_bytes(PDF)

    def respond(request):
        if request.url.host == "papers.example":
            if request.url.path.endswith("/bad.pdf"):
                return httpx.Response(200, content=b"invalid")
            if request.url.path.endswith("/offline.pdf"):
                raise httpx.ConnectError(f"request to {request.url} failed with local cache {pdf}", request=request)
            assert request.url == httpx.URL(pdf_url)
            return httpx.Response(200, content=PDF)
        return drive(request)

    paper = Paper(title="Synthetic Storage Audit", source="fixture", pdf_url=pdf_url)
    with httpx.Client(transport=httpx.MockTransport(respond)) as client, academic_http.academic_logging(db_path):
        adapter = GoogleDriveAPIAdapter(client, _credentials())
        adapter.archive_pdf(pdf, paper)
        adapter.write_sync_manifest("fixture-manifest.json", {"papers": []})
        assert adapter.drive.read_json(PurePosixPath("SyncState/fixture-manifest.json")) == {"papers": []}
        local = LocalDriveAdapter(settings.paths)
        download_pdf(client, local, paper)
        with pytest.raises(PDFDownloadError, match="invalid PDF signature"):
            download_pdf(client, local, paper.model_copy(update={"pdf_url": "https://papers.example/bad.pdf"}))
        with pytest.raises(httpx.ConnectError):
            download_pdf(client, local, paper.model_copy(update={"pdf_url": "https://papers.example/offline.pdf"}))

    with closing(connect(db_path)) as connection:
        rows = [dict(row) for row in connection.execute("SELECT * FROM external_api_logs ORDER BY id")]
    assert {row["source"] for row in rows} == {"Google Drive", "PDF Fetch"}
    assert {row["operation"] for row in rows} >= {"token_refresh", "list_files", "upload", "read_json", "download_pdf"}
    assert all((row["category"], row["origin"], row["run_uuid"]) == ("storage", "local", None) for row in rows)
    assert [row["status_code"] for row in rows if row["operation"] == "token_refresh"] == [200, 200]
    assert [tuple(row[key] for key in ("method", "status_code", "status", "error_type"))
            for row in rows if row["source"] == "PDF Fetch"] == [
        ("GET", 200, "ok", None), ("GET", 200, "error", "PDFDownloadError"), ("GET", None, "error", "ConnectError"),
    ]
    assert ("upload", 401, "error") in [(row["operation"], row["status_code"], row["status"]) for row in rows]
    for private in ("mock-refresh", "mock-secret", "mock-root", "token-1", "token-2", pdf.name, pdf_url, str(pdf)):
        assert private not in str(rows)


def test_drive_falls_back_to_resumable_when_multipart_is_too_large(tmp_path):
    class SizeLimitedDrive(DriveMock):
        def _upload(self, request):
            if request.url.params["uploadType"] == "multipart":
                assert request.method == "POST"
                return httpx.Response(413)
            if request.method == "POST":
                self.metadata = json.loads(request.content)
                assert request.headers["X-Upload-Content-Length"] == str(len(PDF))
                return httpx.Response(200, headers={
                    "Location": "https://www.googleapis.com/upload/drive/v3/files?uploadType=resumable&upload_id=abc",
                })
            assert request.method == "PUT"
            assert request.url.params["upload_id"] == "abc" and request.content == PDF
            identifier = self._create(self.metadata, request.content)
            return httpx.Response(200, json={"id": identifier})

    pdf = tmp_path / "example.pdf"
    pdf.write_bytes(PDF)
    drive = SizeLimitedDrive()
    with httpx.Client(transport=httpx.MockTransport(drive)) as client:
        adapter = GoogleDriveAPIAdapter(client, _credentials())
        locator = adapter.archive_pdf(pdf, Paper(title="Cloud paper", source="arxiv"))
    assert any(
        metadata["name"] == locator.rsplit("/", 1)[-1] and binary == PDF
        for metadata, binary in drive.files.values()
    )
    assert drive.token_calls == 1


def test_cloud_dry_run_needs_no_drive_credentials_or_upload(project_root, settings, monkeypatch):
    monkeypatch.setattr(config, "PROJECT_ROOT", project_root)
    monkeypatch.setattr(cli, "build_router", lambda *args, **kwargs: pytest.fail("dry-run created a paid model router"))

    def respond(request):
        if request.url.host == "rss.arxiv.org":
            return httpx.Response(200, text='<rss version="2.0"><channel/></rss>')
        assert request.url.host == "huggingface.co"
        return httpx.Response(200, json=[])

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        assert cli.main(["daily", "--storage", "gdrive-api", "--dry-run"], client=client) == 0
    assert not settings.paths.sqlite_path.exists()
    assert not settings.paths.gdrive_dir.exists() and not settings.paths.obsidian_dir.exists()


@pytest.mark.parametrize("partial", [False, True])
def test_cloud_daily_cli_uploads_portable_manifest_and_exits_zero(project_root, settings, monkeypatch, capsys, partial):
    monkeypatch.setattr(config, "PROJECT_ROOT", project_root)
    monkeypatch.setenv("DAILY_BUDGET_USD", "0.05" if partial else "2.0")
    google = _credentials()
    for key, value in google:
        if key.startswith("google_drive") and value is not None:
            monkeypatch.setenv(key.upper(), value.get_secret_value() if isinstance(value, SecretStr) else value)

    day = datetime.now(UTC).date() - timedelta(days=1)
    seen_documents = []

    class Model(LLMProvider):
        async def generate(self, *, model, request):
            if model == "deepseek-chat":
                return LLMResult(
                    text=json.dumps({"score": 95, "category": "llm_agents", "tags": ["LLM", "Tools", "Memory"]}),
                    usage=LLMUsage(estimated_cost_usd=0.1),
                )
            document = request.document_path
            assert document is not None and document.read_bytes() == PDF
            seen_documents.append(document)
            return LLMResult(document_used=True, text=json.dumps({
                "one_sentence": "云端精读概述", "research_question": "研究问题", "core_method": "核心方法",
                "key_experiments": "关键实验", "limitations_and_insights": "局限性", "related_topics": ["AI"],
            }))

    model = Model()
    monkeypatch.setattr(cli, "build_router", lambda supplied, **_: LLMRouter(supplied, {"deepseek": model, "gemini": model}))
    drive = DriveMock()

    def respond(request):
        if request.url.host in {"www.googleapis.com", "oauth2.googleapis.com"}:
            return drive(request)
        assert "Authorization" not in request.headers
        if request.url.host == "rss.arxiv.org":
            assert "cs.AI" in request.url.path.removeprefix("/rss/").split("+")
            published = format_datetime(datetime(day.year, day.month, day.day, 12, tzinfo=UTC))
            return httpx.Response(200, text=(
                '<rss version="2.0"><channel><item><link>https://arxiv.org/abs/2612.00001</link>'
                f"<title>Cloud Paper</title><description>Fresh input.</description><pubDate>{published}</pubDate>"
                "</item></channel></rss>"
            ))
        if request.url.host == "huggingface.co":
            assert request.url.params["date"] == day.isoformat()
            return httpx.Response(200, json=[])
        assert request.url == httpx.URL("https://arxiv.org/pdf/2612.00001.pdf")
        return httpx.Response(200, content=PDF)

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        assert cli.main(["daily", "--days", "1", "--storage", "gdrive-api"], client=client) == 0
    uploads = [name.rsplit(".", 1)[-1] for _, _, name, _ in drive.uploads]
    assert uploads == (["pdf", "json", "json"] if partial else ["pdf", "md", "json", "json"])
    _, _, filename, payload = drive.uploads[-2]
    manifest = DailyManifest.model_validate_json(payload)
    assert [item.task for item in manifest.llm_usage_logs] == ["screen", "deep_summary"]
    assert manifest.version == 2
    assert [item.operation for item in manifest.external_api_logs if isinstance(item, AcademicCallLog)] == ["latest", "daily"]
    storage_logs = [item for item in manifest.external_api_logs if isinstance(item, StorageCallLog)]
    assert {item.operation for item in storage_logs} >= {"token_refresh", "list_files", "upload", "download_pdf"}
    assert sum(item.operation == "upload" for item in storage_logs) == (1 if partial else 2)
    with closing(connect(settings.paths.sqlite_path)) as connection:
        assert [tuple(row) for row in connection.execute("""
            SELECT DISTINCT origin, run_uuid FROM external_api_logs WHERE category = 'storage'
        """)] == [("cloud", str(manifest.run_uuid))]
    state = CloudState.model_validate_json(drive.uploads[-1][-1])
    assert manifest.filename == filename and manifest.window_end == day
    assert filename.startswith(f"daily_manifest_{datetime.now(UTC).date()}_")
    entry, = manifest.papers
    assert entry.paper.title == "Cloud Paper"
    assert entry.paper.pdf_path is None and entry.paper.obsidian_note_path is None
    assert entry.pdf_relative_path == f"PDFs/{day.year}/llm_agents/{day.year}_unknown-author_Cloud_Paper_2612.00001.pdf"
    output = capsys.readouterr()
    if partial:
        assert seen_documents == []
        assert entry.paper.summary_status == "screened" and entry.note is None
        assert manifest.llm_usage_logs[-1].error_type == "BudgetExceededError"
        assert state.last_completed_utc_date is None and state.retry_from_utc_date == day
        assert "部分完成" in output.err and "BudgetExceededError" in output.err
    else:
        assert len(seen_documents) == 1 and not seen_documents[0].exists()
        assert entry.paper.summary_status == "summarized"
        assert entry.note.one_sentence == "云端精读概述" and entry.note.source_version == "deep-pdf"
        assert entry.pdf_relative_path.encode() in drive.uploads[1][3]
        assert state.last_completed_utc_date == day
        assert [(key.arxiv_id, key.status) for key in state.processed_keys] == [("2612.00001", "summarized")]
    assert f"SyncState/{filename}" in output.out
    assert not settings.paths.gdrive_dir.exists() and not settings.paths.obsidian_dir.exists()


def test_drive_read_json_missing_and_overwrite():
    drive = DriveMock()
    with httpx.Client(transport=httpx.MockTransport(drive)) as client:
        adapter = GoogleDriveAPIAdapter(client, _credentials())
        assert adapter.drive.read_json(CLOUD_STATE_PATH) is None
        assert not drive.files
        adapter.write_sync_manifest(CLOUD_STATE_PATH.name, {"attempt": 1})
        assert adapter.drive.read_json(PurePosixPath("SyncState/absent.json")) is None
        assert adapter.drive.read_json(CLOUD_STATE_PATH) == {"attempt": 1}
        adapter.write_sync_manifest(CLOUD_STATE_PATH.name, {"attempt": 2})
        assert adapter.drive.read_json(CLOUD_STATE_PATH) == {"attempt": 2}
    assert [upload[0] for upload in drive.uploads] == ["POST", "PATCH"]


def test_oauth_setup_requests_per_file_scope():
    script = Path(__file__).resolve().parents[1] / "scripts" / "setup_gdrive_oauth.py"
    assert runpy.run_path(str(script))["DRIVE_SCOPE"] == "https://www.googleapis.com/auth/drive.file"


def test_oauth_setup_rejects_a_grant_with_legacy_full_drive_scope(monkeypatch, capsys):
    script = Path(__file__).resolve().parents[1] / "scripts" / "setup_gdrive_oauth.py"
    main = runpy.run_path(str(script))["main"]
    make_client = httpx.Client

    def respond(request):
        assert request.url.host == "oauth2.googleapis.com"
        return httpx.Response(200, json={
            "scope": "https://www.googleapis.com/auth/drive.file https://www.googleapis.com/auth/drive",
            "refresh_token": "test-only-value",
        })

    monkeypatch.setattr("sys.argv", [str(script)])
    monkeypatch.setitem(main.__globals__, "receive_code", lambda *_: ("code", "http://127.0.0.1:1234/"))
    monkeypatch.setitem(main.__globals__, "desktop_credentials", lambda *_: ("test-client", "test-secret"))
    monkeypatch.setattr(httpx, "Client", lambda **_: make_client(transport=httpx.MockTransport(respond)))
    assert main() == 1
    err = capsys.readouterr().err
    assert "drive.file" in err and "test-only-value" not in err


def test_cloud_state_matches_identity_and_keeps_manual_scan_gaps():
    end = date(2026, 12, 7)
    state = CloudState(last_completed_utc_date=end - timedelta(days=10), processed_keys=[
        ProcessedPaper(arxiv_id="2612.00001", doi="10.1000/paper", normalized_title="indexed paper",
                       status="summarized", processed_utc_date=end),
    ])
    incoming = [
        Paper(title="Title updated", source="arxiv", arxiv_id="2612.00001v2"),
        Paper(title="From a different index", source="index", doi="https://doi.org/10.1000/PAPER"),
        Paper(title="Indexed paper!", source="index"),
        Paper(title="Indexed paper", source="arxiv", arxiv_id="2612.00002"),
    ]
    assert state.unseen(incoming) == [incoming[-1]]
    state.finish_window(end, end, complete=True, exact_window=True)
    assert state.last_completed_utc_date == end - timedelta(days=10)
    state.retry_from_utc_date = state.last_completed_utc_date
    start = state.window_start(end, end)
    assert start == end - timedelta(days=6)
    state.finish_window(start, end, complete=True, exact_window=False)
    assert state.last_completed_utc_date == end and state.retry_from_utc_date is None
    assert state.window_start(end + timedelta(days=1), end + timedelta(days=1)) == end


@pytest.mark.asyncio
async def test_cloud_runner_restores_daily_spend_and_deduplicates_with_capped_catchup(settings, monkeypatch):
    monkeypatch.setattr(academic_http.RateLimit, "wait", lambda self: None)
    run_day = datetime.now(UTC).date()
    end = run_day - timedelta(days=1)
    drive = DriveMock()
    hf_dates = []
    new_paper = False
    provider_calls = []

    class Model(LLMProvider):
        async def generate(self, *, model, request):
            provider_calls.append(model)
            return LLMResult(
                text=json.dumps({"score": 40, "category": "llm_agents", "tags": ["one", "two", "three"]}),
                usage=LLMUsage(input_tokens=10, output_tokens=5, estimated_cost_usd=1.0),
            )

    def respond(request):
        if request.url.host in {"www.googleapis.com", "oauth2.googleapis.com"}:
            return drive(request)
        if request.url.host == "oaipmh.arxiv.org":
            assert request.url.params["from"] == (end - timedelta(days=6)).isoformat()
            return httpx.Response(200, text='<OAI-PMH xmlns="http://www.openarchives.org/OAI/2.0/"><error code="noRecordsMatch"/></OAI-PMH>')
        if request.url.host == "rss.arxiv.org":
            return httpx.Response(200, text='<rss version="2.0"><channel/></rss>')
        hf_dates.append(request.url.params["date"])
        papers = [{"paper": {"id": "2612.00001", "title": "Low rating"}}]
        if new_paper:
            papers.append({"paper": {"id": "2612.00002", "title": "Newly indexed paper"}})
        return httpx.Response(200, json=papers)

    settings = settings.model_copy(update={"budget": BudgetSettings(daily_usd_limit=1.0)})
    model = Model()
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        storage = GoogleDriveAPIAdapter(client, _credentials())
        storage.write_sync_manifest(CLOUD_STATE_PATH.name, CloudState(processed_keys=[
            ProcessedPaper(arxiv_id="2612.00002", normalized_title="newly indexed paper",
                           status="summarized", processed_utc_date=run_day - timedelta(days=45)),
        ]).model_dump(mode="json"))
        first = await DailyPipeline(settings, client, LLMRouter(settings, {"deepseek": model}), storage).run(today=end)
        assert first.status == "completed" and first.screened == 1
        state = CloudState.model_validate(storage.drive.read_json(CLOUD_STATE_PATH))
        assert [(key.arxiv_id, key.status) for key in state.processed_keys] == [("2612.00001", "screened_below_threshold")]
        state.last_completed_utc_date = end - timedelta(days=10)
        storage.write_sync_manifest(CLOUD_STATE_PATH.name, state.model_dump(mode="json"))

        new_paper = True
        second_paths = settings.paths.model_copy(update={"sqlite_path": settings.paths.sqlite_path.with_name("new-runner.db")})
        second_settings = settings.model_copy(update={"paths": second_paths})
        storage = GoogleDriveAPIAdapter(client, _credentials())
        second = await DailyPipeline(
            second_settings, client, LLMRouter(second_settings, {"deepseek": model}), storage,
        ).run(today=end)
        assert second.start == end - timedelta(days=6)
        assert second.status == "partial" and second.budget_exceeded
        assert second.screened == 0 and [paper.arxiv_id for paper in second.papers] == ["2612.00002"]
        assert provider_calls == ["deepseek-chat"]
        assert hf_dates == [end.isoformat()] + [
            (end - timedelta(days=delta)).isoformat() for delta in range(6, -1, -1)
        ]
        second_manifest = DailyManifest.model_validate(storage.drive.read_json(PurePosixPath(second.manifest_path)))
        assert [item.error_type for item in second_manifest.llm_usage_logs] == ["BudgetExceededError"]
        assert second_manifest.papers[0].paper.summary_status == "pending"
        state = CloudState.model_validate(storage.drive.read_json(CLOUD_STATE_PATH))
        assert state.last_completed_utc_date == end - timedelta(days=10)
        assert state.retry_from_utc_date == second.start
    with closing(connect(second_paths.sqlite_path)) as connection:
        assert [tuple(row) for row in connection.execute(
            "SELECT origin, status, estimated_cost_usd FROM llm_usage_logs ORDER BY id"
        )] == [("cloud", "ok", 1.0), ("cloud", "error", None)]


@pytest.mark.asyncio
async def test_all_sources_failed_keeps_watermark_and_uploads_error_logs(settings):
    drive = DriveMock()
    day = date(2026, 12, 4)
    scanned = []

    def respond(request):
        if request.url.host in {"www.googleapis.com", "oauth2.googleapis.com"}:
            return drive(request)
        scanned.append(request.url.host)
        return httpx.Response(403)

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        adapter = GoogleDriveAPIAdapter(client, _credentials())
        before = CloudState(last_completed_utc_date=day - timedelta(days=3))
        adapter.write_sync_manifest(CLOUD_STATE_PATH.name, before.model_dump(mode="json"))
        result = await DailyPipeline(settings, client, LLMRouter(settings, {}), adapter).run(today=day, exact_window=True)
        assert result.status == "failed" and result.start == day
        assert scanned == ["rss.arxiv.org", "oaipmh.arxiv.org", "huggingface.co"]
        manifest = DailyManifest.model_validate(adapter.drive.read_json(PurePosixPath(result.manifest_path)))
        assert not manifest.papers and not manifest.llm_usage_logs
        assert [item.status_code for item in manifest.external_api_logs if isinstance(item, AcademicCallLog)] == [403, 403, 403]
        after = CloudState.model_validate(adapter.drive.read_json(CLOUD_STATE_PATH))
        assert after.last_completed_utc_date == before.last_completed_utc_date and after.retry_from_utc_date == day
