from __future__ import annotations

from contextlib import closing
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, Query
from fastapi.responses import FileResponse

from ...db import (
    connect,
    get_latest_note,
    get_paper,
    paper_from_row,
    query_papers,
    store_artifact,
    update_paper_fields,
)
from ...errors import ErrorInfo, SHOWCASE_READ_ONLY
from ...models import Paper, PaperNote, ReadStatus, SummaryStatus
from ...obsidian import export_note
from ...pipelines.pdf import has_local_pdf
from ...pipelines.summarize import SummaryPipeline
from ..deps import AppState, get_app_state, resolve_safe_pdf
from ..errors import APIError
from ..schemas import PaperUpdateRequest, ResummarizeRequest

router = APIRouter(prefix="/api/papers", tags=["papers"])


def _public_paper_url(value: str | None) -> str | None:
    if not value or "\\" in value or any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in value):
        return None
    try:
        parts = urlsplit(value)
        if (
            parts.scheme == "https"
            and parts.hostname
            and parts.username is None
            and parts.port != 0
            and not any(char in parts.netloc for char in "%<>^|`{}")
        ):
            return value
    except ValueError:
        pass
    return None


def _artifact_flags(
    pdf_path: str | None, obsidian_note_path: str | None, gdrive_dir: Path
) -> tuple[bool, bool]:
    safe_pdf, within_drive = resolve_safe_pdf(pdf_path, gdrive_dir)
    pdf_exists = bool(within_drive and safe_pdf is not None and has_local_pdf(str(safe_pdf)))
    obsidian_exists = bool(obsidian_note_path and Path(obsidian_note_path).is_file())
    return pdf_exists, obsidian_exists


def _paper_artifacts(item: dict[str, Any], state: AppState) -> dict[str, bool]:
    item["pdf_url"] = _public_paper_url(item.get("pdf_url"))
    item["source_url"] = _public_paper_url(item.get("source_url"))
    if state.read_only:
        item.update(pdf_path=None, obsidian_note_path=None, summary_error=None)
        return {"pdf_exists": False, "obsidian_exists": False}
    pdf_exists, obsidian_exists = _artifact_flags(
        item.get("pdf_path"), item.get("obsidian_note_path"),
        state.settings.paths.gdrive_dir,
    )
    return {"pdf_exists": pdf_exists, "obsidian_exists": obsidian_exists}


def _paper_detail_payload(
    connection, state: AppState, paper_id: int
) -> dict[str, Any]:
    row = connection.execute("SELECT * FROM papers WHERE id = ?", (paper_id,)).fetchone()
    if row is None:
        raise APIError(404, "paper not found", "PAPER_NOT_FOUND", paper_id=paper_id)
    paper = paper_from_row(row)
    note_pair = get_latest_note(connection, paper_id)
    item = paper.model_dump(mode="json") | {"id": int(row["id"]), "created_at": row["created_at"]}
    artifacts = _paper_artifacts(item, state)
    return {
        "paper": item,
        "note": note_pair[0].model_dump(mode="json", exclude={"language"}) if note_pair else None,
        "note_updated_at": note_pair[1] if note_pair else None,
        **artifacts,
    }


@router.get("")
def list_papers(
    q: str | None = None,
    category: str | None = None,
    read_status: ReadStatus | None = None,
    summary_status: SummaryStatus | None = None,
    year: int | None = Query(default=None, ge=1900, le=2100),
    min_score: float | None = Query(default=None, ge=0, le=100),
    source: str | None = None,
    sort_by: Literal[
        "relevance", "score", "published_date", "citation_count", "hf_upvotes", "created_at"
    ] | None = None,
    sort_order: Literal["asc", "desc"] = "desc",
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    state: AppState = Depends(get_app_state),
) -> dict[str, Any]:
    embedder = state.embedder_factory(state.settings, False) if q and q.strip() else None
    with closing(connect(state.settings.paths.sqlite_path, read_only=state.read_only)) as connection:
        result = query_papers(
            connection,
            q=q,
            embedder=embedder,
            category=category or None,
            read_status=read_status,
            summary_status=summary_status,
            year=year,
            min_score=min_score,
            source=source or None,
            sort_by=sort_by,
            sort_order=sort_order,
            page=page,
            page_size=page_size,
        )

    for item in result["items"]:
        item.update(_paper_artifacts(item, state))
    return result


@router.get("/{paper_id}")
def get_paper_detail(paper_id: int, state: AppState = Depends(get_app_state)) -> dict[str, Any]:
    with closing(connect(state.settings.paths.sqlite_path, read_only=state.read_only)) as connection:
        return _paper_detail_payload(connection, state, paper_id)


@router.patch("/{paper_id}")
def update_paper(
    paper_id: int,
    payload: PaperUpdateRequest,
    state: AppState = Depends(get_app_state),
) -> dict[str, Any]:
    editable = payload.model_fields_set & {"read_status", "category", "tags", "score"}
    changes = {field: getattr(payload, field) for field in editable}
    obsidian_synced = False

    with closing(connect(state.settings.paths.sqlite_path)) as connection:
        with connection:
            updated: Paper | None = update_paper_fields(connection, paper_id, **changes)
        if updated is None:
            raise APIError(404, "paper not found", "PAPER_NOT_FOUND", paper_id=paper_id)

        if (
            state.settings.integrations.obsidian_enabled
            and payload.sync_obsidian
            and updated.obsidian_note_path
            and Path(updated.obsidian_note_path).is_file()
        ):
            note_pair = get_latest_note(connection, paper_id)
            note = (
                note_pair[0]
                if note_pair is not None
                else PaperNote(
                    source_version="metadata", related_topics=updated.tags, language=state.settings.effective_language,
                )
            )
            try:
                storage = state.storage_factory(state.settings)
                locator = export_note(storage, updated, note)
            except (OSError, ValueError, NotImplementedError) as error:
                raise APIError(500, "Paper note export failed.", "PAPER_NOTE_EXPORT_FAILED", paper_id=paper_id) from error
            with connection:
                store_artifact(connection, paper_id, "obsidian", locator)
            obsidian_synced = True

        detail = _paper_detail_payload(connection, state, paper_id)
    return detail | {"obsidian_synced": obsidian_synced}


@router.post("/{paper_id}/resummarize")
async def resummarize_paper(
    paper_id: int,
    payload: ResummarizeRequest | None = None,
    state: AppState = Depends(get_app_state),
) -> dict[str, Any]:
    settings = state.settings
    with closing(connect(settings.paths.sqlite_path)) as connection:
        if get_paper(connection, paper_id) is None:
            raise APIError(404, "paper not found", "PAPER_NOT_FOUND", paper_id=paper_id)

        with state.sync_http_factory() as http_client:
            async with state.async_http_factory() as async_client:
                router_instance = state.router_factory(settings, async_client)
                storage = state.storage_factory(settings)
                outcome = await SummaryPipeline(settings, http_client, router_instance, storage).summarize(
                    connection, paper_id, force=True, target_language=payload.language if payload else None,
                )

        if outcome.error:
            info = outcome.error_info or ErrorInfo("Paper summarization failed.", "SUMMARY_FAILED", {"paper_id": paper_id})
            status_code = 400 if info.error_code == "MISSING_API_KEY" else 502
            raise APIError.from_info(status_code, info)

        detail = _paper_detail_payload(connection, state, paper_id)
    return detail | {
        "archived_pdf": outcome.archived_pdf,
        "warning": outcome.warning,
    }


@router.get("/{paper_id}/pdf")
def stream_paper_pdf(
    paper_id: int,
    download: bool = False,
    state: AppState = Depends(get_app_state),
) -> FileResponse:
    if state.read_only:
        raise APIError.from_info(403, SHOWCASE_READ_ONLY)
    with closing(connect(state.settings.paths.sqlite_path)) as connection:
        paper = get_paper(connection, paper_id)
    if paper is None:
        raise APIError(404, "paper not found", "PAPER_NOT_FOUND", paper_id=paper_id)
    if not paper.pdf_path:
        raise APIError(404, "paper has no archived PDF", "PAPER_PDF_NOT_ARCHIVED", paper_id=paper_id)

    safe_path, within_gdrive = resolve_safe_pdf(paper.pdf_path, state.settings.paths.gdrive_dir)
    if not within_gdrive:
        raise APIError(403, "PDF path is outside configured Google Drive directory", "PAPER_PDF_PATH_FORBIDDEN", paper_id=paper_id)
    if safe_path is None or not has_local_pdf(str(safe_path)):
        raise APIError(404, "PDF file not found or invalid", "PAPER_PDF_UNAVAILABLE", paper_id=paper_id)

    disposition = "attachment" if download else "inline"
    return FileResponse(
        path=safe_path,
        media_type="application/pdf",
        filename=safe_path.name,
        content_disposition_type=disposition,
    )
