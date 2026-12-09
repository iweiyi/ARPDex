from __future__ import annotations

import logging
from collections.abc import Iterable
from datetime import date
from typing import Callable

import httpx

from ..dedup import normalize_arxiv_id, normalize_doi
from ..models import Paper
from .arxiv import pdf_url as arxiv_pdf_url
from .http import USER_AGENT, FetchError, RateLimit, clean_text, code_url, count, request

WORKS_URL = "https://api.openalex.org/works"
WORK_FIELDS = (
    "id", "title", "display_name", "abstract_inverted_index", "authorships", "publication_date",
    "publication_year", "primary_location", "locations", "best_oa_location", "open_access", "ids", "doi", "cited_by_count",
)
logger = logging.getLogger(__name__)


def restore_abstract(index: dict[str, list[int]] | None) -> str:
    if not isinstance(index, dict):
        return ""
    words = {
        position: word
        for word, positions in index.items() if isinstance(positions, list)
        for position in positions if type(position) is int and position >= 0
    }
    return " ".join(words[position] for position in sorted(words))


class OpenAlexClient:
    def __init__(self, client: httpx.Client, *, email: str | None = None, api_key: str | None = None) -> None:
        self.client = client
        self.email = email
        self.api_key = api_key
        self.limiter = RateLimit(0.25)

    def search(self, keywords: Iterable[str], *, start_year: int, end_year: int, limit: int) -> Iterable[Paper]:
        if not 1 <= limit <= 10_000 or start_year > end_year:
            raise ValueError("OpenAlex search needs a valid year range and a limit between 1 and 10000")
        terms = [clean_text(term.replace('"', " ")) for term in keywords]
        search = " OR ".join(f'"{term}"' for term in terms if term)
        if not search:
            raise ValueError("OpenAlex search needs at least one keyword")
        page_size = min(limit, 100)
        params = {
            "search": search,
            "filter": f"from_publication_date:{start_year}-01-01,to_publication_date:{end_year}-12-31,is_retracted:false",
            "sort": "cited_by_count:desc",
            "select": ",".join(WORK_FIELDS),
            "per_page": page_size,
        }
        if self.email:
            params["mailto"] = self.email
        if self.api_key:
            params["api_key"] = self.api_key
        for offset in range(0, limit, page_size):
            response = request(
                self.client, self.limiter, "OpenAlex", "GET", WORKS_URL,
                operation="works",
                params=params | {"page": offset // page_size + 1}, headers={"User-Agent": USER_AGENT},
            )
            try:
                results = response.json()["results"]
                if not isinstance(results, list):
                    raise TypeError
            except (ValueError, KeyError, TypeError):
                raise FetchError("OpenAlex: invalid Works response") from None
            for work in results[:limit - offset]:
                try:
                    yield _parse_work(work)
                except (AttributeError, IndexError, TypeError, ValueError):
                    logger.warning("OpenAlex: skipped a work with invalid metadata")
            if len(results) < page_size:
                break


def _parse_work(work: dict) -> Paper:
    primary = work.get("primary_location") or {}
    best_oa = work.get("best_oa_location") or {}
    locations = [primary, best_oa, *(work.get("locations") or [])]
    ids = work.get("ids") or {}
    doi = _normalize_optional(normalize_doi, work.get("doi") or ids.get("doi"))
    arxiv_candidates = [ids.get("arxiv"), ids.get("arxiv_id"), work.get("arxiv_id")]
    if doi and doi.startswith("10.48550/arxiv."):
        arxiv_candidates.append(doi.removeprefix("10.48550/arxiv."))
    for location in locations:
        for key in ("landing_page_url", "pdf_url"):
            arxiv_candidates.append(location.get(key))
        location_id = clean_text(location.get("id"))
        if "oai:arxiv.org:" in location_id.casefold():
            arxiv_candidates.append(location_id.rsplit(":", 1)[-1])
    arxiv_id = next((identifier for value in arxiv_candidates if (identifier := _normalize_optional(normalize_arxiv_id, value))), None)
    venue = next((name for location in locations if (name := clean_text((location.get("source") or {}).get("display_name")))), None)
    pdf = best_oa.get("pdf_url") or next(
        (location["pdf_url"] for location in locations if location.get("is_oa") and location.get("pdf_url")), None
    )
    if not pdf and arxiv_id:
        pdf = arxiv_pdf_url(arxiv_id)
    oa_url = clean_text((work.get("open_access") or {}).get("oa_url"))
    if not pdf and oa_url.split("?", 1)[0].casefold().endswith(".pdf"):
        pdf = oa_url

    abstract = restore_abstract(work.get("abstract_inverted_index"))
    published = work.get("publication_date")
    if not published and type(work.get("publication_year")) is int:
        published = date(work["publication_year"], 1, 1)
    return Paper(
        title=work.get("title") or work.get("display_name"), abstract=abstract,
        authors=[name for authorship in (work.get("authorships") or [])
                 if (name := clean_text((authorship.get("author") or {}).get("display_name") or authorship.get("raw_author_name")))],
        published_date=published, venue=venue, doi=doi, arxiv_id=arxiv_id, openalex_id=work.get("id") or ids.get("openalex"),
        pdf_url=pdf, citation_count=count(work.get("cited_by_count")), code_url=code_url(abstract),
        source="openalex", source_url=work.get("id"),
    )


def _normalize_optional(normalize: Callable[[str], str | None], value: object) -> str | None:
    try:
        return normalize(value) if isinstance(value, str) else None
    except ValueError:
        return None
