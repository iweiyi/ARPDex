from __future__ import annotations

from datetime import date
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from ..config import (
    BackfillSettings,
    DailyBudgetLimit,
    DedupSettings,
    Edition,
    LanguageCode,
    MaxCallsPerRun,
    ModelRoutes,
    NonBlank,
    SummaryLimit,
    Topic,
    UnpricedBudgetPolicy,
)
from ..fetchers.venue_metadata import MAX_VENUE_LIMIT
from ..models import LogKind, LogOrigin, LogStatus, ReadStatus
from ..pipelines.venues import DEFAULT_VENUE_LIMIT, SUPPORTED_VENUE_SOURCES, validate_venue_sources


class StrictSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")


class HealthResponse(BaseModel):
    status: Literal["ok"] = "ok"


class CodedErrorResponse(BaseModel):
    detail: str
    error_code: str
    error_params: dict[str, Any]


class CapabilitiesResponse(BaseModel):
    edition: Edition
    read_only: bool
    features: dict[str, bool]
    available_providers: list[str]
    supported_venue_sources: list[str]
    brand_name: Literal["ARPDex"]
    default_language: LanguageCode
    supported_languages: list[LanguageCode]


class BudgetResponse(BaseModel):
    daily_usd_limit: float | None
    spent_today_usd: float
    remaining_usd: float | None
    exceeded: bool


class APILogPeriod(BaseModel):
    period: str
    total_calls: int
    llm_calls: int
    academic_calls: int
    storage_calls: int
    ok_calls: int
    error_calls: int
    input_tokens: int
    output_tokens: int
    estimated_cost_usd: float
    apis: list[str]


class APILogItem(BaseModel):
    id: int
    kind: LogKind
    created_at: str
    origin: LogOrigin
    provider: str
    model_or_operation: str
    task: str | None
    status: LogStatus
    status_code: int | None
    input_tokens: int | None
    output_tokens: int | None
    estimated_cost_usd: float | None
    duration_ms: int | None
    error_type: str | None


class APILogsResponse(BaseModel):
    budget: BudgetResponse
    timeline: list[APILogPeriod]
    items: list[APILogItem]
    total: int
    page: int
    page_size: int
    total_pages: int


class TopicsResponse(BaseModel):
    topics: dict[str, Topic]


class PaperUpdateRequest(StrictSchema):
    read_status: ReadStatus | None = None
    category: NonBlank | None = None
    tags: list[NonBlank] | None = None
    score: Annotated[float, Field(ge=0, le=100)] | None = None
    sync_obsidian: bool = True

    @model_validator(mode="after")
    def require_any_change(self) -> PaperUpdateRequest:
        editable = self.model_fields_set & {"read_status", "category", "tags", "score"}
        if not editable:
            raise ValueError("at least one field must be provided for update")
        if "read_status" in editable and self.read_status is None:
            raise ValueError("read_status cannot be null")
        if "tags" in editable and self.tags is None:
            raise ValueError("tags cannot be null")
        return self


class BackfillTaskRequest(StrictSchema):
    years: Annotated[int, Field(ge=1, le=20)] | None = None
    target: Annotated[int, Field(ge=1, le=2000)] | None = None
    topic: NonBlank | None = None
    dry_run: bool = False
    skip_s2: bool = False


class DailyTaskRequest(StrictSchema):
    days: Annotated[int, Field(ge=1, le=30)] = 1
    dry_run: bool = False


class SyncCloudTaskRequest(StrictSchema):
    dry_run: bool = False


class VenueSyncTaskRequest(StrictSchema):
    sources: list[str] = Field(default_factory=lambda: list(SUPPORTED_VENUE_SOURCES))
    year: Annotated[int, Field(ge=1900, le=2100, strict=True)] = Field(default_factory=lambda: date.today().year)
    limit_per_source: Annotated[int, Field(ge=1, le=MAX_VENUE_LIMIT, strict=True)] = DEFAULT_VENUE_LIMIT
    dry_run: bool = False

    @field_validator("sources")
    @classmethod
    def check_sources(cls, values: list[str]) -> list[str]:
        return validate_venue_sources(values)


class SummarizeTaskRequest(StrictSchema):
    limit: Annotated[int, Field(ge=1, le=500)] = 20
    retry_failed: bool = False


class IndexEmbeddingsTaskRequest(StrictSchema):
    limit: Annotated[int, Field(ge=1, le=5000)] = 200


class TrendReportRequest(StrictSchema):
    granularity: Literal["week", "month"] = "week"
    days: Annotated[int, Field(ge=1, le=365)] = 7
    top_n: Annotated[int, Field(ge=3, le=50)] = 15
    export_obsidian: bool = True
    title: str | None = None
    language: LanguageCode | None = None


class ResummarizeRequest(StrictSchema):
    language: LanguageCode | None = None


class ScreeningUpdate(StrictSchema):
    min_score: Annotated[float, Field(ge=0, le=100, strict=True)] | None = None
    deep_summary_min_score: Annotated[float, Field(ge=0, le=100, strict=True)] | None = None
    daily_max_summaries: SummaryLimit = None


class BudgetUpdate(StrictSchema):
    daily_usd_limit: DailyBudgetLimit = None
    max_calls_per_run: MaxCallsPerRun = None
    unpriced_policy: UnpricedBudgetPolicy = "allow_untracked"


class ConfigUpdateRequest(StrictSchema):
    screening: ScreeningUpdate | None = None
    model_routes: ModelRoutes | None = None
    topics: Annotated[dict[NonBlank, Topic], Field(min_length=1)] | None = None
    dedup: DedupSettings | None = None
    backfill: BackfillSettings | None = None
    budget: BudgetUpdate | None = None
    default_language: LanguageCode | None = None

    @model_validator(mode="after")
    def require_any_section(self) -> ConfigUpdateRequest:
        if not self.to_updates():
            raise ValueError("at least one configuration section must be provided")
        return self

    def to_updates(self) -> dict[str, Any]:
        return {
            name: value for name, value in self.model_dump(mode="json", exclude_unset=True).items()
            if value or name == "default_language"
        }
