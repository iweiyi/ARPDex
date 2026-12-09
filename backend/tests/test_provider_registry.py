import json
from contextlib import closing
from pathlib import Path

import httpx
import pytest
import yaml
from pydantic import ValidationError

from arpdex import cli
from arpdex.api.main import create_app
from arpdex.config import Pricing, ProviderSettings, load_settings
from arpdex.db import connect, initialize_database
from arpdex.llm.providers.anthropic import AnthropicProvider
from arpdex.llm.providers.openai_compatible import OpenAICompatibleProvider
from arpdex.llm.router import LLMProviderError, LLMRequest, build_router


@pytest.mark.asyncio
async def test_openai_compatible_supports_custom_urls_and_unpriced_keyless_calls():
    def respond(request):
        assert request.url == httpx.URL("http://localhost:11434/v1/chat/completions")
        assert "authorization" not in request.headers
        payload = json.loads(request.content)
        assert payload["model"] == "local/instruct"
        assert payload["messages"][0] == {"role": "system", "content": "Review the paper."}
        assert "JSON" in payload["messages"][1]["content"]
        assert payload["response_format"] == {"type": "json_object"}
        return httpx.Response(200, json={
            "choices": [{"message": {"content": '{"score":90}'}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5},
        })

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        provider = OpenAICompatibleProvider(base_url="http://localhost:11434/v1/", client=client)
        result = await provider.generate(
            model="local/instruct", request=LLMRequest(prompt="Paper details.", system_prompt="Review the paper.", json_response=True),
        )
    assert json.loads(result.text) == {"score": 90}
    assert result.usage.input_tokens == 10 and result.usage.output_tokens == 5
    assert result.usage.estimated_cost_usd is None


@pytest.mark.asyncio
async def test_anthropic_messages_joins_text_blocks_and_tracks_usage():
    calls = 0

    def respond(request):
        nonlocal calls
        assert request.url == httpx.URL("https://api.anthropic.com/v1/messages")
        assert request.headers["x-api-key"] == "test-only" and request.headers["anthropic-version"]
        payload = json.loads(request.content)
        assert payload["system"] == "Summarize."
        assert payload["max_tokens"] > 0 and payload["model"] == "claude-test"
        assert "JSON" in payload["messages"][0]["content"]
        calls += 1
        return httpx.Response(200, json={
            "stop_reason": "end_turn",
            "content": [
                {"type": "text", "text": '{"score":'},
                {"type": "thinking", "thinking": "internal"},
                {"type": "text", "text": "87}" if calls == 1 else "87"},
            ],
            "usage": {"input_tokens": 10, "cache_read_input_tokens": 3, "output_tokens": 4},
        })

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        provider = AnthropicProvider("test-only", client=client, pricing=Pricing(input_per_million=2, output_per_million=3))
        request = LLMRequest(prompt="Paper.", system_prompt="Summarize.", json_response=True)
        result = await provider.generate(model="claude-test", request=request)
        assert json.loads(result.text) == {"score": 87}
        assert result.usage.estimated_cost_usd == pytest.approx((13 * 2 + 4 * 3) / 1_000_000)
        with pytest.raises(LLMProviderError) as invalid:
            await provider.generate(model="claude-test", request=request)
        assert invalid.value.usage == result.usage


@pytest.mark.asyncio
async def test_custom_registry_key_and_pricing_reach_router_and_usage_logs(project_root):
    path = project_root / "config" / "topics.yaml"
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    raw["providers"] = {
        "lab": {
            "protocol": "openai_compatible", "base_url": "https://lab.example/v1/",
            "api_key_env": "LAB_TOKEN", "pricing": {"input_per_million": 2, "output_per_million": 4},
        },
        "unpriced": {"protocol": "openai_compatible", "base_url": "https://lab.example/v1", "api_key_env": "LAB_TOKEN"},
    }
    raw["model_routes"]["screen"] = {"provider": "lab", "model": "custom"}
    raw["model_routes"]["trend_report"] = {"provider": "unpriced", "model": "another"}
    path.write_text(yaml.safe_dump(raw, allow_unicode=True), encoding="utf-8")
    with (project_root / ".env").open("a", encoding="utf-8") as dotenv:
        dotenv.write("LAB_TOKEN=placeholder-test-key\n")
    settings = load_settings(project_root, environ={})
    assert set(settings.providers) == {"lab", "unpriced", "deepseek", "gemini", "openai", "anthropic", "ollama"}
    assert settings.available_providers() == ["lab", "ollama", "unpriced"]
    assert "placeholder-test-key" not in repr(settings)
    initialize_database(settings.paths.sqlite_path)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(settings)), base_url="http://test",
    ) as api:
        response = await api.get("/api/config")
    assert response.status_code == 200 and "placeholder-test-key" not in response.text
    body = response.json()
    entries = {item["name"]: item for item in body["provider_credentials_status"]}
    assert set(entries) == set(settings.providers)
    assert entries["lab"] == {"name": "lab", "protocol": "openai_compatible", "api_key_env": "LAB_TOKEN", "configured": True}
    assert entries["ollama"]["api_key_env"] is None and entries["ollama"]["configured"] is True
    assert entries["anthropic"]["api_key_env"] == "ANTHROPIC_API_KEY" and entries["anthropic"]["configured"] is False
    assert body["credentials_status"]["deepseek_api_key"] is False

    def respond(request):
        assert request.headers["Authorization"] == "Bearer placeholder-test-key"
        assert request.url == httpx.URL("https://lab.example/v1/chat/completions")
        return httpx.Response(200, json={
            "choices": [{"message": {"content": "response"}}],
            "usage": {"prompt_tokens": 200, "completion_tokens": 100},
        })

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        router = build_router(settings, client=client)
        await router.generate("screen", LLMRequest(prompt="paper"))
        await router.generate("trend_report", LLMRequest(prompt="period"))

    with closing(connect(settings.paths.sqlite_path)) as connection:
        assert [tuple(row) for row in connection.execute(
            "SELECT provider, model, estimated_cost_usd, status_code FROM llm_usage_logs ORDER BY id"
        )] == [("lab", "custom", 0.0008, 200), ("unpriced", "another", None, 200)]
    with pytest.raises(ValidationError, match="unregistered provider"):
        load_settings(project_root, environ={"SCREEN_PROVIDER": "missing"})


def test_cloud_preflight_uses_effective_routes_and_storage(project_root, capsys, monkeypatch):
    path = project_root / "config/topics.yaml"
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    raw["providers"] = {
        "lab": {"protocol": "openai_compatible", "api_key_env": "LAB_TOKEN"},
        "proxy": {"protocol": "anthropic", "api_key_env": "ANTHROPIC_API_KEY"},
    }
    raw["model_routes"]["screen"] = {"provider": "lab", "model": "custom-screen"}
    raw["model_routes"]["deep_summary"] = {"provider": "proxy", "model": "custom-summary"}
    path.write_text(yaml.safe_dump(raw, allow_unicode=True), encoding="utf-8")
    env = {}
    monkeypatch.setattr(cli, "load_settings", lambda: load_settings(project_root, environ=env))
    command = ["check-cloud-prereqs"]
    assert cli.main([*command, "--storage", "gdrive-api", "--dry-run"]) == 0
    assert capsys.readouterr().out.strip() == "dry_run"

    assert cli.main([*command, "--storage", "local"]) == 3
    missing = capsys.readouterr()
    assert missing.out.strip() == "missing_secrets"
    assert "LAB_TOKEN" in missing.err and "ANTHROPIC_API_KEY" in missing.err
    assert not any(name in missing.err for name in ("GEMINI_API_KEY", "DEEPSEEK_API_KEY", "GOOGLE_DRIVE_"))

    env.update(LAB_TOKEN="fixture-lab-secret", ANTHROPIC_API_KEY="fixture-proxy-secret")
    assert cli.main([*command, "--storage", "local"]) == 0
    assert capsys.readouterr().out.strip() == "ready"
    env["DEEP_SUMMARY_PROVIDER"] = "ollama"
    env["ANTHROPIC_API_KEY"] = ""
    assert cli.main([*command, "--storage", "gdrive-api"]) == 3
    missing_drive = capsys.readouterr()
    assert missing_drive.out.strip() == "missing_secrets"
    assert "GOOGLE_DRIVE_REFRESH_TOKEN" in missing_drive.err and "ANTHROPIC_API_KEY" not in missing_drive.err
    assert "fixture-lab-secret" not in missing_drive.err

    for name in ("CLIENT_ID", "CLIENT_SECRET", "REFRESH_TOKEN", "ROOT_FOLDER_ID"):
        env[f"GOOGLE_DRIVE_{name}"] = "fixture-drive-value"
    assert cli.main([*command, "--storage", "gdrive-api"]) == 0
    ready = capsys.readouterr()
    assert ready.out.strip() == "ready" and "fixture-drive-value" not in ready.err
    assert not (project_root / "data").exists()


@pytest.mark.parametrize("override", [
    {"protocol": "unknown"}, {"base_url": "ftp://example.com"},
    {"base_url": "https://key@example.com/v1"}, {"base_url": "https://example.com/v1?key=secret"},
    {"api_key_env": "BAD-KEY"}, {"pricing": {"input_per_million": -1, "output_per_million": 1}},
    {"pricing": {"input_per_million": 1, "output_per_million": float("inf")}},
])
def test_provider_registry_rejects_invalid_definitions(override):
    with pytest.raises(ValidationError):
        ProviderSettings.model_validate({"protocol": "openai_compatible"} | override)


def test_opensource_template_uses_portable_settings(project_root):
    path = Path(__file__).resolve().parents[2] / "config" / "topics.opensource.yaml"
    if not path.is_file():
        path = path.with_name("topics.yaml")
    settings = load_settings(project_root, environ={"APP_TOPICS_FILE": str(path)})
    assert settings.edition == "opensource"
    assert not settings.integrations.obsidian_enabled and not settings.integrations.drive_enabled
    # Fixture dotenv overrides the paths. The template's stored defaults are relative.
    assert all(not Path(value).is_absolute() for value in yaml.safe_load(path.read_text(encoding="utf-8"))["paths"].values())
    assert settings.model_routes.screen.provider == "research_model"
