from __future__ import annotations

import asyncio
import base64
import re
from pathlib import Path

import httpx
from pydantic import SecretStr

from ...config import PROTOCOL_BASE_URLS, Pricing
from ...localization import ABSTRACT_ONLY
from ..router import LLMProvider, LLMProviderError, LLMRequest, LLMResult
from .http import estimate_usage, post_json, require_key, response_text, token_count

BASE_URL = PROTOCOL_BASE_URLS["gemini"]
INLINE_PDF_LIMIT = 10 * 1024 * 1024
STANDARD_RATES = {
    "gemini-2.5-flash": (0.03, 0.30, 2.50),
    "gemini-3.5-flash-lite": (0.03, 0.30, 2.50),
}


class GeminiProvider(LLMProvider):
    def __init__(
        self, key: SecretStr | str | None, *, base_url: str = BASE_URL,
        key_env: str | None = "GEMINI_API_KEY", pricing: Pricing | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.key = key
        self.base_url = base_url.rstrip("/")
        self.key_env = key_env
        self.pricing = pricing
        self.client = client

    def rates(self, model: str) -> tuple[float, float, float] | None:
        if self.pricing is not None:
            return self.pricing.rates()
        return STANDARD_RATES.get(model) if self.base_url == BASE_URL else None

    async def generate(self, *, model: str, request: LLMRequest) -> LLMResult:
        headers = {"x-goog-api-key": require_key(self.key, self.key_env)} if self.key_env or self.key else {}
        if not re.fullmatch(r"[a-zA-Z0-9._-]+", model):
            raise LLMProviderError("Invalid Gemini model name.", error_code="LLM_INVALID_MODEL", provider="Gemini")
        parts = []
        encoded = None
        prompt = request.prompt
        if request.document_path is not None:
            encoded = await asyncio.to_thread(_inline_pdf, request.document_path)
            if encoded is None:
                prompt += "\n" + ABSTRACT_ONLY[request.target_language or "zh-CN"]
            else:
                parts.append({"inlineData": {"mimeType": "application/pdf", "data": encoded}})
        parts.append({"text": prompt})
        payload = {"contents": [{"role": "user", "parts": parts}]}
        if request.system_prompt:
            payload["systemInstruction"] = {"parts": [{"text": request.system_prompt}]}
        if request.json_response:
            payload["generationConfig"] = {"responseMimeType": "application/json"}

        response = await post_json(
            self.client, "Gemini", f"{self.base_url}/models/{model}:generateContent", headers=headers, payload=payload,
        )
        tokens = response.get("usageMetadata")
        tokens = tokens if isinstance(tokens, dict) else {}
        candidates = token_count(tokens.get("candidatesTokenCount"))
        thoughts = token_count(tokens.get("thoughtsTokenCount"))
        output_tokens = None if candidates is None and thoughts is None else (candidates or 0) + (thoughts or 0)
        usage = estimate_usage(
            token_count(tokens.get("promptTokenCount")), output_tokens,
            token_count(tokens.get("cachedContentTokenCount")), self.rates(model),
        )
        try:
            candidate = response["candidates"][0]
            parts = candidate["content"]["parts"]
            content = "".join(part["text"] for part in parts if not part.get("thought") and isinstance(part.get("text"), str))
        except (IndexError, KeyError, TypeError, AttributeError):
            raise LLMProviderError(
                "Gemini returned no response text.", usage=usage, error_code="LLM_INVALID_RESPONSE", provider="Gemini",
            ) from None
        if candidate.get("finishReason") not in (None, "STOP"):
            raise LLMProviderError("Gemini stopped generation early.", usage=usage, error_code="LLM_GENERATION_STOPPED", provider="Gemini")
        text = response_text(content, "Gemini", usage, structured=request.json_response)
        model_version = response.get("modelVersion")
        effective = model_version if isinstance(model_version, str) and re.fullmatch(r"[a-zA-Z0-9._-]+", model_version) else None
        return LLMResult(text=text, usage=usage, document_used=encoded is not None, effective_model=effective)


def _inline_pdf(path: Path) -> str | None:
    try:
        with path.open("rb") as file:
            content = file.read(INLINE_PDF_LIMIT + 1)
    except OSError:
        return None
    if len(content) > INLINE_PDF_LIMIT or not content.startswith(b"%PDF-"):
        return None
    return base64.b64encode(content).decode("ascii")
