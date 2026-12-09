"""Smoke-test the local and Showcase APIs with synthetic data and no credentials."""

from __future__ import annotations

import shutil
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from arpdex.api.main import create_app
from arpdex.config import load_settings
from arpdex.db import connect, import_cloud_call_logs, initialize_database, insert_paper, save_paper_note
from arpdex.models import AcademicCallLog, LLMCallLog, Paper, PaperNote


LOGS = "/api/dashboard/api-logs"
SEARCH_TERM = "quartz"
NOTE_TEXT = "Synthetic results from a controlled dataset."


def seed_database(db_path: Path, archive_dir: Path) -> int:
    archive_dir.mkdir()
    pdf = archive_dir / "synthetic-paper.pdf"
    pdf.write_bytes(b"%PDF-1.7\nSynthetic smoke-test fixture\n")
    initialize_database(db_path)
    with closing(connect(db_path)) as connection, connection:
        paper_id = insert_paper(connection, Paper(
            title="Quartz retrieval benchmark", abstract="An offline retrieval comparison.",
            source="fixture", pdf_path=str(pdf), summary_status="summarized",
        ))
        insert_paper(connection, Paper(title="Unrelated survey", source="fixture"))
        save_paper_note(connection, paper_id, PaperNote(
            source_version="smoke", language="en", one_sentence=NOTE_TEXT,
        ))
        import_cloud_call_logs(
            connection, "smoke-run",
            llm=[
                LLMCallLog(
                    created_at=timestamp, task="screen", provider="fixture-model", model="synthetic",
                    status="ok", input_tokens=4, output_tokens=2, estimated_cost_usd=0.25,
                )
                for timestamp in (datetime(2025, 1, 2, 8, tzinfo=UTC), datetime(2025, 3, 5, 8, tzinfo=UTC))
            ],
            academic=[
                AcademicCallLog(
                    created_at=timestamp, source="fixture-index", operation="search",
                    method="GET", status="ok", status_code=200, duration_ms=5,
                )
                for timestamp in (
                    datetime(2024, 12, 31, 12, tzinfo=UTC),
                    datetime(2025, 1, 2, 12, tzinfo=UTC),
                    datetime(2025, 1, 3, 12, tzinfo=UTC),
                )
            ],
        )
    return paper_id


def get_json(client: TestClient, path: str, **params: str) -> dict:
    response = client.get(path, params=params)
    assert response.status_code == 200, f"GET {response.request.url} returned {response.status_code}"
    return response.json()


def check_log_periods(client: TestClient) -> None:
    for granularity, period, expected_llm, expected_academic in (
        ("day", "2025-01-02", 1, 1), ("month", "2025-01", 1, 2), ("year", "2025", 2, 2),
    ):
        baseline = get_json(client, LOGS, granularity=granularity)
        assert baseline["total"] == 5, f"{granularity}: unfiltered log count"
        timeline = {row["period"]: row for row in baseline["timeline"]}
        assert len(timeline) > 1 and period in timeline, f"{granularity}: timeline buckets"
        bucket = timeline[period]
        assert (bucket["llm_calls"], bucket["academic_calls"]) == (expected_llm, expected_academic), period
        assert bucket["total_calls"] == expected_llm + expected_academic, period
        selected = get_json(client, LOGS, granularity=granularity, period=bucket["period"])
        assert selected["timeline"] == baseline["timeline"], f"{period}: selecting details changed the timeline"
        assert selected["total"] == len(selected["items"]) == bucket["total_calls"], f"{period}: linked log count"
        assert all(item["created_at"].startswith(period) for item in selected["items"]), f"{period}: linked log dates"
        assert sum(item["kind"] == "llm" for item in selected["items"]) == expected_llm, f"{period}: linked log kind"


def check_showcase_boundary(client: TestClient, paper_path: str) -> None:
    for path in ("/api/config", "/api/tasks", LOGS, f"{paper_path}/pdf"):
        response = client.get(path)
        assert response.status_code == 403, f"Showcase GET {path} returned {response.status_code}"
    writes = [
        ("PATCH", paper_path, {"read_status": "read"}),
        ("PATCH", "/api/config/topics", {"screening": {"min_score": 55}}),
        ("POST", f"{paper_path}/resummarize", {}),
        ("POST", "/api/trends/report", {}),
        *[("POST", f"/api/tasks/{task}", {}) for task in (
            "backfill", "daily", "summarize", "sync-cloud", "sync-venues", "index-embeddings",
        )],
    ]
    for method, path, payload in writes:
        response = client.request(method, path, json=payload)
        assert response.status_code == 403, f"Showcase {method} {path} returned {response.status_code}"


def check_edition(client: TestClient, edition: str, paper_id: int) -> None:
    showcase = edition == "showcase"
    assert get_json(client, "/api/health")["status"] == "ok", f"{edition}: health"
    capabilities = get_json(client, "/api/capabilities")
    assert capabilities["edition"] == edition and capabilities["read_only"] is showcase, f"{edition}: capabilities"
    assert capabilities["features"]["api_logs"] is (not showcase), f"{edition}: log access"
    assert set(capabilities["available_providers"]) <= {"ollama"}, f"{edition}: unexpected configured providers"

    items = get_json(client, "/api/papers", q=SEARCH_TERM)["items"]
    assert [item["id"] for item in items] == [paper_id], f"{edition}: keyword search"
    paper_path = f"/api/papers/{paper_id}"
    detail = get_json(client, paper_path)
    assert detail["paper"]["id"] == paper_id and detail["note"]["one_sentence"] == NOTE_TEXT, f"{edition}: paper detail"
    assert items[0]["pdf_exists"] is detail["pdf_exists"] is (not showcase), f"{edition}: archived PDF visibility"
    if showcase:
        check_showcase_boundary(client, paper_path)
    else:
        check_log_periods(client)


def reject_external_http(*_args, **_kwargs) -> None:
    raise AssertionError("The smoke test must not make external HTTP requests")


def main() -> None:
    fixture = Path(__file__).resolve().parents[1] / "tests/fixtures/topics.yaml"
    with (
        TemporaryDirectory(prefix="arpdex-smoke-") as temp,
        patch.object(httpx.HTTPTransport, "handle_request", reject_external_http),
        patch.object(httpx.AsyncHTTPTransport, "handle_async_request", reject_external_http),
    ):
        root = Path(temp)
        config_path = root / "config/topics.yaml"
        config_path.parent.mkdir()
        shutil.copyfile(fixture, config_path)
        opensource, showcase = (
            load_settings(root, environ={
                "APP_EDITION": edition, "DRIVE_ENABLED": "false", "OBSIDIAN_ENABLED": "false",
            })
            for edition in ("opensource", "showcase")
        )
        paper_id = seed_database(opensource.paths.sqlite_path, opensource.paths.gdrive_dir)
        for settings in (opensource, showcase):
            app = create_app(settings, embedder_factory=lambda _settings, _allow_download: None)
            with TestClient(app) as client:
                check_edition(client, settings.edition, paper_id)
            print(f"{settings.edition} smoke checks passed.")


if __name__ == "__main__":
    main()
