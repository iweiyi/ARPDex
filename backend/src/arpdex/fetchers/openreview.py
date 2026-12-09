from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import UTC, date, datetime
from urllib.parse import urlencode

import httpx

from ..models import Paper
from .http import FetchError, RateLimit, clean_text, code_url
from .venue_metadata import interleave, paper_doi, public_link, venue_page

SOURCE = "openreview"
NOTES_URL = "https://api2.openreview.net/notes"
VENUES = {"ICLR": "ICLR.cc", "NeurIPS": "NeurIPS.cc", "ICML": "ICML.cc"}
PAGE_SIZE = 50


class OpenReviewClient:
    def __init__(self, client: httpx.Client) -> None:
        self.client = client
        self.limiter = RateLimit(1.0)

    def fetch(self, year: int, limit: int = 30) -> Iterator[Paper]:
        return interleave((self._accepted(venue, domain, year, limit) for venue, domain in VENUES.items()), limit)

    def _accepted(self, venue: str, domain: str, year: int, limit: int) -> Iterator[Paper]:
        venue_id = f"{domain}/{year}/Conference"
        page_size = min(PAGE_SIZE, max(10, limit // len(VENUES) + 1))
        seen = set()
        # Allow a small number of incomplete pages without making the scan unbounded.
        for offset in range(0, limit + 2 * page_size, page_size):
            response = venue_page(
                self.client, self.limiter, SOURCE, NOTES_URL, operation="accepted_notes", max_bytes=4 * 1024 * 1024,
                params={"content.venueid": venue_id, "limit": page_size, "offset": offset},
            )
            try:
                payload = response.json()
                notes = payload["notes"]
                if not isinstance(notes, list):
                    raise TypeError
            except (KeyError, TypeError, ValueError):
                raise FetchError(f"{SOURCE} {venue}: invalid notes response") from None
            for note in notes[:page_size]:
                try:
                    paper = _paper(note, venue, venue_id, year)
                except (AttributeError, TypeError, ValueError):
                    continue
                if paper is not None and paper.source_url not in seen:
                    seen.add(paper.source_url)
                    yield paper
            count = payload.get("count")
            if len(notes) < page_size or (type(count) is int and offset + page_size >= count):
                return


def _paper(note: dict, venue: str, venue_id: str, year: int) -> Paper | None:
    content = note.get("content")
    if not isinstance(content, dict):
        return None

    def value(field: str):
        wrapper = content.get(field)
        return wrapper.get("value") if isinstance(wrapper, dict) else None

    if value("venueid") != venue_id:
        return None
    identifier, forum = note.get("id"), note.get("forum") or note.get("id")
    if not all(isinstance(key, str) and re.fullmatch(r"[\w-]{1,64}", key, flags=re.ASCII) for key in (identifier, forum)):
        return None
    abstract = clean_text(value("abstract"))
    authors = value("authors")
    return Paper(
        title=clean_text(value("title")), abstract=abstract,
        authors=[name for author in authors if (name := clean_text(author))] if isinstance(authors, list) else [],
        doi=paper_doi(value("doi")), venue=venue, published_date=_published(note, year), source=SOURCE,
        source_url="https://openreview.net/forum?" + urlencode({"id": forum}),
        pdf_url="https://openreview.net/pdf?" + urlencode({"id": identifier}) if value("pdf") else None,
        code_url=public_link("", clean_text(value("code"))) or public_link("", clean_text(value("code_url"))) or code_url(abstract),
    )


def _published(note: dict, year: int) -> date:
    for key in ("pdate", "cdate", "tcdate"):
        value = note.get(key)
        if type(value) is not int or value <= 0:
            continue
        try:
            published = datetime.fromtimestamp(value / 1000, UTC).date()
        except (OSError, OverflowError, ValueError):
            continue
        if key == "pdate" or published.year == year:
            return published
    return date(year, 1, 1)
