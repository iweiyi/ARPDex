from __future__ import annotations

import sqlite3
from contextlib import closing, nullcontext
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path, PurePosixPath
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, Field, ValidationError, field_validator, model_validator

from ..config import Settings
from ..db import (
    cloud_call_logs, connect, get_latest_note, get_paper, import_cloud_call_logs, initialize_database,
    merge_paper, save_paper_note, set_summary_status, store_artifact,
)
from ..errors import CodedError, ErrorInfo
from ..models import DataModel, ExternalCallLog, LLMCallLog, Paper, PaperNote, StorageCallLog
from ..obsidian import export_note
from ..storage import LocalDriveAdapter, StorageAdapter, sanitize_filename

CLOUD_STATE_PATH = PurePosixPath("SyncState/cloud_state.json")
LOOKBACK_DAYS = 7
PROCESSED_RETENTION_DAYS = 45


class ProcessedPaper(DataModel):
    arxiv_id: str | None = None
    doi: str | None = None
    normalized_title: str
    status: Literal["summarized", "screened_below_threshold"]
    processed_utc_date: date


class CloudState(DataModel):
    last_completed_utc_date: date | None = None
    retry_from_utc_date: date | None = None
    processed_keys: list[ProcessedPaper] = Field(default_factory=list)

    def window_start(self, start: date, end: date) -> date:
        candidates = [start]
        if self.last_completed_utc_date is not None and self.last_completed_utc_date < end:
            # Revisit the last scan date to catch late indexing and announcement dates.
            candidates.append(self.last_completed_utc_date)
        if self.retry_from_utc_date is not None:
            candidates.append(self.retry_from_utc_date)
        return min(start, max(min(candidates), end - timedelta(days=LOOKBACK_DAYS - 1)))

    def prune(self, today: date) -> None:
        cutoff = today - timedelta(days=PROCESSED_RETENTION_DAYS - 1)
        self.processed_keys = [key for key in self.processed_keys if key.processed_utc_date >= cutoff]

    def unseen(self, papers: list[Paper]) -> list[Paper]:
        arxiv_ids = {key.arxiv_id for key in self.processed_keys if key.arxiv_id}
        dois = {key.doi for key in self.processed_keys if key.doi}
        titles: dict[str, list[ProcessedPaper]] = {}
        for key in self.processed_keys:
            titles.setdefault(key.normalized_title, []).append(key)
        return [
            paper for paper in papers
            if paper.arxiv_id not in arxiv_ids and paper.doi not in dois and not any(
                (not paper.arxiv_id or not key.arxiv_id or paper.arxiv_id == key.arxiv_id)
                and (not paper.doi or not key.doi or paper.doi == key.doi)
                for key in titles.get(paper.normalized_title, [])
            )
        ]

    def finish_window(self, start: date, end: date, *, complete: bool, exact_window: bool) -> None:
        if not complete:
            self.retry_from_utc_date = min(start, self.retry_from_utc_date or start)
            return
        previous = self.last_completed_utc_date
        if exact_window and previous is not None and (start - previous).days > 1:
            # A manual scan beyond a gap must not move the automatic watermark past it.
            return
        self.last_completed_utc_date = max(end, previous or end)
        retry_from = self.retry_from_utc_date
        if retry_from is not None and retry_from <= end:
            if retry_from >= start or (not exact_window and (end - start).days >= LOOKBACK_DAYS - 1):
                self.retry_from_utc_date = None


class CloudPaper(DataModel):
    paper: Paper
    pdf_relative_path: str | None = None
    note: PaperNote | None = None
    note_updated_at: AwareDatetime | None = None

    @field_validator("pdf_relative_path")
    @classmethod
    def validate_pdf_path(cls, value: str | None) -> str | None:
        if value is not None:
            _pdf_parts(value)
        return value

    @model_validator(mode="after")
    def validate_portability(self) -> CloudPaper:
        if self.paper.pdf_path is not None or self.paper.obsidian_note_path is not None:
            raise ValueError("cloud paper must store artifact paths separately")
        if (self.note is None) != (self.note_updated_at is None):
            raise ValueError("cloud note requires an update timestamp")
        if (self.paper.summary_status == "summarized") != (self.note is not None):
            raise ValueError("only completed summaries carry a note")
        return self


class DailyManifest(DataModel):
    version: Literal[1, 2] = 1
    date: date
    run_uuid: UUID
    created_at: AwareDatetime
    window_start: date | None = None
    window_end: date | None = None
    papers: list[CloudPaper]
    llm_usage_logs: list[LLMCallLog] | None = None
    external_api_logs: list[ExternalCallLog] | None = None

    @property
    def filename(self) -> str:
        return f"daily_manifest_{self.date.isoformat()}_{self.run_uuid}.json"


def build_daily_manifest(
    connection: sqlite3.Connection, paper_ids: list[int], *, window_start: date, window_end: date, run_uuid: UUID,
) -> DailyManifest:
    entries = []
    for paper_id in dict.fromkeys(paper_ids):
        paper = get_paper(connection, paper_id)
        if paper is None:
            continue
        relative_pdf = None
        if paper.pdf_path is not None:
            try:
                _pdf_parts(paper.pdf_path)
            except ValueError:
                pass
            else:
                relative_pdf = paper.pdf_path
        detail = get_latest_note(connection, paper_id) if paper.summary_status == "summarized" else None
        portable = paper.model_copy(update={"pdf_path": None, "obsidian_note_path": None})
        if detail is None and portable.summary_status == "summarized":
            portable.summary_status = "pending"
        entries.append(CloudPaper(
            paper=portable, pdf_relative_path=relative_pdf, note=detail[0] if detail else None,
            note_updated_at=_utc(detail[1]) if detail else None,
        ))
    now = datetime.now(UTC)
    llm_logs, external_logs = cloud_call_logs(connection, str(run_uuid))
    return DailyManifest(
        version=2 if any(isinstance(log, StorageCallLog) for log in external_logs) else 1,
        date=now.date(), run_uuid=run_uuid, created_at=now, window_start=window_start, window_end=window_end, papers=entries,
        llm_usage_logs=llm_logs, external_api_logs=external_logs,
    )


@dataclass
class CloudSyncResult:
    scanned: int = 0
    ready: int = 0
    imported: int = 0
    skipped: int = 0
    deferred: int = 0
    papers: int = 0
    notes: int = 0
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    error_info: ErrorInfo | None = None

    def add_error(self, detail: str, error_code: str = "CLOUD_SYNC_FAILED") -> None:
        self.errors.append(detail)
        if self.error_info is None:
            self.error_info = ErrorInfo(detail, error_code)


def sync_cloud(settings: Settings, *, dry_run: bool = False, storage: StorageAdapter | None = None) -> CloudSyncResult:
    result = CloudSyncResult()
    if not settings.integrations.drive_enabled:
        result.add_error("Google Drive integration is disabled.", "DRIVE_DISABLED")
        return result
    root = settings.paths.gdrive_dir
    state = root / "SyncState"
    if not root.is_dir():
        result.add_error("The Google Drive mount is unavailable.", "DRIVE_DIR_UNAVAILABLE")
        return result
    if not state.is_dir():
        result.warnings.append("The SyncState directory has not synced yet.")
        return result
    if not state.resolve().is_relative_to(root.resolve()):
        result.add_error("The SyncState directory is outside the Google Drive mount.", "DRIVE_DIR_UNAVAILABLE")
        return result

    pending = sorted(state.glob("daily_manifest_*.json"))
    result.scanned = len(pending)
    if not pending:
        return result
    path = settings.paths.sqlite_path
    if not dry_run:
        initialize_database(path)
    destination = storage if storage is not None else LocalDriveAdapter(settings.paths)
    manager = nullcontext(None) if dry_run else closing(connect(path))
    with manager as connection:
        for file in pending:
            try:
                if connection is not None and _was_imported(connection, file.name):
                    result.skipped += 1
                    continue
                if file.is_symlink() or not file.resolve().is_relative_to(state.resolve()):
                    raise CodedError("Sync manifests must be stored directly in SyncState.", error_code="CLOUD_SYNC_FAILED")
                manifest = DailyManifest.model_validate_json(file.read_bytes())
                if file.name != manifest.filename:
                    raise CodedError("The manifest filename does not match its date and run ID.", error_code="CLOUD_SYNC_FAILED")
                local_pdfs = [_binding(root, entry.pdf_relative_path) for entry in manifest.papers]
                result.ready += 1
                if connection is None:
                    result.papers += len(manifest.papers)
                    continue
                imported = _import_manifest(connection, settings, destination, manifest, local_pdfs)
                if imported is None:
                    result.skipped += 1
                else:
                    result.imported += 1
                    result.papers += len(manifest.papers)
                    result.notes += imported
            except FileNotFoundError:
                result.deferred += 1
                result.warnings.append(f"{file.name}: A manifest or archived PDF has not synced yet.")
            except ValidationError:
                result.add_error(f"{file.name}: The manifest JSON failed validation.")
            except CodedError as error:
                result.add_error(f"{file.name}: {error.info.detail}", error.info.error_code)
            except (ValueError, OSError, sqlite3.Error):
                result.add_error(f"{file.name}: Could not read or import the sync manifest.")
    return result


def _import_manifest(
    connection: sqlite3.Connection, settings: Settings, storage: StorageAdapter, manifest: DailyManifest,
    local_pdfs: list[Path | None],
) -> int | None:
    exported = 0
    with connection:
        connection.execute("BEGIN IMMEDIATE")
        if _was_imported(connection, manifest.filename):
            return None
        papers = []
        for entry, pdf in zip(manifest.papers, local_pdfs, strict=True):
            incoming = entry.paper.model_copy(update={"pdf_path": str(pdf) if pdf else None})
            record = merge_paper(connection, incoming, settings.dedup)
            if pdf is not None:
                store_artifact(connection, record.paper_id, "pdf", pdf)
            papers.append((entry, record))
        for entry, record in papers:
            current = get_paper(connection, record.paper_id)
            if current is None:
                raise CodedError("A paper was missing after the manifest merge.", error_code="CLOUD_SYNC_FAILED")
            if entry.note is None:
                if entry.paper.summary_status == "screened" and current.summary_status == "pending":
                    set_summary_status(connection, record.paper_id, "screened")
                continue

            latest = get_latest_note(connection, record.paper_id)
            assert entry.note_updated_at is not None
            newer = latest is None or entry.note_updated_at > _utc(latest[1])
            note = entry.note if newer else latest[0]
            changed = latest is None or note != latest[0]
            if newer:
                timestamp = entry.note_updated_at.astimezone(UTC).replace(tzinfo=None).isoformat(sep=" ")
                save_paper_note(connection, record.paper_id, note, updated_at=timestamp)
            if settings.integrations.obsidian_enabled and (
                changed or current.summary_status != "summarized" or not _has_note(settings, current)
            ):
                current.summary_status = "summarized"
                note_path = export_note(storage, current, note)
                store_artifact(connection, record.paper_id, "obsidian", note_path)
                exported += 1
            set_summary_status(connection, record.paper_id, "summarized")
        import_cloud_call_logs(connection, str(manifest.run_uuid), manifest.llm_usage_logs, manifest.external_api_logs)
        connection.execute("INSERT INTO cloud_sync_manifests (filename) VALUES (?)", (manifest.filename,))
    return exported


def _was_imported(connection: sqlite3.Connection, name: str) -> bool:
    return connection.execute("SELECT 1 FROM cloud_sync_manifests WHERE filename = ?", (name,)).fetchone() is not None


def _pdf_parts(value: str) -> tuple[str, ...]:
    raw = tuple(value.split("/"))
    if (
        len(raw) != 4 or raw[0] != "PDFs" or PurePosixPath(value).suffix.casefold() != ".pdf"
        or any(part in {"", ".", ".."} or sanitize_filename(part, max_length=255) != part for part in raw)
    ):
        raise ValueError("The PDF must be under PDFs/{year}/{category}/ in the Google Drive mount.")
    return raw


def _binding(root: Path, relative: str | None) -> Path | None:
    if relative is None:
        return None
    pdf = root.joinpath(*_pdf_parts(relative)).resolve()
    if not pdf.is_relative_to(root.resolve()):
        raise CodedError("The PDF points outside the Google Drive mount.", error_code="CLOUD_SYNC_FAILED")
    if not pdf.is_file():
        raise FileNotFoundError("The archived PDF has not synced yet.")
    return pdf


def _has_note(settings: Settings, paper: Paper) -> bool:
    if paper.obsidian_note_path is None:
        return False
    path = Path(paper.obsidian_note_path).resolve()
    return path.is_relative_to((settings.paths.obsidian_dir / "Papers").resolve()) and path.is_file()


def _utc(value: str) -> datetime:
    timestamp = datetime.fromisoformat(value)
    return timestamp.replace(tzinfo=UTC) if timestamp.tzinfo is None else timestamp.astimezone(UTC)
