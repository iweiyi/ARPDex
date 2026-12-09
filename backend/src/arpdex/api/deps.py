from __future__ import annotations

import os
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

import httpx
from fastapi import Request

from ..config import Settings
from ..llm.router import LLMRouter, build_router
from ..search import EmbeddingProvider, build_embedder
from ..storage import LocalDriveAdapter, StorageAdapter

if TYPE_CHECKING:
    from .tasks import TaskManager


def default_sync_http() -> httpx.Client:
    return httpx.Client(timeout=httpx.Timeout(25, connect=10))


def default_async_http() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=httpx.Timeout(90, connect=10))


def default_router(settings: Settings, client: httpx.AsyncClient) -> LLMRouter:
    return build_router(settings, client=client)


def default_storage(settings: Settings) -> StorageAdapter:
    return LocalDriveAdapter(settings.paths)


def default_embedder(settings: Settings, allow_download: bool) -> EmbeddingProvider | None:
    return build_embedder(settings, allow_download=allow_download)


@dataclass
class AppState:
    settings: Settings
    task_manager: TaskManager
    topics_file: Path | None = None
    config_lock: threading.Lock = field(default_factory=threading.Lock)
    sync_http_factory: Callable[[], httpx.Client] = default_sync_http
    async_http_factory: Callable[[], httpx.AsyncClient] = default_async_http
    router_factory: Callable[[Settings, httpx.AsyncClient], LLMRouter] = default_router
    storage_factory: Callable[[Settings], StorageAdapter] = default_storage
    embedder_factory: Callable[[Settings, bool], EmbeddingProvider | None] = default_embedder

    @property
    def read_only(self) -> bool:
        return self.settings.edition == "showcase"


def get_app_state(request: Request) -> AppState:
    return request.app.state.intel


def resolve_safe_pdf(pdf_path: str | None, gdrive_dir: Path) -> tuple[Path | None, bool]:
    if not pdf_path:
        return None, True
    try:
        gdrive_root = gdrive_dir.resolve()
        candidate = Path(pdf_path).resolve()
    except (OSError, ValueError):
        return None, False
    if not candidate.is_relative_to(gdrive_root):
        return None, False
    return candidate, True


def check_path_status(path: Path, *, is_file: bool = False) -> dict[str, Any]:
    exists = path.is_file() if is_file else path.exists()
    probe = path if path.exists() else None
    if probe is None:
        for parent in path.parents:
            if parent.exists():
                probe = parent
                break
    writable = bool(probe is not None and os.access(probe, os.W_OK))
    result: dict[str, Any] = {
        "path": str(path),
        "exists": exists,
        "writable": writable,
    }
    if is_file:
        result["size_bytes"] = path.stat().st_size if exists else None
    return result
