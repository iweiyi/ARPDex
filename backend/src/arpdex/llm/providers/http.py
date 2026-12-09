from __future__ import annotations

import asyncio
import json
import time
from contextlib import nullcontext

import httpx
from pydantic import SecretStr

from ...fetchers.http import retry_after_seconds
from ...localization import ABSTRACT_ONLY, JSON_ONLY
from ...models import LLMUsage
from ..router import LLMProviderError, LLMRequest, MissingAPIKeyError, _elapsed_ms, provider_call


def require_key(key: SecretStr | str | None, name: str | None) -> str:
    value = key.get_secret_value() if isinstance(key, SecretStr) else key
    if not value or not value.strip():
        raise MissingAPIKeyError(f"Missing API key: {name}." if name else "Missing API key.", api_key_env=name)
    return value.strip()


def text_prompt(request: LLMRequest) -> str:
    prompt = request.prompt
    if request.json_response:
        prompt += "\n" + JSON_ONLY[request.target_language or "zh-CN"]
    if request.document_path is not None:
        prompt += "\n" + ABSTRACT_ONLY[request.target_language or "zh-CN"]
    return prompt


async def post_json(
    client: httpx.AsyncClient | None, provider: str, url: str, *, headers: dict[str, str], payload: dict
) -> dict:
    call = provider_call.get()
    async with (nullcontext(client) if client is not None else httpx.AsyncClient(timeout=httpx.Timeout(90, connect=10))) as http:
        for attempt in range(3):
            if call is not None and attempt:
                await call.check_retry_budget()
            started = time.monotonic()
            try:
                response = await http.post(url, headers=headers, json=payload, follow_redirects=False)
            except (httpx.ConnectError, httpx.ConnectTimeout) as error:
                if call is not None:
                    call.duration_ms = _elapsed_ms(started)
                if attempt == 2:
                    raise LLMProviderError(f"{provider} connection failed.", error_code="LLM_REQUEST_FAILED", provider=provider) from None
                if call is not None:
                    await call.record_retry(type(error).__name__)
                await asyncio.sleep(2 ** attempt)
                continue
            except httpx.RequestError:
                if call is not None:
                    call.duration_ms = _elapsed_ms(started)
                raise LLMProviderError(f"{provider} request failed.", error_code="LLM_REQUEST_FAILED", provider=provider) from None

            if call is not None:
                call.status_code = response.status_code
                call.duration_ms = _elapsed_ms(started)
            if response.is_success:
                try:
                    return parse_object(response.content)
                except ValueError:
                    raise LLMProviderError(
                        f"{provider} returned invalid JSON.", error_code="LLM_INVALID_RESPONSE", provider=provider,
                    ) from None
            delay = retry_after_seconds(response.headers.get("Retry-After"))
            retryable = response.status_code == 429 or 500 <= response.status_code <= 599
            if not retryable or attempt == 2 or delay > 30:
                raise LLMProviderError(
                    f"{provider} HTTP {response.status_code}", error_code="LLM_HTTP_ERROR",
                    provider=provider, status_code=response.status_code,
                )
            if call is not None:
                await call.record_retry("HTTPStatusError")
            await asyncio.sleep(max(2 ** attempt, delay))
    raise AssertionError("provider retry loop did not return")


def parse_object(value: str | bytes) -> dict:
    def reject_constant(token: str):
        raise ValueError(f"invalid JSON constant {token}")

    def unique_keys(pairs: list[tuple[str, object]]) -> dict:
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError("duplicate JSON object key")
        return result

    result = json.loads(value, parse_constant=reject_constant, object_pairs_hook=unique_keys)
    if not isinstance(result, dict):
        raise ValueError("JSON response must be an object")
    return result


def response_text(text: object, provider: str, usage: LLMUsage, *, structured: bool) -> str:
    if not isinstance(text, str) or not text.strip():
        raise LLMProviderError(
            f"{provider} returned no response text.", usage=usage, error_code="LLM_INVALID_RESPONSE", provider=provider,
        )
    if structured:
        try:
            parse_object(text)
        except ValueError:
            raise LLMProviderError(
                f"{provider} did not return the required JSON object.", usage=usage,
                error_code="LLM_INVALID_RESPONSE", provider=provider,
            ) from None
    return text


def token_count(value: object) -> int | None:
    return value if type(value) is int and value >= 0 else None


def estimate_usage(
    input_tokens: int | None, output_tokens: int | None, cached_tokens: int | None, rates: tuple[float, float, float] | None
) -> LLMUsage:
    cost = None
    if rates is not None and input_tokens is not None and output_tokens is not None:
        cache_rate, input_rate, output_rate = rates
        cached = min(input_tokens, cached_tokens or 0)
        cost = (cached * cache_rate + (input_tokens - cached) * input_rate + output_tokens * output_rate) / 1_000_000
    return LLMUsage(input_tokens=input_tokens, output_tokens=output_tokens, estimated_cost_usd=cost)
