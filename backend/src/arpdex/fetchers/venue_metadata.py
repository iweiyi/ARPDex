from __future__ import annotations

import re
from collections import defaultdict, deque
from collections.abc import Iterable, Iterator
from datetime import date
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

import httpx

from ..dedup import normalize_doi
from ..models import Paper
from .http import USER_AGENT, FetchError, RateLimit, clean_text, request

MAX_VENUE_LIMIT = 200
MAX_INDEX_BYTES = 32 * 1024 * 1024
MONTHS = {month: index for index, month in enumerate(
    ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"), 1
)}


def venue_page(
    client: httpx.Client, limiter: RateLimit, source: str, url: str, *,
    operation: str, optional: bool = False, max_bytes: int = MAX_INDEX_BYTES, params: dict | None = None,
) -> httpx.Response:
    return request(
        client, limiter, source, "GET", url, operation=operation, params=params,
        headers={"User-Agent": USER_AGENT}, allowed_statuses={404} if optional else None,
        follow_redirects=False, max_response_bytes=max_bytes,
    )


def interleave(series: Iterable[Iterator[Paper]], limit: int) -> Iterator[Paper]:
    if not 1 <= limit <= MAX_VENUE_LIMIT:
        raise ValueError(f"limit must be between 1 and {MAX_VENUE_LIMIT}")
    pending = deque(series)
    errors: list[str] = []
    remaining = limit
    while pending and remaining:
        papers = pending.popleft()
        try:
            paper = next(papers)
        except StopIteration:
            continue
        except FetchError as error:
            errors.append(str(error))
            continue
        yield paper
        remaining -= 1
        pending.append(papers)
    if errors:
        raise FetchError(" | ".join(dict.fromkeys(errors)))


def paper_doi(value: object) -> str | None:
    try:
        return normalize_doi(clean_text(value))
    except ValueError:
        return None


def publication_date(year: int, *values: str) -> date:
    for value in values:
        normalized = value.strip().replace("/", "-")
        try:
            result = date.fromisoformat(normalized[:10])
        except ValueError:
            month = MONTHS.get(normalized.casefold())
            if month:
                return date(year, month, 1)
            if re.fullmatch(r"\d{4}-\d{1,2}", normalized):
                try:
                    return date(*map(int, normalized.split("-")), 1)
                except ValueError:
                    continue
        else:
            return result
    return date(year, 1, 1)


def public_link(base: str, href: str, hosts: set[str] | None = None) -> str | None:
    if not href:
        return None
    try:
        url = urljoin(base, href)
        parts = urlsplit(url)
        if (
            parts.scheme == "https" and parts.hostname and (hosts is None or parts.hostname in hosts)
            and parts.port in {None, 443} and parts.username is None
        ):
            return parts._replace(fragment="").geturl()
    except ValueError:
        pass
    return None


class PaperHTML(HTMLParser):
    """Read citation metadata and the link/text fragments used by PMLR and CVF."""

    def __init__(self, html: str, *, list_entries: bool = False) -> None:
        super().__init__()
        self.links: list[tuple[str, str]] = []
        self.meta: dict[str, list[str]] = defaultdict(list)
        self.blocks: dict[str, str] = {}
        self.entries: list[tuple[str, list[tuple[str, str]]]] = []
        self._anchor: str | None = None
        self._label: list[str] = []
        self._list_entries = list_entries
        self._entry: tuple[int, list[str]] | None = None
        self._block: str | None = None
        self._text: list[str] = []
        self._depth = 0
        self.feed(html)
        self.close()

    def first(self, name: str) -> str:
        values = self.meta.get(name, [])
        return values[0] if values else ""

    def handle_starttag(self, tag, attributes):
        attrs = dict(attributes)
        if tag == "meta" and (name := attrs.get("name")) and (content := clean_text(attrs.get("content"))):
            self.meta[name.casefold()].append(content)
        elif tag == "a":
            self._anchor, self._label = attrs.get("href"), []
        elif tag == "li" and self._list_entries:
            self._entry = (len(self.links), [])
        elif tag == "div":
            if self._block is not None:
                self._depth += 1
            elif attrs.get("id") in {"abstract", "authors", "bibtex", "papertitle"}:
                self._block, self._text, self._depth = attrs["id"], [], 1

    def handle_data(self, data):
        if self._anchor is not None:
            self._label.append(data)
        if self._entry is not None:
            self._entry[1].append(data)
        if self._block is not None:
            self._text.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self._anchor is not None:
            self.links.append((self._anchor, clean_text("".join(self._label))))
            self._anchor = None
        elif tag == "li" and self._entry is not None:
            start, parts = self._entry
            self.entries.append((clean_text("".join(parts)), self.links[start:]))
            self._entry = None
        elif tag == "div" and self._block is not None:
            self._depth -= 1
            if not self._depth:
                self.blocks[self._block] = clean_text("".join(self._text))
                self._block = None
