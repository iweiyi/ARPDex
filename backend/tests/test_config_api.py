import httpx
import pytest
from pydantic import ValidationError

from arpdex.api.main import create_app
from arpdex.config import load_settings


def test_config_precedence_and_typed_overrides(project_root):
    with (project_root / ".env").open("a", encoding="utf-8") as dotenv:
        dotenv.write("SCREEN_MODEL=from-dotenv\nSCREEN_MIN_SCORE=65\nDEEPSEEK_API_KEY=dummy-key\n")
    config_path = project_root / "custom.yaml"
    config_path.write_text(
        (project_root / "config/topics.yaml").read_text(encoding="utf-8").replace("gemini-3.5-flash-lite", "from-yaml"),
        encoding="utf-8",
    )
    settings = load_settings(project_root, environ={"APP_TOPICS_FILE": "custom.yaml", "SCREEN_MODEL": "from-process"})

    assert settings.model_routes.screen.model == "from-process"
    assert settings.model_routes.deep_summary.model == "from-yaml"
    assert settings.model_routes.trend_report.model == "deepseek-reasoner"
    assert settings.screening.min_score == 65
    assert settings.paths.sqlite_path == project_root / "data/papers.db"
    assert settings.credentials.deepseek_api_key.get_secret_value() == "dummy-key"
    assert "credentials" not in settings.model_dump()
    assert "dummy-key" not in repr(settings)


def test_topics_json_can_replace_catalog(project_root):
    env = {"TOPICS_JSON": '{"custom":{"name":"自定义方向","keywords":["AI"],"arxiv_categories":["cs.AI"]}}'}
    assert list(load_settings(project_root, environ=env).topics) == ["custom"]


@pytest.mark.parametrize("env", [
    {"TITLE_SIMILARITY_THRESHOLD": "1.1"},
    {"SCREEN_MIN_SCORE": "90", "DEEP_SUMMARY_MIN_SCORE": "70"},
    {"FUZZY_TITLE_MIN_LENGTH": "true"},
    {"SCREEN_PROVIDER": "unknown"},
    {"SQLITE_PATH": " "},
    {"DAILY_BUDGET_USD": "0"},
    {"DAILY_BUDGET_USD": "-1"},
    {"DAILY_BUDGET_USD": "NaN"},
    {"DAILY_BUDGET_USD": "true"},
    {"MAX_CALLS_PER_RUN": "true"},
    {"MAX_CALLS_PER_RUN": "-1"},
    {"UNPRICED_BUDGET_POLICY": "unknown"},
])
def test_invalid_settings_are_rejected(project_root, env):
    with pytest.raises(ValidationError):
        load_settings(project_root, environ=env)


def test_sqlite_cannot_be_configured_inside_drive(project_root):
    with pytest.raises(ValueError, match="outside Google Drive"):
        load_settings(project_root, environ={"SQLITE_PATH": "other/../drive/SQLite/papers.db"})
    assert not (project_root / "drive").exists()


def test_daily_budget_override_and_null(project_root):
    assert load_settings(project_root, environ={}).budget.daily_usd_limit == 2.0
    assert load_settings(project_root, environ={"DAILY_BUDGET_USD": "0.25"}).budget.daily_usd_limit == 0.25
    assert load_settings(project_root, environ={"DAILY_BUDGET_USD": "null"}).budget.daily_usd_limit is None
    budget = load_settings(project_root, environ={
        "MAX_CALLS_PER_RUN": "0", "UNPRICED_BUDGET_POLICY": "block_when_budget_enabled",
    }).budget
    assert budget.max_calls_per_run == 0 and budget.unpriced_policy == "block_when_budget_enabled"
    defaults = load_settings(project_root, environ={"MAX_CALLS_PER_RUN": "null"}).budget
    assert defaults.max_calls_per_run is None and defaults.unpriced_policy == "allow_untracked"


@pytest.mark.asyncio
async def test_health_topics_and_local_cors(settings):
    assert not settings.paths.sqlite_path.exists()
    app = create_app(settings)
    transport = httpx.ASGITransport(app=app)
    async with app.router.lifespan_context(app), httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        health = await client.get("/api/health", headers={"Origin": "http://localhost:5173"})
        assert health.status_code == 200
        assert health.json() == {"status": "ok"}
        assert health.headers["access-control-allow-origin"] == "http://localhost:5173"
        denied = await client.get("/api/health", headers={"Origin": "https://unrelated.example"})
        assert "access-control-allow-origin" not in denied.headers
        response = await client.get("/api/config/topics")
        assert response.status_code == 200
        assert set(response.json()) == {"topics"}
        topics = response.json()["topics"]
        assert set(topics) == {"llm_agents", "nlp_reasoning_alignment", "ai_engineering_systems", "ai_general_top_venues"}
        assert topics["ai_general_top_venues"]["venues"] == ["NeurIPS", "ICML", "ICLR", "ACL", "EMNLP", "CVPR"]
        assert topics["ai_general_top_venues"]["arxiv_categories"] == ["cs.AI", "cs.CL", "cs.LG", "cs.CV"]

    assert settings.paths.sqlite_path.is_file()
    assert not settings.paths.obsidian_dir.exists()
    assert not settings.paths.gdrive_dir.exists()
