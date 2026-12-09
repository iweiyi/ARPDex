from __future__ import annotations

from contextlib import closing
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import ValidationError

from ...db import connect
from ...errors import CodedError
from ...llm.router import BudgetExceededError, LLMProviderError, MissingAPIKeyError
from ...pipelines.trends import compute_trend_metrics, generate_trend_report
from ..deps import AppState, get_app_state
from ..errors import APIError
from ..schemas import TrendReportRequest

router = APIRouter(prefix="/api/trends", tags=["trends"])


@router.get("/metrics")
def trend_metrics(
    granularity: Literal["week", "month"] = "week",
    days: int = Query(default=90, ge=1, le=3650),
    state: AppState = Depends(get_app_state),
) -> dict[str, Any]:
    with closing(connect(state.settings.paths.sqlite_path, read_only=state.read_only)) as connection:
        return compute_trend_metrics(connection, state.settings, granularity=granularity, days=days)


@router.post("/report")
async def create_trend_report(
    payload: TrendReportRequest,
    state: AppState = Depends(get_app_state),
) -> dict[str, Any]:
    settings = state.settings
    with closing(connect(settings.paths.sqlite_path)) as connection:
        async with state.async_http_factory() as async_client:
            router_instance = state.router_factory(settings, async_client)
            storage = state.storage_factory(settings)
            try:
                result = await generate_trend_report(
                    connection,
                    settings,
                    router_instance,
                    storage,
                    granularity=payload.granularity,
                    days=payload.days,
                    top_n=payload.top_n,
                    export_obsidian=payload.export_obsidian,
                    title=payload.title,
                    target_language=payload.language,
                )
            except MissingAPIKeyError as error:
                raise APIError.from_info(400, error.info) from error
            except BudgetExceededError as error:
                raise APIError.from_info(502, error.info) from error
            except LLMProviderError as error:
                raise APIError(502, "Trend report generation failed.", "TREND_REPORT_FAILED", reason=error.info.error_code) from error
            except (ValidationError, LookupError) as error:
                raise APIError(502, "Trend report generation failed.", "TREND_REPORT_FAILED") from error
            except CodedError as error:
                raise APIError.from_info(400 if error.info.error_code == "TREND_NO_PAPERS" else 500, error.info) from error
            except ValueError as error:
                raise APIError(400, "Invalid trend report request.", "TREND_REPORT_INVALID") from error
            except (OSError, NotImplementedError) as error:
                raise APIError(500, "Trend report export failed.", "TREND_EXPORT_FAILED") from error

    return {
        "title": result.title,
        "granularity": result.granularity,
        "period_start": result.period_start,
        "period_end": result.period_end,
        "paper_count": result.paper_count,
        "markdown": result.markdown,
        "report_path": result.report_path,
        "exported": result.exported,
        "model": result.model,
        "structured": result.structured.model_dump(mode="json"),
        "metrics": result.metrics,
    }
