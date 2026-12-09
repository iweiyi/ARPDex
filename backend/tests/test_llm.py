import asyncio
from contextlib import closing
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from arpdex.config import BudgetSettings, Pricing
from arpdex.db import connect, initialize_database
from arpdex.llm.providers.deepseek import DeepSeekProvider
from arpdex.llm.providers.openai_compatible import OpenAICompatibleProvider
from arpdex.llm.router import BudgetExceededError, LLMProvider, LLMRequest, LLMResult, LLMRouter
from arpdex.models import LLMUsage


class FakeProvider(LLMProvider):
    async def generate(self, *, model, request):
        if request.prompt == "simulate failure":
            raise RuntimeError("secret error details")
        return LLMResult(text=model, usage=LLMUsage(input_tokens=12, output_tokens=5, estimated_cost_usd=0.0004))


@pytest.mark.asyncio
async def test_routes_and_usage_logging(settings):
    path = settings.paths.sqlite_path
    initialize_database(path)
    provider = FakeProvider()
    router = LLMRouter(settings, {"deepseek": provider, "gemini": provider})
    for task, model in (("screen", "deepseek-chat"), ("deep_summary", "gemini-3.5-flash-lite"), ("trend_report", "deepseek-reasoner")):
        result = await router.generate(task, LLMRequest(prompt="test"))
        assert result.text == model
    with pytest.raises(RuntimeError, match="secret error details"):
        await router.generate("screen", LLMRequest(prompt="simulate failure"))

    with closing(connect(path)) as connection:
        entries = connection.execute(
            """SELECT task, provider, model, status, input_tokens, output_tokens, estimated_cost_usd, error_type
               FROM llm_usage_logs ORDER BY id"""
        )
        assert [tuple(row) for row in entries] == [
            ("screen", "deepseek", "deepseek-chat", "ok", 12, 5, 0.0004, None),
            ("deep_summary", "gemini", "gemini-3.5-flash-lite", "ok", 12, 5, 0.0004, None),
            ("trend_report", "deepseek", "deepseek-reasoner", "ok", 12, 5, 0.0004, None),
            ("screen", "deepseek", "deepseek-chat", "error", None, None, None, "RuntimeError"),
        ]


@pytest.mark.asyncio
async def test_utc_budget_blocks_concurrent_routers_sharing_database(settings):
    settings.budget = BudgetSettings(daily_usd_limit=0.0004)
    path = settings.paths.sqlite_path
    initialize_database(path)
    yesterday = datetime.now(UTC).date() - timedelta(days=1)
    with closing(connect(path)) as connection, connection:
        connection.execute("""
            INSERT INTO llm_usage_logs (task, provider, model, status, estimated_cost_usd, created_at)
            VALUES ('screen', 'deepseek', 'model', 'ok', 100, ?)
        """, (yesterday.isoformat(),))

    provider = FakeProvider()
    routers = [LLMRouter(settings, {"deepseek": provider}) for _ in range(2)]
    results = await asyncio.gather(*[
        router.generate("screen", LLMRequest(prompt="test")) for router in routers
    ], return_exceptions=True)
    assert isinstance(results[0], LLMResult)
    assert isinstance(results[1], BudgetExceededError)
    with closing(connect(path)) as connection:
        assert tuple(connection.execute("""
            SELECT status, error_type, estimated_cost_usd, status_code FROM llm_usage_logs ORDER BY id DESC LIMIT 1
        """).fetchone()) == ("error", "BudgetExceededError", None, None)


@pytest.mark.asyncio
async def test_run_budget_logs_http_retry_then_blocks_next_attempt(settings, monkeypatch):
    settings.budget = BudgetSettings(daily_usd_limit=None, max_calls_per_run=1)
    initialize_database(settings.paths.sqlite_path)
    requests = []

    async def no_wait(_delay):
        pass

    def respond(request):
        requests.append(request)
        return httpx.Response(429)

    monkeypatch.setattr("arpdex.llm.providers.http.asyncio.sleep", no_wait)
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        router = LLMRouter(settings, {"deepseek": DeepSeekProvider("test-only", client=client)})
        with pytest.raises(BudgetExceededError) as failure:
            await router.generate("screen", LLMRequest(prompt="test"))
        assert failure.value.info.error_code == "BUDGET_CALL_LIMIT_EXCEEDED"
        assert failure.value.info.error_params == {"max_calls_per_run": 1}
    assert len(requests) == 1
    with closing(connect(settings.paths.sqlite_path)) as connection:
        assert [tuple(row) for row in connection.execute("""
            SELECT status, error_type, status_code FROM llm_usage_logs ORDER BY id
        """)] == [("error", "HTTPStatusError", 429), ("error", "BudgetExceededError", None)]


@pytest.mark.asyncio
async def test_priced_route_blocks_an_estimated_crossing_before_http(settings):
    settings.budget = BudgetSettings(daily_usd_limit=1.0)
    path = settings.paths.sqlite_path
    initialize_database(path)
    calls = []

    def respond(request):
        calls.append(request)
        return httpx.Response(200, json={
            "choices": [{"message": {"content": "ok"}}],
            "usage": {"prompt_tokens": 400, "completion_tokens": 8},
        })

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        provider = OpenAICompatibleProvider(client=client, pricing=Pricing(input_per_million=1000, output_per_million=0))
        router = LLMRouter(settings, {"deepseek": provider})
        first = await router.generate("screen", LLMRequest(prompt="short"))
        assert first.usage.estimated_cost_usd == 0.4
        with pytest.raises(BudgetExceededError, match="estimated request cost") as failure:
            await router.generate("screen", LLMRequest(prompt="长" * 200))
        assert failure.value.info.error_code == "BUDGET_DAILY_LIMIT_EXCEEDED"
        assert failure.value.info.error_params["remaining_usd"] == 0.6
    assert len(calls) == 1
    with closing(connect(path)) as connection:
        assert [tuple(row) for row in connection.execute("""
            SELECT status, error_type, estimated_cost_usd, status_code FROM llm_usage_logs ORDER BY id
        """)] == [("ok", None, 0.4, 200), ("error", "BudgetExceededError", None, None)]


@pytest.mark.asyncio
async def test_priced_retry_rechecks_remaining_budget(settings, monkeypatch):
    settings.budget = BudgetSettings(daily_usd_limit=1.0)
    path = settings.paths.sqlite_path
    initialize_database(path)
    calls = []

    async def no_wait(_delay):
        pass

    def respond(request):
        calls.append(request)
        with closing(connect(path)) as connection, connection:
            connection.execute("""
                INSERT INTO llm_usage_logs (task, provider, model, status, estimated_cost_usd)
                VALUES ('screen', 'auxiliary', 'model', 'ok', 0.8)
            """)
        return httpx.Response(429)

    monkeypatch.setattr("arpdex.llm.providers.http.asyncio.sleep", no_wait)
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        provider = OpenAICompatibleProvider(client=client, pricing=Pricing(input_per_million=1000, output_per_million=0))
        router = LLMRouter(settings, {"deepseek": provider})
        with pytest.raises(BudgetExceededError, match="estimated request cost") as failure:
            await router.generate("screen", LLMRequest(prompt="x" * 200))
        assert failure.value.info.error_code == "BUDGET_DAILY_LIMIT_EXCEEDED"
    assert len(calls) == 1
    with closing(connect(path)) as connection:
        assert [tuple(row) for row in connection.execute("""
            SELECT status_code, error_type FROM llm_usage_logs WHERE provider = 'deepseek' ORDER BY id
        """)] == [(429, "HTTPStatusError"), (None, "BudgetExceededError")]


@pytest.mark.parametrize(("limit", "policy", "allowed"), [
    (2.0, "allow_untracked", True),
    (2.0, "block_when_budget_enabled", False),
    (None, "block_when_budget_enabled", True),
])
@pytest.mark.asyncio
async def test_unpriced_policy_respects_daily_budget_and_keeps_cost_null(settings, limit, policy, allowed):
    settings.budget = BudgetSettings(daily_usd_limit=limit, unpriced_policy=policy)
    path = settings.paths.sqlite_path
    initialize_database(path)
    requests = []

    def respond(request):
        requests.append(request)
        return httpx.Response(200, json={
            "choices": [{"message": {"content": "ok"}}],
            "usage": {"prompt_tokens": 9, "completion_tokens": 1},
        })

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        router = LLMRouter(settings, {"deepseek": OpenAICompatibleProvider(client=client)})
        if allowed:
            result = await router.generate("screen", LLMRequest(prompt="test"))
            assert result.usage.estimated_cost_usd is None
        else:
            with pytest.raises(BudgetExceededError) as failure:
                await router.generate("screen", LLMRequest(prompt="test"))
            assert failure.value.info.error_code == "BUDGET_UNPRICED_BLOCKED"
    assert len(requests) == int(allowed)
    with closing(connect(path)) as connection:
        assert tuple(connection.execute("""
            SELECT status, input_tokens, estimated_cost_usd FROM llm_usage_logs
        """).fetchone()) == (("ok", 9, None) if allowed else ("error", None, None))
