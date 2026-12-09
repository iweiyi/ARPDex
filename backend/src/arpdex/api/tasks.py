from __future__ import annotations

import asyncio
import threading
from collections.abc import Awaitable, Callable
from contextlib import closing
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal
from uuid import uuid4

from fastapi import APIRouter, Depends

from ..db import connect, initialize_database, list_ingestion_runs
from ..errors import CodedError, ErrorInfo
from ..models import Paper
from ..pipelines.backfill import BackfillOptions, BackfillPipeline
from ..pipelines.cloud_sync import sync_cloud
from ..pipelines.daily import DailyPipeline
from ..pipelines.summarize import SummaryPipeline
from ..pipelines.venues import VenueSyncOptions, VenueSyncPipeline
from ..search import EmbeddingUnavailable, index_embeddings
from .deps import AppState, get_app_state
from .errors import APIError
from .schemas import (
    BackfillTaskRequest,
    DailyTaskRequest,
    IndexEmbeddingsTaskRequest,
    SummarizeTaskRequest,
    SyncCloudTaskRequest,
    VenueSyncTaskRequest,
)

TaskType = Literal["backfill", "daily", "summarize", "index_embeddings", "sync_cloud", "venue_sync"]
TaskStatus = Literal["queued", "running", "completed", "failed", "partial"]


class TaskConflictError(CodedError):
    default_code = "TASK_CONFLICT"

    def __init__(self, task_type: TaskType, active_task_id: str) -> None:
        super().__init__(
            f"A {task_type} task is already active ({active_task_id}).", task_type=task_type, active_task_id=active_task_id,
        )
        self.task_type = task_type
        self.active_task_id = active_task_id


@dataclass(frozen=True)
class TaskOutcome:
    result: dict[str, Any]
    error_info: ErrorInfo | None = None


@dataclass
class TaskRecord:
    task_id: str
    task_type: TaskType
    status: TaskStatus
    dry_run: bool
    params: dict[str, Any]
    created_at: str
    started_at: str | None = None
    finished_at: str | None = None
    logs: list[str] = field(default_factory=list)
    result: dict[str, Any] | None = None
    error: str | None = None
    error_code: str | None = None
    error_params: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "task_type": self.task_type,
            "status": self.status,
            "dry_run": self.dry_run,
            "params": dict(self.params),
            "created_at": self.created_at,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "logs": list(self.logs),
            "result": self.result,
            "error": self.error,
            "error_code": self.error_code,
            "error_params": dict(self.error_params) if self.error_params is not None else None,
        }


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _log_line(message: str) -> str:
    return f"[{datetime.now(UTC).strftime('%H:%M:%S')}] {message}"


class TaskManager:
    def __init__(self, *, max_history: int = 50) -> None:
        self._max_history = max_history
        self._lock = threading.Lock()
        self._tasks: dict[str, TaskRecord] = {}
        self._handles: dict[str, asyncio.Task[Any]] = {}

    def append_log(self, task_id: str, message: str) -> None:
        with self._lock:
            record = self._tasks.get(task_id)
            if record is not None and len(record.logs) < 200:
                record.logs.append(_log_line(message))

    def submit(
        self,
        task_type: TaskType,
        *,
        dry_run: bool,
        params: dict[str, Any],
        runner: Callable[[Callable[[str], None]], Awaitable[TaskOutcome]],
    ) -> dict[str, Any]:
        task_id = uuid4().hex[:12]
        with self._lock:
            if not dry_run:
                for existing in self._tasks.values():
                    if (
                        existing.task_type == task_type
                        and not existing.dry_run
                        and existing.status in {"queued", "running"}
                    ):
                        raise TaskConflictError(task_type, existing.task_id)

            record = TaskRecord(
                task_id=task_id,
                task_type=task_type,
                status="queued",
                dry_run=dry_run,
                params=params,
                created_at=_now_iso(),
                logs=[_log_line("Task queued.")],
            )
            self._tasks[task_id] = record
            self._prune_locked()
            snapshot = record.to_dict()

        async def _execute() -> None:
            with self._lock:
                rec = self._tasks[task_id]
                rec.status = "running"
                rec.started_at = _now_iso()
            try:
                outcome = await runner(lambda msg: self.append_log(task_id, msg))
            except asyncio.CancelledError:
                self._fail(task_id, ErrorInfo("Task cancelled.", "TASK_CANCELLED"))
                raise
            except Exception as exc:
                info = exc.info if isinstance(exc, CodedError) else ErrorInfo(
                    "Task failed.", "TASK_FAILED", {"task_type": task_type, "reason": type(exc).__name__},
                )
                self._fail(task_id, info)
            else:
                with self._lock:
                    rec = self._tasks[task_id]
                    rec.status = "partial" if outcome.result.get("budget_exceeded") else "completed"
                    rec.result = outcome.result
                    if outcome.error_info is not None:
                        rec.error_code = outcome.error_info.error_code
                        rec.error_params = outcome.error_info.error_params
                    rec.finished_at = _now_iso()
                    rec.logs.append(_log_line("Task stopped at its budget limit." if rec.status == "partial" else "Task completed."))

        handle = asyncio.create_task(_execute())
        self._handles[task_id] = handle
        handle.add_done_callback(lambda _: self._handles.pop(task_id, None))
        return snapshot

    def _fail(self, task_id: str, info: ErrorInfo) -> None:
        with self._lock:
            record = self._tasks[task_id]
            record.status = "failed"
            record.error = info.detail
            record.error_code = info.error_code
            record.error_params = info.error_params
            record.finished_at = _now_iso()
            record.logs.append(_log_line(info.detail))

    def list_tasks(self) -> list[dict[str, Any]]:
        with self._lock:
            return [record.to_dict() for record in reversed(list(self._tasks.values()))]

    def get_task(self, task_id: str) -> dict[str, Any] | None:
        with self._lock:
            record = self._tasks.get(task_id)
            return record.to_dict() if record is not None else None

    async def shutdown(self) -> None:
        handles = [handle for handle in self._handles.values() if not handle.done()]
        for handle in handles:
            handle.cancel()
        if handles:
            await asyncio.gather(*handles, return_exceptions=True)

    def _prune_locked(self) -> None:
        if len(self._tasks) <= self._max_history:
            return
        for key in list(self._tasks):
            if len(self._tasks) <= self._max_history:
                break
            if self._tasks[key].status in {"completed", "failed"}:
                del self._tasks[key]


def _preview_paper(paper: Paper) -> dict[str, Any]:
    return {
        "title": paper.title,
        "arxiv_id": paper.arxiv_id,
        "published_date": paper.published_date.isoformat() if paper.published_date else None,
        "category": paper.category,
        "score": paper.score,
        "citation_count": paper.citation_count,
        "hf_upvotes": paper.hf_upvotes,
        "venue": paper.venue,
    }


def _submit_or_conflict(
    state: AppState,
    task_type: TaskType,
    *,
    dry_run: bool,
    params: dict[str, Any],
    runner: Callable[[Callable[[str], None]], Awaitable[TaskOutcome]],
) -> dict[str, Any]:
    try:
        return state.task_manager.submit(task_type, dry_run=dry_run, params=params, runner=runner)
    except TaskConflictError as error:
        raise APIError.from_info(409, error.info) from error


router = APIRouter(prefix="/api/tasks", tags=["tasks"])


@router.get("")
def list_tasks(state: AppState = Depends(get_app_state)) -> dict[str, Any]:
    with closing(connect(state.settings.paths.sqlite_path)) as connection:
        runs = list_ingestion_runs(connection, limit=20)
    return {
        "tasks": state.task_manager.list_tasks(),
        "ingestion_runs": runs,
    }


@router.get("/{task_id}")
def get_task(task_id: str, state: AppState = Depends(get_app_state)) -> dict[str, Any]:
    record = state.task_manager.get_task(task_id)
    if record is None:
        raise APIError(404, "task not found", "TASK_NOT_FOUND", task_id=task_id)
    return record


@router.post("/backfill", status_code=202)
async def trigger_backfill(
    payload: BackfillTaskRequest,
    state: AppState = Depends(get_app_state),
) -> dict[str, Any]:
    settings = state.settings
    years = payload.years if payload.years is not None else settings.backfill.years
    target = payload.target if payload.target is not None else settings.backfill.target
    if payload.topic is not None and payload.topic not in settings.topics:
        raise APIError(
            422, "Unknown research topic.", "UNKNOWN_TOPIC", topic=payload.topic, available_topics=list(settings.topics),
        )
    options = BackfillOptions(
        years=years,
        target=target,
        topic=payload.topic,
        dry_run=payload.dry_run,
        skip_s2=payload.skip_s2,
    )

    async def runner(log: Callable[[str], None]) -> TaskOutcome:
        log(f"Backfill started for {years} years, target {target} papers, dry_run={payload.dry_run}.")

        def _run_sync():
            with state.sync_http_factory() as client:
                pipeline = BackfillPipeline(settings, client, state.storage_factory(settings))
                return pipeline.run(options)

        res = await asyncio.to_thread(_run_sync)
        log(
            f"Backfill fetched {res.audit.fetched_count}, deduplicated {res.candidate_duplicates}, "
            f"selected {len(res.papers)}, and inserted {res.audit.inserted_count} papers."
        )
        return TaskOutcome({
            "status": res.audit.status,
            "run_id": res.run_id,
            "fetched_count": res.audit.fetched_count,
            "inserted_count": res.audit.inserted_count,
            "duplicate_count": res.audit.duplicate_count,
            "pdf_download_count": res.audit.pdf_download_count,
            "candidate_duplicates": res.candidate_duplicates,
            "selected_count": len(res.papers),
            "year_targets": res.year_targets,
            "topic_targets": res.topic_targets,
            "errors": res.errors,
            "preview": [_preview_paper(p) for p in res.papers[:10]],
        })

    return _submit_or_conflict(
        state,
        "backfill",
        dry_run=payload.dry_run,
        params={
            "years": years,
            "target": target,
            "topic": payload.topic,
            "dry_run": payload.dry_run,
            "skip_s2": payload.skip_s2,
        },
        runner=runner,
    )


@router.post("/daily", status_code=202)
async def trigger_daily(
    payload: DailyTaskRequest,
    state: AppState = Depends(get_app_state),
) -> dict[str, Any]:
    settings = state.settings

    async def runner(log: Callable[[str], None]) -> TaskOutcome:
        log(f"Daily collection started for {payload.days} days, dry_run={payload.dry_run}.")
        with state.sync_http_factory() as http_client:
            if payload.dry_run:
                res = await DailyPipeline(settings, http_client).run(days=payload.days, dry_run=True, progress=log)
            else:
                async with state.async_http_factory() as async_client:
                    router_instance = state.router_factory(settings, async_client)
                    storage = state.storage_factory(settings)
                    res = await DailyPipeline(settings, http_client, router_instance, storage).run(
                        days=payload.days, dry_run=False, progress=log,
                    )

        if not res.arxiv_ok and not res.hf_days_ok and not res.papers:
            raise CodedError("Both arXiv and Hugging Face collection failed.", error_code="DAILY_FETCH_FAILED")

        log(
            f"Daily collection finished. arXiv={res.arxiv_count}, HF={res.hf_count}, "
            f"inserted={res.inserted}, merged={res.merged}, screened={res.screened}, summarized={res.summarized}."
        )
        return TaskOutcome({
            "start": res.start.isoformat(),
            "end": res.end.isoformat(),
            "arxiv_count": res.arxiv_count,
            "hf_count": res.hf_count,
            "duplicates": res.duplicates,
            "inserted": res.inserted,
            "merged": res.merged,
            "screened": res.screened,
            "summarized": res.summarized,
            "failed": res.failed,
            "archived": res.archived,
            "arxiv_ok": res.arxiv_ok,
            "hf_days_ok": res.hf_days_ok,
            "run_id": res.run_id,
            "errors": res.errors,
            "budget_exceeded": res.budget_exceeded,
            "preview": [_preview_paper(p) for p in res.papers[:10]],
        }, res.error_info)

    return _submit_or_conflict(
        state,
        "daily",
        dry_run=payload.dry_run,
        params={"days": payload.days, "dry_run": payload.dry_run},
        runner=runner,
    )


@router.post("/summarize", status_code=202)
async def trigger_summarize(
    payload: SummarizeTaskRequest,
    state: AppState = Depends(get_app_state),
) -> dict[str, Any]:
    settings = state.settings

    async def runner(log: Callable[[str], None]) -> TaskOutcome:
        log(f"Batch summarization started, limit={payload.limit}, retry_failed={payload.retry_failed}.")
        with state.sync_http_factory() as http_client:
            async with state.async_http_factory() as async_client:
                router_instance = state.router_factory(settings, async_client)
                storage = state.storage_factory(settings)
                outcomes = await SummaryPipeline(settings, http_client, router_instance, storage).run(
                    limit=payload.limit, retry_failed=payload.retry_failed
                )

        planned = len(outcomes)
        summarized = sum(item.summarized for item in outcomes)
        archived_pdf = sum(item.archived_pdf for item in outcomes)
        failed = sum(item.error is not None for item in outcomes)
        blocked = next((item for item in outcomes if item.budget_exceeded), None)
        budget_exceeded = blocked is not None
        info = blocked.error_info if blocked is not None else next((item.error_info for item in outcomes if item.error_info), None)
        errors = [item.error for item in outcomes if item.error]
        warnings = [item.warning for item in outcomes if item.warning]
        log(f"Batch summarization finished. Planned {planned}, summarized {summarized}, failed {failed}.")
        if planned > 0 and failed == planned and not budget_exceeded:
            failure = info or ErrorInfo("Batch summarization failed.", "SUMMARY_FAILED")
            raise CodedError(failure.detail, error_code=failure.error_code, **failure.error_params)

        return TaskOutcome({
            "planned": planned,
            "summarized": summarized,
            "archived_pdf": archived_pdf,
            "failed": failed,
            "errors": errors,
            "warnings": warnings,
            "budget_exceeded": budget_exceeded,
        }, info)

    return _submit_or_conflict(
        state,
        "summarize",
        dry_run=False,
        params={"limit": payload.limit, "retry_failed": payload.retry_failed},
        runner=runner,
    )


@router.post("/sync-cloud", status_code=202)
async def trigger_sync_cloud(
    payload: SyncCloudTaskRequest,
    state: AppState = Depends(get_app_state),
) -> dict[str, Any]:
    settings = state.settings

    async def runner(log: Callable[[str], None]) -> TaskOutcome:
        log("Checking sync manifests in the Google Drive mount.")
        result = await asyncio.to_thread(
            sync_cloud, settings, dry_run=payload.dry_run, storage=state.storage_factory(settings),
        )
        for message in [*result.warnings, *result.errors]:
            log(message)
        log(
            f"Scanned {result.scanned} manifests, ready {result.ready}, imported {result.imported}, "
            f"skipped {result.skipped}, deferred {result.deferred}, exported {result.notes} notes."
        )
        if result.errors and not result.imported:
            info = result.error_info or ErrorInfo("Cloud sync failed.", "CLOUD_SYNC_FAILED")
            raise CodedError(info.detail, error_code=info.error_code, **info.error_params)
        data = asdict(result)
        del data["error_info"]
        return TaskOutcome(data, result.error_info)

    return _submit_or_conflict(
        state, "sync_cloud", dry_run=payload.dry_run, params={"dry_run": payload.dry_run}, runner=runner,
    )


@router.post("/sync-venues", status_code=202)
async def trigger_venue_sync(
    payload: VenueSyncTaskRequest, state: AppState = Depends(get_app_state),
) -> dict[str, Any]:
    settings = state.settings
    options = VenueSyncOptions(**payload.model_dump())

    async def runner(log: Callable[[str], None]) -> TaskOutcome:
        log(f"Synchronizing {options.year} venue papers, up to {options.limit_per_source} per source.")

        def run_sync():
            with state.sync_http_factory() as client:
                storage = None if options.dry_run else state.storage_factory(settings)
                return VenueSyncPipeline(settings, client, storage).run(options)

        result = await asyncio.to_thread(run_sync)
        for source, count in result.source_counts.items():
            log(f"{source}: fetched {count} papers.")
        for error in result.errors:
            log(error)
        if result.audit.status == "failed":
            raise CodedError("Venue synchronization failed.", error_code="VENUE_SYNC_FAILED")
        return TaskOutcome({
            "run_id": result.run_id, "status": result.audit.status, "source_counts": result.source_counts,
            "fetched_count": result.audit.fetched_count, "candidate_duplicates": result.candidate_duplicates,
            "inserted_count": result.audit.inserted_count, "duplicate_count": result.audit.duplicate_count,
            "pdf_download_count": result.audit.pdf_download_count, "notes": result.notes,
            "failed_sources": result.failed_sources, "errors": result.errors,
            "preview": [_preview_paper(paper) for paper in result.papers[:10]],
        })

    return _submit_or_conflict(
        state, "venue_sync", dry_run=payload.dry_run, params=payload.model_dump(), runner=runner,
    )


@router.post("/index-embeddings", status_code=202)
async def trigger_index_embeddings(
    payload: IndexEmbeddingsTaskRequest,
    state: AppState = Depends(get_app_state),
) -> dict[str, Any]:
    settings = state.settings

    async def runner(log: Callable[[str], None]) -> TaskOutcome:
        log(f"Embedding index update started, limit={payload.limit}.")

        def _run_index() -> dict[str, Any]:
            initialize_database(settings.paths.sqlite_path)
            embedder = state.embedder_factory(settings, True)
            if embedder is None:
                raise EmbeddingUnavailable("Local embeddings are disabled.")
            with closing(connect(settings.paths.sqlite_path)) as connection, connection:
                updated = index_embeddings(connection, embedder, limit=payload.limit)
            return {"model": embedder.model, "indexed_count": updated}

        outcome = await asyncio.to_thread(_run_index)
        log(f"Embedding index updated {outcome['indexed_count']} papers using {outcome['model']}.")
        return TaskOutcome(outcome)

    return _submit_or_conflict(
        state,
        "index_embeddings",
        dry_run=False,
        params={"limit": payload.limit},
        runner=runner,
    )
