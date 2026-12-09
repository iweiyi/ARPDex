from __future__ import annotations

import httpx
from pydantic import SecretStr

from ...config import PROTOCOL_BASE_URLS, Pricing
from ..router import LLMProvider, LLMProviderError, LLMRequest, LLMResult
from .http import estimate_usage, post_json, require_key, response_text, text_prompt, token_count


class OpenAICompatibleProvider(LLMProvider):
    label = "OpenAI-compatible"

    def __init__(
        self, api_key: SecretStr | str | None = None, *,
        base_url: str = PROTOCOL_BASE_URLS["openai_compatible"], key_env: str | None = None,
        pricing: Pricing | None = None, client: httpx.AsyncClient | None = None,
    ) -> None:
        self.key = api_key
        self.key_env = key_env
        self.base_url = base_url.rstrip("/")
        self.pricing = pricing
        self.client = client

    def rates(self, model: str) -> tuple[float, float, float] | None:
        return self.pricing.rates() if self.pricing else None

    def _request_options(self, model: str) -> dict:
        return {}

    async def generate(self, *, model: str, request: LLMRequest) -> LLMResult:
        key = require_key(self.key, self.key_env) if self.key_env or self.key else None
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        actual = self.model_name(model)
        messages = []
        if request.system_prompt:
            messages.append({"role": "system", "content": request.system_prompt})
        messages.append({"role": "user", "content": text_prompt(request)})
        payload = {"model": actual, "messages": messages, **self._request_options(model)}
        if request.json_response:
            payload["response_format"] = {"type": "json_object"}

        response = await post_json(
            self.client, self.label, f"{self.base_url}/chat/completions", headers=headers, payload=payload,
        )
        tokens = response.get("usage")
        tokens = tokens if isinstance(tokens, dict) else {}
        cached = token_count(tokens.get("prompt_cache_hit_tokens"))
        details = tokens.get("prompt_tokens_details")
        if cached is None and isinstance(details, dict):
            cached = token_count(details.get("cached_tokens"))
        usage = estimate_usage(
            token_count(tokens.get("prompt_tokens")), token_count(tokens.get("completion_tokens")),
            cached, self.rates(actual),
        )
        try:
            choice = response["choices"][0]
            content = choice["message"]["content"]
        except (IndexError, KeyError, TypeError):
            raise LLMProviderError(
                f"{self.label} returned no response text.", usage=usage,
                error_code="LLM_INVALID_RESPONSE", provider=self.label,
            ) from None
        if choice.get("finish_reason") not in (None, "stop"):
            raise LLMProviderError(
                f"{self.label} stopped generation early.", usage=usage,
                error_code="LLM_GENERATION_STOPPED", provider=self.label,
            )
        text = response_text(content, self.label, usage, structured=request.json_response)
        return LLMResult(text=text, usage=usage)
