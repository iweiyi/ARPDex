from __future__ import annotations

import hashlib
import heapq
import math
import sqlite3
import struct
from collections import defaultdict
from collections.abc import Iterator, Sequence
from itertools import chain

from ..db import search_papers
from .embeddings import EmbeddingProvider, EmbeddingUnavailable

DOCUMENT_FIELDS = ("title", "tags", "summary", "abstract")
RRF_K = 60


def _document(row: sqlite3.Row) -> str:
    return "\n".join(row[key] for key in DOCUMENT_FIELDS if row[key])


def _content_hash(document: str) -> str:
    return hashlib.sha256(document.encode("utf-8")).hexdigest()


def _unit_vector(values: Sequence[float]) -> list[float]:
    norm = math.hypot(*values)
    if not math.isfinite(norm) or norm <= 0:
        raise ValueError("embedding vector must be nonempty, finite and nonzero")
    return [value / norm for value in values]


def index_embeddings(connection: sqlite3.Connection, embedder: EmbeddingProvider, *, limit: int = 200) -> int:
    if limit < 1:
        raise ValueError("limit must be positive")
    pending = []
    rows = connection.execute(
        """SELECT content.*, embeddings.content_hash FROM paper_search_content AS content
           LEFT JOIN paper_embeddings AS embeddings ON embeddings.paper_id = content.rowid AND embeddings.model = ?
           ORDER BY content.rowid""",
        (embedder.model,),
    )
    for row in rows:
        document = _document(row)
        digest = _content_hash(document)
        if digest != row["content_hash"]:
            pending.append((row["rowid"], document, digest))
            if len(pending) == limit:
                break
    rows.close()
    if not pending:
        return 0

    vectors = [_unit_vector(vector) for vector in embedder.embed([document for _, document, _ in pending])]
    if len(vectors) != len(pending) or len({len(vector) for vector in vectors}) != 1:
        raise ValueError("embedding provider returned inconsistent vector dimensions or count")
    if not connection.in_transaction:
        connection.execute("BEGIN IMMEDIATE")

    updated = 0
    for (paper_id, _, digest), vector in zip(pending, vectors, strict=True):
        current = connection.execute("SELECT * FROM paper_search_content WHERE rowid = ?", (paper_id,)).fetchone()
        if current is None or _content_hash(_document(current)) != digest:
            continue
        connection.execute(
            """INSERT INTO paper_embeddings (paper_id, model, dims, vector, content_hash) VALUES (?, ?, ?, ?, ?)
               ON CONFLICT (paper_id, model) DO UPDATE SET dims = excluded.dims, vector = excluded.vector,
                   content_hash = excluded.content_hash, updated_at = CURRENT_TIMESTAMP""",
            (paper_id, embedder.model, len(vector), struct.pack(f"<{len(vector)}f", *vector), digest),
        )
        updated += 1
    return updated


def hybrid_search(
    connection: sqlite3.Connection, query: str, *, embedder: EmbeddingProvider | None = None, limit: int = 20,
) -> list[sqlite3.Row]:
    if limit < 1:
        raise ValueError("limit must be positive")
    if not query.strip():
        return []
    candidates = 4 * limit if embedder is not None else limit
    lexical = search_papers(connection, query, limit=candidates)
    if embedder is None or not connection.execute(
        "SELECT 1 FROM sqlite_schema WHERE type = 'table' AND name = 'paper_embeddings'"
    ).fetchone():
        return lexical[:limit]

    vectors = connection.execute(
        """SELECT e.paper_id, e.dims, e.vector, e.content_hash, content.title, content.tags, content.summary, content.abstract
           FROM paper_embeddings AS e JOIN paper_search_content AS content ON content.rowid = e.paper_id
           WHERE e.model = ?""",
        (embedder.model,),
    )
    first = vectors.fetchone()
    if first is None:
        return lexical[:limit]
    try:
        encoded, = embedder.embed([query.strip()])
        query_vector = _unit_vector(encoded)
    except (EmbeddingUnavailable, ValueError):
        vectors.close()
        return lexical[:limit]

    semantic = heapq.nlargest(candidates, _positive_similarities(first, vectors, query_vector))
    if not semantic:
        return lexical[:limit]
    scores = defaultdict(float)
    for ranking in ([row["id"] for row in lexical], [-negative_id for _, negative_id in semantic]):
        for rank, paper_id in enumerate(ranking, start=1):
            scores[paper_id] += 1 / (RRF_K + rank)
    ids = sorted(scores, key=lambda paper_id: (-scores[paper_id], paper_id))[:limit]
    parameters = ",".join("?" for _ in ids)
    rows = {row["id"]: row for row in connection.execute(f"SELECT * FROM papers WHERE id IN ({parameters})", ids)}
    return [rows[paper_id] for paper_id in ids if paper_id in rows]


def _positive_similarities(first: sqlite3.Row, cursor: sqlite3.Cursor, query_vector: list[float]) -> Iterator[tuple[float, int]]:
    for row in chain((first,), cursor):
        if row["dims"] != len(query_vector) or row["content_hash"] != _content_hash(_document(row)):
            continue
        vector = struct.unpack(f"<{row['dims']}f", row["vector"])
        similarity = math.fsum(left * right for left, right in zip(query_vector, vector, strict=True))
        if similarity > 0:
            yield similarity, -row["paper_id"]
