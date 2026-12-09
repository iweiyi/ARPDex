from __future__ import annotations

import httpx
from pydantic import SecretStr

from ...config import PROTOCOL_BASE_URLS, Pricing
from ..router import LLMProvider, LLMProviderError, LLMRequest, LLMResult
from .http import estimate_usage, post_json, require_key, response_text, text_prompt, token_count


class AnthropicProvider(LLMProvider):
    def __init__(
        self, api_key: SecretStr | str | None = None, *, base_url: str = PROTOCOL_BASE_URLS["anthropic"],
        key_env: str | None = "ANTHROPIC_API_KEY", pricing: Pricing | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.key = api_key
        self.base_url = base_url.rstrip("/")
        self.key_env = key_env
        self.pricing = pricing
        self.client = client

    def rates(self, model: str) -> tuple[float, float, float] | None:
        return self.pricing.rates() if self.pricing else None

    async def generate(self, *, model: str, request: LLMRequest) -> LLMResult:
        headers = {"anthropic-version": "2023-06-01"}
        if self.key_env or self.key:
            headers["x-api-key"] = require_key(self.key, self.key_env)
        payload = {
            "model": model, "max_tokens": 4096,
            "messages": [{"role": "user", "content": text_prompt(request)}],
        }
        if request.system_prompt:
            payload["system"] = request.system_prompt

        response = await post_json(
            self.client, "Anthropic", f"{self.base_url}/messages", headers=headers, payload=payload,
        )
        tokens = response.get("usage")
        tokens = tokens if isinstance(tokens, dict) else {}
        input_tokens = token_count(tokens.get("input_tokens"))
        if input_tokens is not None:
            input_tokens += (token_count(tokens.get("cache_creation_input_tokens")) or 0)
            input_tokens += (token_count(tokens.get("cache_read_input_tokens")) or 0)
        usage = estimate_usage(
            input_tokens, token_count(tokens.get("output_tokens")), None,
            self.rates(model),
        )
        if response.get("stop_reason") not in (None, "end_turn", "stop_sequence"):
            raise LLMProviderError(
                "Anthropic stopped generation early.", usage=usage, error_code="LLM_GENERATION_STOPPED", provider="Anthropic",
            )
        blocks = response.get("content")
        content = "".join(
            block["text"] for block in blocks
            if isinstance(block, dict) and block.get("type") == "text" and isinstance(block.get("text"), str)
        ) if isinstance(blocks, list) else ""
        return LLMResult(text=response_text(content, "Anthropic", usage, structured=request.json_response), usage=usage)
