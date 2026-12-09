import base64
import json
from contextlib import closing

import httpx
import pytest
from pydantic import SecretStr

from arpdex.db import connect, initialize_database
from arpdex.llm.providers.deepseek import DeepSeekProvider
from arpdex.llm.providers.gemini import GeminiProvider
from arpdex.llm.router import LLMProviderError, LLMRequest, MissingAPIKeyError, build_router


@pytest.mark.asyncio
async def test_deepseek_alias_retry_json_and_cache_usage(monkeypatch):
    delays = []
    requests = []

    async def sleep(delay):
        delays.append(delay)

    monkeypatch.setattr("arpdex.llm.providers.http.asyncio.sleep", sleep)

    def respond(req):
        assert req.url == httpx.URL("https://api.deepseek.com/chat/completions")
        assert req.headers["Authorization"] == "Bearer test-only"
        requests.append(json.loads(req.content))
        if len(requests) == 1:
            return httpx.Response(429, headers={"Retry-After": "3"})
        if len(requests) == 2:
            return httpx.Response(503)
        return httpx.Response(200, json={
            "choices": [{"message": {"content": '{"score": 77}', "reasoning_content": "ignored"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 100, "prompt_cache_hit_tokens": 40, "completion_tokens": 20},
        })

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        provider = DeepSeekProvider("test-only", client=client)
        result = await provider.generate(model="deepseek-chat", request=LLMRequest(prompt="paper", json_response=True))
        await provider.generate(model="deepseek-reasoner", request=LLMRequest(prompt="trend"))
    assert delays == [3, 2]
    assert requests[0]["model"] == requests[-1]["model"] == "deepseek-flash"
    assert requests[0]["thinking"] == {"type": "disabled"}
    assert requests[0]["response_format"] == {"type": "json_object"}
    assert requests[-1]["thinking"] == {"type": "enabled"}
    assert json.loads(result.text) == {"score": 77}
    assert (result.usage.input_tokens, result.usage.output_tokens) == (100, 20)
    assert result.usage.estimated_cost_usd == pytest.approx((40 * 0.006 + 60 * 0.30 + 20 * 1.20) / 1_000_000)


@pytest.mark.asyncio
@pytest.mark.parametrize("text", ['```json\n{"a":1}\n```', '{"a":1,"a":2}', '{"a":NaN}', '[42]'])
async def test_deepseek_rejects_invalid_structured_output_and_preserves_usage(settings, text):
    settings.credentials.deepseek_api_key = SecretStr("test-only")
    initialize_database(settings.paths.sqlite_path)

    def respond(_):
        return httpx.Response(200, json={
            "choices": [{"message": {"content": text}}], "usage": {"prompt_tokens": 10, "completion_tokens": 3},
        })

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        router = build_router(settings, client=client)
        with pytest.raises(LLMProviderError, match="JSON"):
            await router.generate("screen", LLMRequest(prompt="paper", json_response=True))
    with closing(connect(settings.paths.sqlite_path)) as connection:
        row = connection.execute("SELECT model, status, input_tokens, output_tokens FROM llm_usage_logs").fetchone()
    assert tuple(row) == ("deepseek-flash", "error", 10, 3)


@pytest.mark.asyncio
async def test_gemini_pdf_and_oversize_fallback_with_thinking_usage(tmp_path, monkeypatch):
    pdf = tmp_path / "local.pdf"
    pdf.write_bytes(b"%PDF-1.7\nexample")
    bodies = []

    def respond(req):
        assert req.url.host == "generativelanguage.googleapis.com"
        assert req.url.path.endswith("/gemini-2.5-flash:generateContent")
        assert req.headers["x-goog-api-key"] == "test-only"
        bodies.append(json.loads(req.content))
        return httpx.Response(200, json={
            "modelVersion": "gemini-3.5-flash-lite",
            "candidates": [{"content": {"parts": [
                {"thought": True, "text": "ignored"}, {"text": '{"summary":"研究内容"}'},
            ]}, "finishReason": "STOP"}],
            "usageMetadata": {"promptTokenCount": 200, "candidatesTokenCount": 50, "thoughtsTokenCount": 20, "cachedContentTokenCount": 10},
        })

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        provider = GeminiProvider("test-only", client=client)
        incoming = LLMRequest(prompt="标题和摘要", system_prompt="中文", document_path=pdf, json_response=True)
        result = await provider.generate(model="gemini-2.5-flash", request=incoming)
        monkeypatch.setattr("arpdex.llm.providers.gemini.INLINE_PDF_LIMIT", 5)
        fallback = await provider.generate(model="gemini-2.5-flash", request=incoming)
    parts = bodies[0]["contents"][0]["parts"]
    assert parts[0]["inlineData"]["mimeType"] == "application/pdf"
    assert base64.b64decode(parts[0]["inlineData"]["data"]) == pdf.read_bytes()
    assert bodies[0]["generationConfig"] == {"responseMimeType": "application/json"}
    assert result.document_used and not fallback.document_used
    assert result.effective_model == "gemini-3.5-flash-lite"
    assert (result.usage.input_tokens, result.usage.output_tokens) == (200, 70)
    assert result.usage.estimated_cost_usd == pytest.approx((190 * 0.30 + 10 * 0.03 + 70 * 2.50) / 1_000_000)
    assert "仅依据标题和摘要" in bodies[1]["contents"][0]["parts"][0]["text"]
    assert json.loads(fallback.text) == {"summary": "研究内容"}


@pytest.mark.asyncio
async def test_missing_key_is_only_validated_for_the_selected_provider(settings):
    settings.credentials.gemini_api_key = SecretStr("test-only")
    initialize_database(settings.paths.sqlite_path)
    hosts = []

    def respond(req):
        hosts.append(req.url.host)
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": "摘要"}]}}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        router = build_router(settings, client=client)
        assert (await router.generate("deep_summary", LLMRequest(prompt="paper"))).text == "摘要"
        with pytest.raises(MissingAPIKeyError, match="DEEPSEEK_API_KEY"):
            await router.generate("screen", LLMRequest(prompt="paper"))
    assert hosts == ["generativelanguage.googleapis.com"]
