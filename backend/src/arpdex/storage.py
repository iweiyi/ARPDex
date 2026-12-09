from __future__ import annotations

import hashlib
import json
import re
import shutil
import unicodedata
from abc import ABC, abstractmethod
from collections.abc import Callable
from pathlib import Path, PurePosixPath
from tempfile import NamedTemporaryFile
from typing import BinaryIO

import httpx

from .config import Credentials, Paths, Settings
from .drive_api import DriveAPIError, DriveClient
from .models import Paper

WINDOWS_FORBIDDEN = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
WINDOWS_DEVICE = re.compile(r"(?:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|COM[1-9]|LPT[1-9])", re.IGNORECASE)


def sanitize_filename(value: str, *, max_length: int = 100) -> str:
    if max_length < 1:
        raise ValueError("filename length must be positive")
    value = unicodedata.normalize("NFKC", value).strip()
    value = WINDOWS_FORBIDDEN.sub("_", value)
    value = re.sub(r"\s+", "_", value).strip(". ")
    value = value.encode("utf-16-le")[:max_length * 2].decode("utf-16-le", errors="ignore").rstrip(". ")
    if WINDOWS_DEVICE.fullmatch(value.split(".", 1)[0]):
        value = "_" + value
        value = value.encode("utf-16-le")[:max_length * 2].decode("utf-16-le", errors="ignore").rstrip(". ")
    return value or "_"


class StorageAdapter(ABC):
    @abstractmethod
    def archive_pdf(self, source: Path, paper: Paper) -> Path | str:
        """Archive a PDF and return its local path or remote locator."""

    @abstractmethod
    def write_obsidian_note(self, paper: Paper, markdown: str) -> Path | str:
        """Write a note and return its local path or remote locator."""

    @abstractmethod
    def write_obsidian_report(self, filename: str, markdown: str) -> Path | str:
        """Write a trend report note under Obsidian Reports directory."""


class LocalDriveAdapter(StorageAdapter):
    """Archive files to a local filesystem path, including a mounted Drive when configured."""

    def __init__(self, paths: Paths) -> None:
        self.paths = paths

    def archive_pdf(self, source: Path, paper: Paper) -> Path:
        destination = self.paths.gdrive_dir.joinpath(*_pdf_path(paper).parts)
        with source.open("rb") as pdf:
            _atomic_write(destination, lambda output: shutil.copyfileobj(pdf, output))
        return destination

    def write_obsidian_note(self, paper: Paper, markdown: str) -> Path:
        root = self.paths.obsidian_dir / "Papers"
        destination = self.paths.obsidian_dir.joinpath(*_note_path(paper).parts)
        if paper.obsidian_note_path:
            previous = Path(paper.obsidian_note_path)
            if previous.is_absolute() and previous.suffix.lower() == ".md" and previous.resolve().is_relative_to(root.resolve()):
                destination = previous
        _atomic_write(destination, lambda output: output.write(markdown.encode("utf-8")))
        return destination

    def write_obsidian_report(self, filename: str, markdown: str) -> Path:
        destination = self.paths.obsidian_dir / "Reports" / _report_name(filename)
        _atomic_write(destination, lambda output: output.write(markdown.encode("utf-8")))
        return destination


class GoogleDriveAPIAdapter(StorageAdapter):
    def __init__(self, client: httpx.Client, credentials: Credentials) -> None:
        self.drive = DriveClient(client, credentials)

    def archive_pdf(self, source: Path, paper: Paper) -> str:
        return self.drive.upload(_pdf_path(paper), source, "application/pdf")

    def write_obsidian_note(self, paper: Paper, markdown: str) -> str:
        path = PurePosixPath("ObsidianNotes") / _note_path(paper)
        parts = (paper.obsidian_note_path or "").split("/")
        if (
            len(parts) == 4 and parts[:2] == ["ObsidianNotes", "Papers"] and parts[-1].endswith(".md")
            and all(_safe_segment(part) for part in parts)
        ):
            path = PurePosixPath(*parts)
        return self.drive.upload(path, markdown.encode("utf-8"), "text/markdown; charset=UTF-8")

    def write_obsidian_report(self, filename: str, markdown: str) -> str:
        path = PurePosixPath("ObsidianNotes", "Reports", _report_name(filename))
        return self.drive.upload(path, markdown.encode("utf-8"), "text/markdown; charset=UTF-8")

    def write_sync_manifest(self, name: str, payload: dict) -> str:
        if not name.endswith(".json") or not _safe_segment(name):
            raise ValueError("Invalid sync manifest filename.")
        content = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
        return self.drive.upload(PurePosixPath("SyncState", name), content, "application/json; charset=UTF-8")


def daily_storage(settings: Settings, client: httpx.Client, *, cloud: bool) -> StorageAdapter:
    if not cloud:
        return LocalDriveAdapter(settings.paths)
    if not settings.integrations.drive_enabled:
        raise DriveAPIError("Google Drive integration is disabled.", error_code="DRIVE_DISABLED")
    return GoogleDriveAPIAdapter(client, settings.credentials)


def _safe_segment(part: str) -> bool:
    return part not in {"", ".", ".."} and sanitize_filename(part, max_length=255) == part


def _paper_year(paper: Paper) -> str:
    return str(paper.published_date.year) if paper.published_date else "unknown"


def _pdf_path(paper: Paper) -> PurePosixPath:
    year = _paper_year(paper)
    category = sanitize_filename(paper.category or "uncategorized", max_length=48)
    author = sanitize_filename(paper.authors[0] if paper.authors else "unknown-author", max_length=40)
    title = sanitize_filename(paper.title, max_length=72)
    return PurePosixPath("PDFs", year, category, f"{year}_{author}_{title}_{_paper_key(paper)}.pdf")


def _note_path(paper: Paper) -> PurePosixPath:
    return PurePosixPath("Papers", _paper_year(paper), f"{_paper_key(paper)}.md")


def _report_name(filename: str) -> str:
    stem = filename[:-3] if filename.casefold().endswith(".md") else filename
    return f"{sanitize_filename(stem, max_length=100)}.md"


def _paper_key(paper: Paper) -> str:
    if paper.arxiv_id:
        return sanitize_filename(paper.arxiv_id, max_length=40)
    for kind, identifier in (("doi", paper.doi), ("s2", paper.semantic_scholar_id), ("openalex", paper.openalex_id)):
        if identifier:
            digest = hashlib.sha256(identifier.encode("utf-8")).hexdigest()
            return f"{kind}-{digest[:24]}"
    return f"title-{paper.dedup_fingerprint[:24]}"


def _atomic_write(destination: Path, write: Callable[[BinaryIO], object]) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    temp_path = None
    try:
        with NamedTemporaryFile(mode="wb", dir=destination.parent, prefix=".arpdex-", delete=False) as output:
            temp_path = Path(output.name)
            write(output)
        temp_path.replace(destination)
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)
