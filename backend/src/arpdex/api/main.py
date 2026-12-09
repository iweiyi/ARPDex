from __future__ import annotations

import re
import sqlite3
from collections.abc import Callable
from contextlib import asynccontextmanager, closing
from pathlib import Path

import httpx
from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from ..config import BRAND_NAME, SUPPORTED_LANGUAGES, Settings, load_settings
from ..db import connect, initialize_database
from ..drive_api import DriveAPIError
from ..errors import SHOWCASE_READ_ONLY
from ..llm.router import LLMRouter
from ..pipelines.venues import SUPPORTED_VENUE_SOURCES
from ..search import EmbeddingProvider, EmbeddingUnavailable
from ..storage import StorageAdapter
from .deps import (
    AppState,
    default_async_http,
    default_embedder,
    default_router,
    default_storage,
    default_sync_http,
    get_app_state,
)
from .errors import APIError, http_error_response, validation_error_response
from .routes import config_router, dashboard_router, papers_router, trends_router
from .schemas import CapabilitiesResponse, CodedErrorResponse, HealthResponse
from .tasks import TaskManager, router as tasks_router


def create_app(
    settings: Settings | None = None,
    *,
    topics_file: Path | None = None,
    sync_http_factory: Callable[[], httpx.Client] | None = None,
    async_http_factory: Callable[[], httpx.AsyncClient] | None = None,
    router_factory: Callable[[Settings, httpx.AsyncClient], LLMRouter] | None = None,
    storage_factory: Callable[[Settings], StorageAdapter] | None = None,
    embedder_factory: Callable[[Settings, bool], EmbeddingProvider | None] | None = None,
) -> FastAPI:
    resolved_settings = settings if settings is not None else load_settings()
    state = AppState(
        settings=resolved_settings,
        task_manager=TaskManager(),
        topics_file=topics_file or resolved_settings.config_path,
        sync_http_factory=sync_http_factory or default_sync_http,
        async_http_factory=async_http_factory or default_async_http,
        router_factory=router_factory or default_router,
        storage_factory=storage_factory or default_storage,
        embedder_factory=embedder_factory or default_embedder,
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        if not state.read_only:
            initialize_database(state.settings.paths.sqlite_path)
        try:
            yield
        finally:
            await state.task_manager.shutdown()

    app = FastAPI(
        title=BRAND_NAME, version="0.1.1", lifespan=lifespan,
        responses={422: {"model": CodedErrorResponse, "description": "Validation error"}},
    )
    app.state.intel = state
    app.add_exception_handler(StarletteHTTPException, http_error_response)
    app.add_exception_handler(RequestValidationError, validation_error_response)

    @app.exception_handler(DriveAPIError)
    async def drive_error_response(_: Request, error: DriveAPIError) -> JSONResponse:
        status = 400 if error.info.error_code in {"DRIVE_CONFIG_MISSING", "DRIVE_ROOT_ID_INVALID", "DRIVE_DISABLED"} else 502
        return JSONResponse(error.info.payload(), status_code=status)

    @app.exception_handler(EmbeddingUnavailable)
    async def embedding_error_response(_: Request, error: EmbeddingUnavailable) -> JSONResponse:
        return JSONResponse(error.info.payload(), status_code=503)

    @app.middleware("http")
    async def showcase_boundary(request: Request, call_next):
        if state.read_only:
            path = request.scope["path"]
            root = request.scope.get("root_path", "").rstrip("/")
            if root and path.startswith(root + "/"):
                path = path[len(root):]
            path = path.rstrip("/")
            if path.startswith("/api/") and (
                request.method not in {"GET", "HEAD", "OPTIONS"}
                or path in {"/api/config", "/api/tasks", "/api/dashboard/api-logs"}
                or path.startswith("/api/tasks/")
                or re.fullmatch(r"/api/papers/[^/]+/pdf", path)
            ):
                return JSONResponse(SHOWCASE_READ_ONLY.payload(), status_code=403)
        return await call_next(request)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=state.settings.cors_origins,
        allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["*"],
    )

    @app.get("/api/health")
    def health(app_state: AppState = Depends(get_app_state)) -> HealthResponse:
        try:
            with closing(connect(app_state.settings.paths.sqlite_path, read_only=app_state.read_only)) as connection:
                connection.execute("SELECT id FROM papers LIMIT 1").fetchone()
        except sqlite3.Error as error:
            raise APIError(503, "database unavailable", "DATABASE_UNAVAILABLE") from error
        return HealthResponse()

    @app.get("/api/capabilities")
    def capabilities(app_state: AppState = Depends(get_app_state)) -> CapabilitiesResponse:
        settings = app_state.settings
        writable = not app_state.read_only
        return CapabilitiesResponse(
            edition=settings.edition, read_only=app_state.read_only,
            features={
                "tasks": writable, "settings": writable, "edit_paper": writable, "resummarize": writable,
                "generate_report": writable, "api_logs": writable,
                "obsidian_export": writable and settings.integrations.obsidian_enabled,
            },
            available_providers=settings.available_providers(),
            supported_venue_sources=list(SUPPORTED_VENUE_SOURCES),
            brand_name=BRAND_NAME,
            default_language=settings.effective_language,
            supported_languages=list(SUPPORTED_LANGUAGES),
        )

    app.include_router(dashboard_router)
    app.include_router(papers_router)
    app.include_router(tasks_router)
    app.include_router(trends_router)
    app.include_router(config_router)
    return app
