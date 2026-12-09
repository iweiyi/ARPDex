from __future__ import annotations

import hashlib
import re
import sqlite3
import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import TYPE_CHECKING, Literal
from urllib.parse import unquote, urlsplit

from .config import DedupSettings

if TYPE_CHECKING:
    from .models import Paper

ARXIV_ID = re.compile(r"(\d{4}\.\d{4,5}|[a-z][a-z0-9.-]*/\d{7})(?:v[1-9]\d*)?", re.ASCII)
DOI = re.compile(r"10\.[0-9]{4,9}/\S+")
EXTERNAL_KEYS = ("doi", "semantic_scholar_id", "openalex_id")


def normalize_arxiv_id(value: str) -> str | None:
    text = value.strip().casefold().removeprefix("arxiv:").strip()
    if not text:
        return None
    url = urlsplit(text)
    if url.hostname in {"arxiv.org", "www.arxiv.org", "export.arxiv.org"}:
        text = re.sub(r"^/(?:abs|pdf|html)/", "", unquote(url.path)).removesuffix(".pdf")
    match = ARXIV_ID.fullmatch(text)
    if match is None:
        raise ValueError("invalid arXiv ID")
    return match[1]


def normalize_doi(value: str) -> str | None:
    text = value.strip().casefold().removeprefix("doi:").strip()
    if not text:
        return None
    url = urlsplit(text)
    if url.hostname in {"doi.org", "dx.doi.org", "www.doi.org"}:
        text = unquote(url.path.lstrip("/")).casefold()
    if DOI.fullmatch(text) is None:
        raise ValueError("invalid DOI")
    return text


def normalize_external_id(value: str, *, hosts: set[str]) -> str | None:
    text = value.strip().casefold()
    url = urlsplit(text)
    if url.hostname in hosts:
        text = unquote(url.path.rstrip("/").rsplit("/", 1)[-1]).casefold()
    if re.search(r"\s|[/?#]", text):
        raise ValueError("invalid external paper ID")
    return text or None


def normalize_title(title: str) -> str:
    text = unicodedata.normalize("NFKC", title).casefold()
    text = text.replace("'", "").replace("’", "")
    words = "".join(" " if unicodedata.category(char).startswith("P") else char for char in text)
    return " ".join(words.split())


def title_fingerprint(normalized_title: str) -> str:
    return hashlib.sha256(normalized_title.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class DedupMatch:
    paper_id: int
    method: Literal["arxiv_id", "doi", "semantic_scholar_id", "openalex_id", "title_exact", "title_similar"]
    similarity: float = 1.0


class IdentityConflictError(ValueError):
    """The incoming identifiers point to different stored papers."""


def find_duplicate(
    connection: sqlite3.Connection, paper: Paper, settings: DedupSettings
) -> DedupMatch | None:
    identity = ("arxiv_id", *EXTERNAL_KEYS)
    matches = []
    for key in identity:
        value = getattr(paper, key)
        if value is None:
            continue
        row = connection.execute(f"SELECT id FROM papers WHERE {key} = ?", (value,)).fetchone()
        if row is not None:
            matches.append(DedupMatch(row[0], key))
    if matches:
        if any(match.paper_id != matches[0].paper_id for match in matches):
            raise IdentityConflictError("strong identifiers refer to different papers")
        return matches[0]

    titles = "SELECT id, arxiv_id, doi, semantic_scholar_id, openalex_id, normalized_title FROM papers"
    exact_rows = connection.execute(
        f"{titles} WHERE dedup_fingerprint = ? ORDER BY id", (paper.dedup_fingerprint,)
    )
    for row in exact_rows:
        if row["normalized_title"] == paper.normalized_title and _compatible(row, paper):
            return DedupMatch(row["id"], "title_exact")

    if len(paper.normalized_title) < settings.fuzzy_title_min_length:
        return None
    candidates = connection.execute(
        f"{titles} WHERE length(normalized_title) >= ? ORDER BY id", (settings.fuzzy_title_min_length,)
    )
    best = None
    for row in candidates:
        if not _compatible(row, paper):
            continue
        left, right = sorted((paper.normalized_title, row["normalized_title"]))
        matcher = SequenceMatcher(None, left, right, autojunk=False)
        threshold = settings.title_similarity_threshold if best is None else best.similarity
        if matcher.real_quick_ratio() < threshold or matcher.quick_ratio() < threshold:
            continue
        similarity = matcher.ratio()
        if similarity >= settings.title_similarity_threshold and (best is None or similarity > best.similarity):
            best = DedupMatch(row["id"], "title_similar", similarity)
    return best


def _compatible(row: sqlite3.Row, paper: Paper) -> bool:
    for key in ("arxiv_id", *EXTERNAL_KEYS):
        value = getattr(paper, key)
        if value and row[key] and value != row[key]:
            return False
    return True
