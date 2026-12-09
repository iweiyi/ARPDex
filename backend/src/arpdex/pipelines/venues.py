from __future__ import annotations

import sqlite3
from contextlib import closing
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path

import httpx

from ..config import Settings
from ..db import connect, deduplicate_batch, initialize_database, merge_paper, save_ingestion_run, store_artifact
from ..dedup import IdentityConflictError
from ..drive_api import DriveAPIError
from ..fetchers import acl_anthology, cvf, openreview, pmlr
from ..fetchers.http import FetchError, academic_logging
from ..fetchers.venue_metadata import MAX_VENUE_LIMIT
from ..models import IngestionRun, Paper, PaperNote
from ..obsidian import export_note
from ..storage import GoogleDriveAPIAdapter, LocalDriveAdapter, StorageAdapter
from .pdf import PDFDownloadError, download_pdf, has_local_pdf
from .scoring import score_paper

VENUE_CLIENTS = {
    openreview.SOURCE: openreview.OpenReviewClient,
    acl_anthology.SOURCE: acl_anthology.ACLAnthologyClient,
    pmlr.SOURCE: pmlr.PMLRClient,
    cvf.SOURCE: cvf.CVFOpenAccessClient,
}
SUPPORTED_VENUE_SOURCES = tuple(VENUE_CLIENTS)
DEFAULT_VENUE_LIMIT = 30
TOP_VENUES = {*openreview.VENUES, *acl_anthology.VENUES, *pmlr.VENUES, *cvf.VENUES}


def validate_venue_sources(sources: list[str]) -> list[str]:
    if not sources or any(source not in VENUE_CLIENTS for source in sources):
        raise ValueError(f"sources must be selected from {', '.join(SUPPORTED_VENUE_SOURCES)}")
    return list(dict.fromkeys(sources))


@dataclass
class VenueSyncOptions:
    sources: list[str]
    year: int
    limit_per_source: int = DEFAULT_VENUE_LIMIT
    dry_run: bool = False

    def __post_init__(self) -> None:
        self.sources = validate_venue_sources(self.sources)
        if not 1900 <= self.year <= 2100:
            raise ValueError("year must be between 1900 and 2100")
        if not 1 <= self.limit_per_source <= MAX_VENUE_LIMIT:
            raise ValueError(f"limit must be between 1 and {MAX_VENUE_LIMIT}")


@dataclass
class VenueSyncResult:
    audit: IngestionRun
    source_counts: dict[str, int]
    papers: list[Paper] = field(default_factory=list)
    candidate_duplicates: int = 0
    failed_sources: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    run_id: int | None = None
    notes: int = 0


class VenueSyncPipeline:
    def __init__(self, settings: Settings, client: httpx.Client, storage: StorageAdapter | None = None) -> None:
        self.settings = settings
        self.client = client
        if storage is None or (isinstance(storage, GoogleDriveAPIAdapter) and not settings.integrations.drive_enabled):
            storage = LocalDriveAdapter(settings.paths)
        self.storage = storage

    def run(self, options: VenueSyncOptions, *, today: date | None = None) -> VenueSyncResult:
        today = today or date.today()
        audit = IngestionRun(
            task="venue_sync", source=",".join(options.sources), status="running", started_at=datetime.now(UTC),
            window_start=date(options.year, 1, 1), window_end=date(options.year, 12, 31),
        )
        result = VenueSyncResult(audit, dict.fromkeys(options.sources, 0))
        if options.dry_run:
            self._collect(options, result, today)
            _finish(result)
            return result

        path = self.settings.paths.sqlite_path
        initialize_database(path)
        with closing(connect(path)) as connection, academic_logging(path):
            with connection:
                result.run_id = save_ingestion_run(connection, audit)
            try:
                self._collect(options, result, today)
                for paper in result.papers:
                    self._import_paper(connection, paper, result)
                _finish(result)
            except BaseException as error:
                result.errors.append(type(error).__name__)
                _finish(result, failed=True)
                raise
            finally:
                with connection:
                    save_ingestion_run(connection, audit, result.run_id)
        return result

    def _collect(self, options: VenueSyncOptions, result: VenueSyncResult, today: date) -> None:
        candidates = []
        for source in options.sources:
            try:
                for paper in VENUE_CLIENTS[source](self.client).fetch(options.year, options.limit_per_source):
                    candidates.append(paper)
                    result.source_counts[source] += 1
            except FetchError as error:
                result.failed_sources.append(source)
                result.errors.append(str(error))
        result.audit.fetched_count = len(candidates)
        batch = deduplicate_batch(candidates, self.settings.dedup)
        result.candidate_duplicates = batch.duplicates
        if batch.conflicts:
            result.errors.append(f"Skipped {batch.conflicts} candidates with conflicting identifiers.")
        topics = self.settings.topics
        venues = TOP_VENUES | {venue for topic in topics.values() for venue in topic.venues}
        result.papers = sorted(
            (score_paper(paper, topics, today=today, venues=venues) for paper in batch.papers),
            key=lambda paper: (-(paper.score or 0), -(paper.published_date or date.min).toordinal(), paper.normalized_title),
        )

    def _import_paper(self, connection: sqlite3.Connection, paper: Paper, result: VenueSyncResult) -> None:
        try:
            with connection:
                imported = merge_paper(connection, paper, self.settings.dedup)
        except IdentityConflictError:
            result.errors.append("Candidate identifiers refer to different existing papers.")
            return
        result.audit.inserted_count += imported.match is None
        result.audit.duplicate_count += imported.match is not None
        stored, paper_id = imported.paper, imported.paper_id
        if stored.score is None or stored.score < self.settings.screening.min_score:
            return

        if stored.pdf_url and not has_local_pdf(stored.pdf_path):
            try:
                locator = download_pdf(self.client, self.storage, stored)
            except (PDFDownloadError, DriveAPIError, httpx.HTTPError, httpx.InvalidURL, OSError) as error:
                detail = str(error) if isinstance(error, (PDFDownloadError, DriveAPIError)) else type(error).__name__
                result.errors.append(f"Paper {paper_id} PDF archival failed ({detail}).")
            else:
                with connection:
                    store_artifact(connection, paper_id, "pdf", locator)
                stored.pdf_path = str(locator)
                result.audit.pdf_download_count += 1

        if (
            not self.settings.integrations.obsidian_enabled or stored.summary_status == "summarized"
            or (stored.obsidian_note_path and Path(stored.obsidian_note_path).is_file())
        ):
            return
        try:
            locator = export_note(
                self.storage, stored, PaperNote(source_version="metadata", related_topics=stored.tags),
                target_language=self.settings.effective_language,
            )
        except (DriveAPIError, OSError, ValueError) as error:
            result.errors.append(f"Paper {paper_id} note export failed ({type(error).__name__}).")
        else:
            with connection:
                store_artifact(connection, paper_id, "obsidian", locator)
            result.notes += 1


def _finish(result: VenueSyncResult, *, failed: bool = False) -> None:
    all_sources_failed = len(result.failed_sources) == len(result.source_counts) and not result.audit.fetched_count
    result.audit.status = "failed" if failed or all_sources_failed else "partial" if result.errors else "completed"
    result.audit.finished_at = datetime.now(UTC)
    result.audit.error = "\n".join(dict.fromkeys(result.errors)) or None
