from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from datetime import date
from itertools import batched

import httpx

from ..dedup import normalize_arxiv_id, normalize_doi
from ..models import Paper
from .http import USER_AGENT, FetchError, RateLimit, clean_text, code_url, request

QUERY_URL = "https://export.arxiv.org/api/query"
NAMESPACES = {
    "atom": "http://www.w3.org/2005/Atom",
    "arxiv": "http://arxiv.org/schemas/atom",
    "opensearch": "http://a9.com/-/spec/opensearch/1.1/",
}


def pdf_url(arxiv_id: str) -> str:
    return f"https://arxiv.org/pdf/{arxiv_id}.pdf"


class ArxivClient:
    def __init__(self, client: httpx.Client) -> None:
        self.client = client
        self.limiter = RateLimit(3.0)

    def by_ids(self, ids: list[str]) -> dict[str, Paper]:
        canonical = dict.fromkeys(identifier for value in ids if (identifier := normalize_arxiv_id(value)))
        papers = {}
        for batch in batched(canonical, 45):
            for paper in self._query({"id_list": ",".join(batch), "max_results": len(batch)}):
                papers[paper.arxiv_id] = paper
        return papers

    def by_categories(self, categories: list[str], *, start: date, end: date, limit: int = 50) -> list[Paper]:
        params = self._category_params(categories, start=start, end=end, limit=limit)
        return self._query(params)

    def iter_categories(self, categories: list[str], *, start: date, end: date, page_size: int = 100) -> Iterator[Paper]:
        params = self._category_params(categories, start=start, end=end, limit=page_size)
        offset = 0
        while True:
            papers, entries, total = self._page(params | {"start": offset})
            yield from papers
            offset += entries
            if not entries or (offset >= total if total is not None else entries < page_size):
                break

    @staticmethod
    def _category_params(categories: list[str], *, start: date, end: date, limit: int) -> dict:
        if not categories or not all(re.fullmatch(r"[a-zA-Z][a-zA-Z0-9.-]*", category) for category in categories):
            raise ValueError("invalid arXiv categories")
        if not 1 <= limit <= 200 or start > end:
            raise ValueError("arXiv category search needs a valid date range and at most 200 results")
        terms = " OR ".join(f"cat:{category}" for category in categories)
        return {
            "search_query": f"({terms}) AND submittedDate:[{start:%Y%m%d}0000 TO {end:%Y%m%d}2359]",
            "sortBy": "submittedDate", "sortOrder": "descending", "max_results": limit,
        }

    def _query(self, params: dict) -> list[Paper]:
        return self._page(params)[0]

    def _page(self, params: dict) -> tuple[list[Paper], int, int | None]:
        response = request(
            self.client, self.limiter, "arXiv", "GET", QUERY_URL, params=params, headers={"User-Agent": USER_AGENT},
            operation="query",
        )
        try:
            feed = ET.fromstring(response.content)
        except ET.ParseError:
            raise FetchError("arXiv: invalid Atom feed") from None
        if feed.tag != f"{{{NAMESPACES['atom']}}}feed":
            raise FetchError("arXiv: invalid Atom feed")
        total_raw = feed.findtext("opensearch:totalResults", default="", namespaces=NAMESPACES).strip()
        total = int(total_raw) if total_raw.isdecimal() and len(total_raw) <= 10 else None
        entries = feed.findall("atom:entry", NAMESPACES)
        papers = []
        for entry in entries:
            url = entry.findtext("atom:id", default="", namespaces=NAMESPACES)
            if "/api/errors" in url:
                raise FetchError("arXiv: API returned an error entry")
            try:
                paper = _parse_entry(entry, url)
            except ValueError:
                continue
            if paper is not None:
                papers.append(paper)
        return papers, len(entries), total


def _parse_entry(entry: ET.Element, url: str) -> Paper | None:
    def field(key: str) -> str:
        return clean_text(entry.findtext(key, default="", namespaces=NAMESPACES))

    identifier = normalize_arxiv_id(url)
    if identifier is None:
        return None
    abstract = field("atom:summary")
    published = field("atom:published")
    try:
        doi = normalize_doi(field("arxiv:doi"))
    except ValueError:
        doi = None
    return Paper(
        arxiv_id=identifier, title=field("atom:title"), abstract=abstract,
        published_date=date.fromisoformat(published[:10]) if published else None,
        authors=[name for element in entry.findall("atom:author/atom:name", NAMESPACES) if (name := clean_text(element.text))],
        doi=doi, source="arxiv", source_url=url, pdf_url=pdf_url(identifier),
        code_url=code_url(field("arxiv:comment")) or code_url(abstract),
    )
