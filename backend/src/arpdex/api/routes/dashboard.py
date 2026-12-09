from __future__ import annotations

from contextlib import closing
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query

from ...db import LOG_PERIOD_FORMATS, connect, get_dashboard_overview, query_api_logs
from ...models import LogFilterKind, LogStatus
from ..deps import AppState, get_app_state
from ..errors import APIError
from ..schemas import APILogsResponse

router = APIRouter(prefix="/api/dashboard", tags=["dashboard"])


@router.get("/overview")
def overview(state: AppState = Depends(get_app_state)) -> dict[str, Any]:
    with closing(connect(state.settings.paths.sqlite_path, read_only=state.read_only)) as connection:
        return get_dashboard_overview(connection, state.settings)


@router.get("/api-logs", response_model=APILogsResponse)
def api_logs(
    granularity: Literal["day", "month", "year"] = "day",
    period: Annotated[str | None, Query(max_length=10)] = None,
    kind: LogFilterKind = "all",
    provider: Annotated[str | None, Query(min_length=1)] = None,
    status: LogStatus | None = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 50,
    state: AppState = Depends(get_app_state),
) -> dict[str, Any]:
    if period is not None:
        pattern = LOG_PERIOD_FORMATS[granularity]
        try:
            if datetime.strptime(period, pattern).date().isoformat()[:{"day": 10, "month": 7, "year": 4}[granularity]] != period:
                raise ValueError
        except ValueError:
            raise APIError(422, f"period must be a valid {pattern} value", "INVALID_LOG_PERIOD", granularity=granularity) from None
    with closing(connect(state.settings.paths.sqlite_path, read_only=True)) as connection, connection:
        connection.execute("BEGIN")
        return query_api_logs(
            connection, state.settings, granularity=granularity, period=period, kind=kind,
            provider=provider, status=status, page=page, page_size=page_size,
        )
