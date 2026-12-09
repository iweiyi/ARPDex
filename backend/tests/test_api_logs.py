import asyncio
import sqlite3
from contextlib import closing
from datetime import UTC, date, datetime

import httpx
import pytest
from fastapi.testclient import TestClient

from arpdex.api.main import create_app
from arpdex.db import connect, initialize_database
from arpdex.fetchers import http as academic_http
from arpdex.fetchers.huggingface import HuggingFaceClient


@pytest.mark.asyncio
async def test_academic_logs_capture_attempts_without_secrets(settings, monkeypatch):
    path = settings.paths.sqlite_path
    initialize_database(path)
    monkeypatch.setattr(academic_http.time, "sleep", lambda _seconds: None)
    attempts = []

    def respond(request):
        attempts.append(request)
        if len(attempts) == 1:
            raise httpx.ConnectError(f"credential from URL {request.url}", request=request)
        if len(attempts) == 2:
            return httpx.Response(503, text="sensitive-payload")
        return httpx.Response(200, json=[])

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        with academic_http.academic_logging(path):
            response = await asyncio.to_thread(
                academic_http.request, client, academic_http.RateLimit(0), "OpenAlex", "GET",
                "https://api.openalex.org/works?api_key=mock-sensitive-query",
                operation="works", headers={"Authorization": "Bearer mock-sensitive-header"},
            )
        assert response.status_code == 200
        assert await asyncio.to_thread(HuggingFaceClient(client).daily, date(2026, 12, 7)) == []

    with closing(connect(path)) as connection:
        rows = [dict(row) for row in connection.execute("SELECT * FROM external_api_logs ORDER BY id")]
    assert [(row["status_code"], row["status"], row["error_type"]) for row in rows] == [
        (None, "error", "ConnectError"), (503, "error", "HTTPStatusError"), (200, "ok", None),
    ]
    assert all(
        (row["source"], row["operation"], row["method"], row["origin"], row["run_uuid"])
        == ("OpenAlex", "works", "GET", "local", None) and row["duration_ms"] >= 0 for row in rows
    )
    assert "sensitive-" not in str(rows)

    def bad_log(*_args, **_kwargs):
        raise sqlite3.OperationalError("database busy")

    monkeypatch.setattr(academic_http, "record_external_call", bad_log)
    with httpx.Client(transport=httpx.MockTransport(respond)) as client, academic_http.academic_logging(path):
        assert HuggingFaceClient(client).daily(date(2026, 12, 7)) == []


def test_dashboard_api_log_periods_filters_pagination_and_budget(settings):
    path = settings.paths.sqlite_path
    initialize_database(path)
    today = datetime.now(UTC).date().isoformat()
    with closing(connect(path)) as connection, connection:
        connection.executemany("""
            INSERT INTO llm_usage_logs (created_at, task, provider, model, status, input_tokens, output_tokens,
                                        estimated_cost_usd, origin, status_code, duration_ms, error_type)
            VALUES (?, 'screen', ?, 'model', ?, 4, 2, ?, ?, ?, 18, ?)
        """, [
            ("2024-12-31 23:00:00", "deepseek", "ok", 0.2, "local", 200, None),
            ("2025-01-01 12:00:00", "gemini", "error", 0.3, "cloud", 200, "LLMProviderError"),
            ("2025-01-02 12:00:00", "deepseek", "ok", 0.4, "local", 200, None),
            (f"{today} 00:00:01", "deepseek", "ok", 2, "cloud", 200, None),
        ])
        connection.executemany("""
            INSERT INTO external_api_logs (created_at, source, operation, method, status_code, status,
                                           error_type, duration_ms, origin)
            VALUES (?, 'OpenAlex', 'works', 'GET', ?, ?, ?, 23, ?)
        """, [
            ("2025-01-01 13:00:00", 503, "error", "HTTPStatusError", "cloud"),
            ("2025-01-02 13:00:00", 200, "ok", None, "local"),
        ])
        connection.execute("""
            INSERT INTO external_api_logs (category, created_at, source, operation, method, status, status_code, duration_ms)
            VALUES ('storage', '2025-01-02 14:00:00', 'PDF Fetch', 'download_pdf', 'GET', 'ok', 200, 5)
        """)

    with TestClient(create_app(settings)) as client:
        overview_budget = client.get("/api/dashboard/overview").json()["budget"]
        assert overview_budget == {"daily_usd_limit": 2, "spent_today_usd": 2, "remaining_usd": 0, "exceeded": True}
        endpoint = "/api/dashboard/api-logs"
        day = client.get(endpoint, params={"period": "2025-01-01", "page_size": 1}).json()
        assert day["budget"] == overview_budget
        assert (day["total"], day["page"], day["page_size"]) == (2, 1, 1)
        assert day["total_pages"] == 2
        oversized = client.get(endpoint, params={"period": "2025-01-01", "page_size": 1, "page": 2**63})
        assert oversized.status_code == 200
        body = oversized.json()
        assert (body["total"], body["page"], body["page_size"], body["total_pages"], body["items"]) == (2, 2**63, 1, 2, [])
        assert [row["period"] for row in day["timeline"]] == sorted({today, "2025-01-02", "2025-01-01", "2024-12-31"}, reverse=True)
        assert day["items"] == [{
            "id": 1, "kind": "academic", "created_at": "2025-01-01 13:00:00", "origin": "cloud", "provider": "OpenAlex",
            "model_or_operation": "works", "task": None, "status": "error", "status_code": 503, "input_tokens": None,
            "output_tokens": None, "estimated_cost_usd": None, "duration_ms": 23, "error_type": "HTTPStatusError",
        }]
        other = client.get(endpoint, params={"period": "2025-01-01", "page_size": 1, "page": 2}).json()["items"]
        assert len(other) == 1 and other[0]["kind"] == "llm" and other[0]["provider"] == "gemini"
        month = client.get(endpoint, params={"granularity": "month", "period": "2025-01"}).json()
        january = next(row for row in month["timeline"] if row["period"] == "2025-01")
        assert january == {
            "period": "2025-01", "total_calls": 5, "llm_calls": 2, "academic_calls": 2, "storage_calls": 1, "ok_calls": 3,
            "error_calls": 2, "input_tokens": 8, "output_tokens": 4, "estimated_cost_usd": 0.7,
            "apis": ["OpenAlex", "PDF Fetch", "deepseek", "gemini"],
        }
        assert month["total"] == 5
        year = client.get(endpoint, params={"granularity": "year", "period": "2025", "kind": "academic",
                                             "provider": "openalex", "status": "error"}).json()
        assert year["total"] == 1 and year["timeline"][0]["period"] == "2025"
        assert year["timeline"][0]["apis"] == ["OpenAlex"] and year["timeline"][0]["llm_calls"] == 0
        storage = client.get(endpoint, params={"kind": "storage", "period": "2025-01-02"}).json()
        assert storage["total"] == storage["timeline"][0]["storage_calls"] == 1
        assert storage["timeline"][0]["academic_calls"] == storage["timeline"][0]["llm_calls"] == 0
        assert [(item["kind"], item["model_or_operation"]) for item in storage["items"]] == [("storage", "download_pdf")]
        llm = client.get(endpoint, params={"kind": "llm", "provider": "deepseek", "status": "ok"}).json()
        assert llm["total"] == 3 and all(item["provider"] == "deepseek" for item in llm["items"])
        for query in ({"period": "2025-02-29"}, {"granularity": "month", "period": "2025"}, {"page_size": 201}, {"page": 0}):
            assert client.get(endpoint, params=query).status_code == 422
