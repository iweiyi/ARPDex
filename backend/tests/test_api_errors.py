from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from arpdex.api.main import create_app
from arpdex.config import BudgetSettings
from arpdex.db import connect, insert_paper
from arpdex.models import Paper


def test_request_errors_keep_top_level_detail_and_add_stable_codes(settings):
    with TestClient(create_app(settings)) as client:
        for path, detail, code, params in (
            ("/api/papers/23", "paper not found", "PAPER_NOT_FOUND", {"paper_id": 23}),
            ("/api/tasks/absent", "task not found", "TASK_NOT_FOUND", {"task_id": "absent"}),
        ):
            response = client.get(path)
            assert response.status_code == 404
            assert response.json() == {"detail": detail, "error_code": code, "error_params": params}
        unknown = client.post("/api/tasks/backfill", json={"topic": "absent"})
        assert unknown.status_code == 422
        assert unknown.json()["error_code"] == "UNKNOWN_TOPIC"
        assert unknown.json()["error_params"]["topic"] == "absent"
        assert isinstance(unknown.json()["detail"], str)
        invalid = client.get("/api/papers", params={"page": "not-a-number"})
        assert invalid.status_code == 422
        assert invalid.json() == {
            "detail": "Request validation failed",
            "error_code": "REQUEST_VALIDATION_FAILED",
            "error_params": {"fields": ["query.page"]},
        }
        assert client.get("/unknown-route").json() == {"detail": "Not Found"}
        disallowed = client.post("/api/health")
        assert disallowed.status_code == 405 and disallowed.headers["allow"] == "GET"
        schema = client.get("/openapi.json").json()
        validation = schema["paths"]["/api/papers"]["get"]["responses"]["422"]
        assert validation["content"]["application/json"]["schema"]["$ref"].endswith("/CodedErrorResponse")


@pytest.mark.parametrize(("expected_status", "error_code", "error_params"), [
    (400, "MISSING_API_KEY", {"api_key_env": "GEMINI_API_KEY"}),
    (502, "BUDGET_CALL_LIMIT_EXCEEDED", {"max_calls_per_run": 0}),
])
def test_resummarize_keeps_model_error_metadata(settings, expected_status, error_code, error_params):
    if expected_status == 502:
        settings.budget = BudgetSettings(daily_usd_limit=None, max_calls_per_run=0)
    with TestClient(create_app(settings)) as client:
        with closing(connect(settings.paths.sqlite_path)) as connection, connection:
            paper_id = insert_paper(connection, Paper(title="Summary error case", source="fixture"))
        response = client.post(f"/api/papers/{paper_id}/resummarize")
        assert response.status_code == expected_status
        assert isinstance(response.json()["detail"], str) and response.json()["detail"].isascii()
        assert response.json()["error_code"] == error_code
        assert response.json()["error_params"] == error_params
