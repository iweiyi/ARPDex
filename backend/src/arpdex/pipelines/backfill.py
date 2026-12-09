from __future__ import annotations

import sqlite3
from collections import Counter
from contextlib import closing
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal
from math import floor
from pathlib import Path

import httpx

from ..config import Settings, Topic
from ..db import connect, deduplicate_batch, initialize_database, merge_paper, save_ingestion_run, store_artifact
from ..dedup import IdentityConflictError
from ..fetchers.arxiv import ArxivClient, pdf_url as arxiv_pdf_url
from ..fetchers.http import FetchError, academic_logging
from ..fetchers.openalex import OpenAlexClient
from ..fetchers.semantic_scholar import SemanticScholarClient
from ..models import IngestionRun, IngestionStatus, Paper, PaperNote
from ..obsidian import export_note
from ..storage import StorageAdapter
from .pdf import PDFDownloadError, download_pdf, has_local_pdf
from .scoring import score_paper, top_venue


@dataclass(frozen=True)
class BackfillOptions:
    years: int
    target: int
    topic: str | None = None
    dry_run: bool = False
    skip_s2: bool = False


@dataclass
class BackfillResult:
    papers: list[Paper]
    year_targets: dict[int, int]
    topic_targets: dict[str, int]
    audit: IngestionRun
    candidate_duplicates: int = 0
    run_id: int | None = None
    errors: list[str] = field(default_factory=list)


def year_quotas(current_year: int, years: int, target: int, weights: list[float]) -> dict[int, int]:
    year_order = range(current_year, current_year - years, -1)
    ranked_weights = [Decimal(str(weights[min(index, len(weights) - 1)])) for index in range(years)]
    total_weight = sum(ranked_weights)
    exact = [target * (weight / total_weight) for weight in ranked_weights]
    quotas = [floor(value) for value in exact]
    remainder = target - sum(quotas)
    ranks = sorted(range(years), key=lambda index: (-(exact[index] - quotas[index]), index))
    for index in ranks[:remainder]:
        quotas[index] += 1
    return dict(zip(year_order, quotas, strict=True))


class BackfillPipeline:
    def __init__(self, settings: Settings, client: httpx.Client, storage: StorageAdapter) -> None:
        self.settings = settings
        self.client = client
        self.storage = storage
        credentials = settings.credentials
        self.openalex = OpenAlexClient(
            client, email=credentials.openalex_email,
            api_key=credentials.openalex_api_key.get_secret_value() if credentials.openalex_api_key else None,
        )
        self.semantic_scholar = SemanticScholarClient(
            client, api_key=credentials.s2_api_key.get_secret_value() if credentials.s2_api_key else None,
        )
        self.arxiv = ArxivClient(client)
        self.venues = {venue for topic in settings.topics.values() for venue in topic.venues}

    def run(self, options: BackfillOptions, *, today: date | None = None) -> BackfillResult:
        today = today or date.today()
        years = year_quotas(today.year, options.years, options.target, self.settings.backfill.year_weights)
        topic_keys = [options.topic] if options.topic else list(self.settings.topics)
        topics = {key: self.settings.topics[key] for key in topic_keys}
        matrix = _topic_matrix(years, topic_keys)
        topic_targets = {key: sum(year[key] for year in matrix.values()) for key in topic_keys}
        audit = IngestionRun(
            task="backfill", source="openalex,arxiv" if options.skip_s2 else "openalex,semantic_scholar,arxiv",
            status="running", started_at=datetime.now(UTC), window_start=date(min(years), 1, 1), window_end=today,
        )
        result = BackfillResult([], years, topic_targets, audit)
        if options.dry_run:
            self._plan(options, today, topics, matrix, result)
            _finish(result, "partial" if result.errors else "completed")
            return result

        path = self.settings.paths.sqlite_path
        initialize_database(path)
        with closing(connect(path)) as connection, academic_logging(path):
            with connection:
                result.run_id = save_ingestion_run(connection, audit)
            try:
                self._plan(options, today, topics, matrix, result)
                for paper in result.papers:
                    self._import_paper(connection, paper, result)
                _finish(result, "partial" if result.errors else "completed")
            except BaseException as error:
                result.errors.append(str(error) if isinstance(error, FetchError) else type(error).__name__)
                _finish(result, "failed")
                raise
            finally:
                with connection:
                    save_ingestion_run(connection, audit, result.run_id)
        return result

    def _plan(
        self, options: BackfillOptions, today: date, topics: dict[str, Topic],
        matrix: dict[int, dict[str, int]], result: BackfillResult,
    ) -> None:
        fetched = []
        successful_queries = 0
        for year, quotas in matrix.items():
            if not sum(quotas.values()):
                continue
            for key, topic in topics.items():
                limit = min(10_000, max(12, quotas[key] * self.settings.backfill.candidate_multiplier))
                try:
                    for paper in self.openalex.search(topic.search_terms or topic.keywords, start_year=year, end_year=year, limit=limit):
                        result.audit.fetched_count += 1
                        if paper.published_date and paper.published_date <= today and paper.published_date.year == year:
                            fetched.append(paper)
                    successful_queries += 1
                except FetchError as error:
                    result.errors.append(f"{year} {key} {error}")
        if not successful_queries and not fetched:
            raise FetchError("OpenAlex queries failed: " + " | ".join(dict.fromkeys(result.errors)))

        candidates, result.candidate_duplicates = self._deduplicate(fetched, result)
        if not options.skip_s2:
            self._enrich_s2(candidates, result)
        self._enrich_arxiv(candidates, result)
        candidates, enrichment_duplicates = self._deduplicate(candidates, result)
        result.candidate_duplicates += enrichment_duplicates

        ranked = [score_paper(paper, topics, today=today, venues=self.venues) for paper in candidates]
        ranked = sorted((paper for paper in ranked if paper.tags), key=_rank_key)
        result.papers = _select_papers(ranked, matrix)

    def _deduplicate(self, papers: list[Paper], result: BackfillResult) -> tuple[list[Paper], int]:
        batch = deduplicate_batch(papers, self.settings.dedup)
        if batch.conflicts:
            result.errors.append(f"{batch.conflicts} candidates skipped: conflicting paper IDs")
        return batch.papers, batch.duplicates

    def _enrich_s2(self, papers: list[Paper], result: BackfillResult) -> None:
        keys = [self.semantic_scholar.paper_key(paper) for paper in papers]
        metadata, errors = self.semantic_scholar.lookup([key for key in keys if key])
        result.errors.extend(errors)
        for index, (paper, key) in enumerate(zip(papers, keys, strict=True)):
            match = metadata.get(key)
            if match is None:
                continue
            venue = next((name for name in match.venues if top_venue(name, self.venues)), None)
            updates = {
                "semantic_scholar_id": paper.semantic_scholar_id or match.paper_id,
                "arxiv_id": paper.arxiv_id or match.arxiv_id,
                "doi": paper.doi or match.doi,
                "venue": paper.venue if top_venue(paper.venue, self.venues) else venue or paper.venue or next(iter(match.venues), None),
                "pdf_url": paper.pdf_url or match.pdf_url,
                "citation_count": max(paper.citation_count, match.citation_count),
                "influential_citation_count": max(paper.influential_citation_count, match.influential_citation_count),
            }
            try:
                papers[index] = Paper.model_validate(paper.model_dump() | updates)
            except ValueError:
                result.errors.append("Semantic Scholar: invalid identifiers in enrichment")

    def _enrich_arxiv(self, papers: list[Paper], result: BackfillResult) -> None:
        ids = [paper.arxiv_id for paper in papers if paper.arxiv_id and (
            not paper.abstract or not paper.published_date or (paper.published_date.month, paper.published_date.day) == (1, 1)
        )]
        try:
            entries = self.arxiv.by_ids(ids)
        except FetchError as error:
            result.errors.append(str(error))
            entries = {}
        for paper in papers:
            if not paper.arxiv_id:
                continue
            if not paper.pdf_url:
                paper.pdf_url = arxiv_pdf_url(paper.arxiv_id)
            entry = entries.get(paper.arxiv_id)
            if entry is None:
                continue
            paper.abstract = paper.abstract or entry.abstract
            paper.doi = paper.doi or entry.doi
            paper.code_url = paper.code_url or entry.code_url
            if entry.published_date and (paper.published_date is None or entry.published_date.year == paper.published_date.year):
                paper.published_date = entry.published_date

    def _import_paper(self, connection: sqlite3.Connection, paper: Paper, result: BackfillResult) -> None:
        audit = result.audit
        try:
            with connection:
                imported = merge_paper(connection, paper, self.settings.dedup)
                audit.duplicate_count += imported.match is not None
                audit.inserted_count += imported.match is None
                save_ingestion_run(connection, audit, result.run_id)
        except IdentityConflictError:
            result.errors.append("candidate skipped: IDs refer to different stored papers")
            return

        stored = imported.paper
        paper_id = imported.paper_id
        if stored.pdf_url and stored.score is not None and stored.score >= self.settings.screening.min_score:
            if not has_local_pdf(stored.pdf_path):
                try:
                    locator = download_pdf(self.client, self.storage, stored)
                except (PDFDownloadError, httpx.HTTPError, httpx.InvalidURL, OSError) as error:
                    detail = str(error) if isinstance(error, PDFDownloadError) else type(error).__name__
                    result.errors.append(f"paper {paper_id}: {detail}")
                else:
                    with connection:
                        store_artifact(connection, paper_id, "pdf", locator)
                        audit.pdf_download_count += 1
                        save_ingestion_run(connection, audit, result.run_id)
                    stored.pdf_path = str(locator)

        if (
            not self.settings.integrations.obsidian_enabled or stored.summary_status == "summarized"
            or (stored.obsidian_note_path and Path(stored.obsidian_note_path).is_file())
        ):
            return
        try:
            note = PaperNote(source_version="metadata", related_topics=stored.tags)
            locator = export_note(self.storage, stored, note, target_language=self.settings.effective_language)
        except OSError as error:
            result.errors.append(f"paper {paper_id}: Obsidian export {type(error).__name__}")
        else:
            with connection:
                store_artifact(connection, paper_id, "obsidian", locator)


def _topic_matrix(year_targets: dict[int, int], topics: list[str]) -> dict[int, dict[str, int]]:
    quotas = {}
    offset = 0
    for year, target in year_targets.items():
        each, extra = divmod(target, len(topics))
        quotas[year] = {key: each for key in topics}
        for index in range(extra):
            quotas[year][topics[(offset + index) % len(topics)]] += 1
        offset += extra
    return quotas


def _select_papers(ranked: list[Paper], matrix: dict[int, dict[str, int]]) -> list[Paper]:
    selected = []
    for year, goals in matrix.items():
        used = Counter()
        overflow = []
        for paper in ranked:
            if paper.published_date is None or paper.published_date.year != year:
                continue
            key = paper.category
            if used[key] < goals.get(key, 0):
                used[key] += 1
                selected.append(paper)
            else:
                overflow.append(paper)
        selected.extend(overflow[:sum(goals.values()) - sum(used.values())])
    return sorted(selected, key=_rank_key)


def _rank_key(paper: Paper) -> tuple[float, int, str]:
    return -(paper.score or 0), -(paper.published_date or date.min).toordinal(), paper.normalized_title


def _finish(result: BackfillResult, status: IngestionStatus) -> None:
    result.audit.status = status
    result.audit.finished_at = datetime.now(UTC)
    result.audit.error = "\n".join(dict.fromkeys(result.errors)) or None
