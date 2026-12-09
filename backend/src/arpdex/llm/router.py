from __future__ import annotations

import asyncio
import math
import sqlite3
import time
from abc import ABC, abstractmethod
from collections.abc import Mapping
from contextlib import closing
from contextvars import ContextVar
from pathlib import Path
from weakref import WeakValueDictionary

import httpx
from pydantic import Field

from ..config import LanguageCode, ModelRoute, NonBlank, ProviderName, Settings, Task
from ..db import budget_status, cloud_run_uuid, connect, record_llm_usage
from ..errors import CodedError
from ..localization import ABSTRACT_ONLY, JSON_ONLY
from ..models import DataModel, LLMUsage

_budget_locks: WeakValueDictionary[tuple[asyncio.AbstractEventLoop, Path], asyncio.Lock] = WeakValueDictionary()


class LLMRequest(DataModel):
    prompt: NonBlank
    system_prompt: str | None = None
    document_path: Path | None = None
    json_response: bool = False
    target_language: LanguageCode | None = None


class LLMResult(DataModel):
    text: str
    usage: LLMUsage = Field(default_factory=LLMUsage)
    document_used: bool = False
    effective_model: NonBlank | None = None


class LLMProviderError(CodedError):
    default_code = "LLM_PROVIDER_ERROR"

    def __init__(self, message: str, *, usage: LLMUsage | None = None, error_code: str | None = None, **error_params) -> None:
        super().__init__(message, error_code=error_code, **error_params)
        self.usage = usage


class MissingAPIKeyError(LLMProviderError):
    """The selected provider has no credential."""

    default_code = "MISSING_API_KEY"


class BudgetExceededError(LLMProviderError):
    """The next paid API request was blocked."""

    default_code = "BUDGET_DAILY_LIMIT_EXCEEDED"


class LLMProvider(ABC):
    def model_name(self, model: str) -> str:
        return model

    def rates(self, model: str) -> tuple[float, float, float] | None:
        return None

    @abstractmethod
    async def generate(self, *, model: str, request: LLMRequest) -> LLMResult:
        """Run the model and return its response and any available usage data."""


class LLMRouter:
    def __init__(self, settings: Settings, providers: Mapping[ProviderName, LLMProvider]) -> None:
        self.settings = settings
        self.providers = dict(providers)
        self._calls = 0

    async def generate(self, task: Task, request: LLMRequest) -> LLMResult:
        key = (asyncio.get_running_loop(), self.settings.paths.sqlite_path.resolve())
        lock = _budget_locks.setdefault(key, asyncio.Lock())
        async with lock:
            return await self._generate(task, request)

    def _check_budget(self, estimate: float | None) -> None:
        budget = self.settings.budget
        if budget.max_calls_per_run is not None and self._calls >= budget.max_calls_per_run:
            raise BudgetExceededError(
                f"The run reached its model call limit of {budget.max_calls_per_run}.",
                error_code="BUDGET_CALL_LIMIT_EXCEEDED", max_calls_per_run=budget.max_calls_per_run,
            )
        if budget.daily_usd_limit is not None:
            if estimate is None and budget.unpriced_policy == "block_when_budget_enabled":
                raise BudgetExceededError("The daily budget requires a priced model route.", error_code="BUDGET_UNPRICED_BLOCKED")
            with closing(connect(self.settings.paths.sqlite_path)) as connection:
                status = budget_status(connection, budget.daily_usd_limit)
            if status["exceeded"]:
                raise BudgetExceededError("The UTC daily model budget is exhausted.", daily_usd_limit=budget.daily_usd_limit)
            if estimate is not None and estimate > status["remaining_usd"]:
                raise BudgetExceededError(
                    "The estimated request cost exceeds the remaining UTC daily budget.",
                    estimated_cost_usd=estimate if math.isfinite(estimate) else None, remaining_usd=status["remaining_usd"],
                )
        # Count every allowed provider attempt, including retries.
        self._calls += 1

    async def _generate(self, task: Task, request: LLMRequest) -> LLMResult:
        route = self.settings.model_routes.for_task(task)
        provider = self.providers.get(route.provider)
        if provider is None:
            raise LLMProviderError(
                "The selected model provider is unavailable.", error_code="LLM_PROVIDER_UNAVAILABLE", provider=route.provider,
            )
        billing_route = route.model_copy(update={"model": provider.model_name(route.model)})
        rates = provider.rates(billing_route.model)
        estimate = _request_cost_estimate(request, rates) if rates is not None else None
        call = ProviderCall(self, task, billing_route, estimate)
        token = provider_call.set(call)
        started = time.monotonic()
        try:
            await asyncio.to_thread(self._check_budget, estimate)
            result = await provider.generate(model=route.model, request=request)
        except Exception as error:
            try:
                usage = error.usage if isinstance(error, LLMProviderError) and error.usage is not None else LLMUsage()
                await call.record(usage, error_type=type(error).__name__, duration_ms=_elapsed_ms(started))
            except sqlite3.Error as log_error:
                error.add_note(f"failed to record LLM usage ({type(log_error).__name__})")
            raise
        finally:
            provider_call.reset(token)

        if result.effective_model is not None:
            call.route = billing_route.model_copy(update={"model": result.effective_model})
        await call.record(result.usage, duration_ms=_elapsed_ms(started))
        return result


def _elapsed_ms(started: float) -> int:
    return int((time.monotonic() - started) * 1000)


def _request_cost_estimate(request: LLMRequest, rates: tuple[float, float, float]) -> float:
    language = request.target_language or "zh-CN"
    parts = (
        request.prompt, request.system_prompt or "",
        JSON_ONLY[language] if request.json_response else "",
        ABSTRACT_ONLY[language] if request.document_path is not None else "",
    )
    # Use one token per UTF-8 byte, no cache discount, and a 4,096-token output allowance.
    # Attachment and actual output usage vary by provider. This estimate is not a billing limit.
    input_tokens = 64 + sum(len(part.encode("utf-8")) for part in parts)
    _, input_rate, output_rate = rates
    return (input_tokens * input_rate + 4096 * output_rate) / 1_000_000


class ProviderCall:
    """Capture HTTP attempts while the router owns usage and budget decisions."""

    def __init__(self, router: LLMRouter, task: Task, route: ModelRoute, estimate: float | None) -> None:
        self.router = router
        self.task = task
        self.route = route
        self.estimate = estimate
        self.status_code: int | None = None
        self.duration_ms: int | None = None

    async def check_retry_budget(self) -> None:
        await asyncio.to_thread(self.router._check_budget, self.estimate)

    async def record_retry(self, error_type: str) -> None:
        await self.record(LLMUsage(), error_type=error_type)
        self.status_code = self.duration_ms = None

    async def record(
        self, usage: LLMUsage, *, error_type: str | None = None, duration_ms: int | None = None,
    ) -> None:
        await asyncio.to_thread(
            record_llm_usage, self.router.settings.paths.sqlite_path, self.task, self.route, usage,
            error_type=error_type, status_code=self.status_code, run_uuid=cloud_run_uuid.get(),
            duration_ms=self.duration_ms if self.duration_ms is not None else duration_ms,
        )


provider_call: ContextVar[ProviderCall | None] = ContextVar("provider_call", default=None)


def build_router(settings: Settings, *, client: httpx.AsyncClient | None = None) -> LLMRouter:
    from .providers.anthropic import AnthropicProvider
    from .providers.deepseek import DeepSeekProvider
    from .providers.gemini import GeminiProvider
    from .providers.openai_compatible import OpenAICompatibleProvider

    protocols = {
        "openai_compatible": OpenAICompatibleProvider, "anthropic": AnthropicProvider,
        "gemini": GeminiProvider, "deepseek": DeepSeekProvider,
    }
    return LLMRouter(settings, {
        name: protocols[provider.protocol](
            settings.provider_key(provider), base_url=provider.endpoint, key_env=provider.api_key_env,
            pricing=provider.pricing, client=client,
        )
        for name, provider in settings.providers.items()
    })
