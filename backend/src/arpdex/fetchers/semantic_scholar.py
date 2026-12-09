from __future__ import annotations

from dataclasses import dataclass
from itertools import batched

import httpx

from ..models import Paper
from .http import USER_AGENT, FetchError, RateLimit, clean_text, count, request

BATCH_URL = "https://api.semanticscholar.org/graph/v1/paper/batch"
FIELDS = "paperId,externalIds,venue,publicationVenue,openAccessPdf,citationCount,influentialCitationCount"


@dataclass(frozen=True)
class SemanticMetadata:
    paper_id: str | None
    arxiv_id: str | None
    doi: str | None
    venues: tuple[str, ...]
    pdf_url: str | None
    citation_count: int
    influential_citation_count: int


class SemanticScholarClient:
    def __init__(self, client: httpx.Client, *, api_key: str | None = None) -> None:
        self.client = client
        self.limiter = RateLimit(1.1)
        self.headers = {"User-Agent": USER_AGENT}
        if api_key:
            self.headers["x-api-key"] = api_key

    @staticmethod
    def paper_key(paper: Paper) -> str | None:
        if paper.doi:
            return f"DOI:{paper.doi}"
        if paper.arxiv_id:
            return f"ARXIV:{paper.arxiv_id}"
        return None

    def lookup(self, keys: list[str]) -> tuple[dict[str, SemanticMetadata], list[str]]:
        by_key = {}
        errors = []
        for batch in batched(dict.fromkeys(keys), 100):
            try:
                response = request(
                    self.client, self.limiter, "Semantic Scholar", "POST", BATCH_URL,
                    operation="paper_batch",
                    params={"fields": FIELDS}, headers=self.headers, json={"ids": list(batch)},
                ).json()
                if not isinstance(response, list) or len(response) != len(batch):
                    raise ValueError
            except FetchError as error:
                errors.append(str(error))
                break
            except ValueError:
                errors.append("Semantic Scholar: invalid batch response")
                break
            for key, record in zip(batch, response, strict=True):
                if record is None:
                    continue
                try:
                    by_key[key] = _parse_metadata(record)
                except (TypeError, AttributeError):
                    if "Semantic Scholar: invalid paper metadata" not in errors:
                        errors.append("Semantic Scholar: invalid paper metadata")
        return by_key, errors


def _parse_metadata(record: dict) -> SemanticMetadata:
    external = record.get("externalIds") or {}
    publication = record.get("publicationVenue") or {}
    alternate_names = publication.get("alternate_names") or []
    venue_names = (record.get("venue"), publication.get("name"), *alternate_names)
    return SemanticMetadata(
        paper_id=clean_text(record.get("paperId")) or None,
        arxiv_id=clean_text(external.get("ArXiv")) or None,
        doi=clean_text(external.get("DOI")) or None,
        venues=tuple(dict.fromkeys(name for value in venue_names if (name := clean_text(value)))),
        pdf_url=clean_text((record.get("openAccessPdf") or {}).get("url")) or None,
        citation_count=count(record.get("citationCount")),
        influential_citation_count=count(record.get("influentialCitationCount")),
    )
