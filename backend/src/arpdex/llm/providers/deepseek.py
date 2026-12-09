from __future__ import annotations

import httpx
from pydantic import SecretStr

from ...config import PROTOCOL_BASE_URLS, Pricing
from .openai_compatible import OpenAICompatibleProvider

BASE_URL = PROTOCOL_BASE_URLS["deepseek"]
LEGACY_MODES = {"deepseek-chat": "disabled", "deepseek-reasoner": "enabled"}
PEAK_RATES = {"deepseek-flash": (0.006, 0.30, 1.20), "deepseek-v4-pro": (0.044, 1.32, 3.96)}


class DeepSeekProvider(OpenAICompatibleProvider):
    label = "DeepSeek"

    def __init__(
        self, key: SecretStr | str | None, *, base_url: str = BASE_URL,
        key_env: str | None = "DEEPSEEK_API_KEY", pricing: Pricing | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        super().__init__(key, base_url=base_url, key_env=key_env, pricing=pricing, client=client)

    def model_name(self, model: str) -> str:
        if model in LEGACY_MODES or model in {"deepseek-v4-flash", "deepseek-v4-flash-vision-exp"}:
            return "deepseek-flash"
        return model

    def _request_options(self, model: str) -> dict:
        return {"thinking": {"type": LEGACY_MODES[model]}} if model in LEGACY_MODES else {}

    def rates(self, model: str) -> tuple[float, float, float] | None:
        if self.pricing is None and self.base_url == BASE_URL:
            return PEAK_RATES.get(model)
        return super().rates(model)
