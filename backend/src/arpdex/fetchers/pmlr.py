from __future__ import annotations

import re
from collections.abc import Iterator
from itertools import islice
from urllib.parse import urlsplit

import httpx

from ..models import Paper
from .http import FetchError, RateLimit, code_url
from .venue_metadata import PaperHTML, interleave, paper_doi, public_link, publication_date, venue_page

SOURCE = "pmlr"
SITE = "https://proceedings.mlr.press/"
HOSTS = {"proceedings.mlr.press"}
PDF_HOSTS = HOSTS | {"raw.githubusercontent.com"}
VENUES = {
    "ICML": "International Conference on Machine Learning",
    "AISTATS": "International Conference on Artificial Intelligence and Statistics",
    "COLT": "Conference on Learning Theory",
}


class PMLRClient:
    def __init__(self, client: httpx.Client) -> None:
        self.client = client
        self.limiter = RateLimit(0.5)

    def fetch(self, year: int, limit: int = 30) -> Iterator[Paper]:
        return interleave(self._discover(year, limit), limit)

    def _discover(self, year: int, limit: int) -> Iterator[Iterator[Paper]]:
        response = venue_page(self.client, self.limiter, SOURCE, SITE, operation="volume_index")
        index = PaperHTML(response.text, list_entries=True)
        volumes: dict[str, str] = {}
        for label, links in index.entries:
            if not links or not re.search(rf"\b{year}\b", label):
                continue
            href, name = links[0]
            match = re.fullmatch(r"/?(v\d+)/?", href)
            if match is None:
                continue
            title = label.removeprefix(name).strip()
            title = re.sub(r"^(?:Proceedings of\s+)?(?:the\s+)?(?:\d+(?:st|nd|rd|th)\s+)?", "", title, flags=re.I)
            for venue, full in VENUES.items():
                if re.match(rf"(?:{venue}|{full})\b", title, re.I) and not re.search(r"\bworkshops?\b", title, re.I):
                    volumes.setdefault(venue, match[1])
        for venue, volume in volumes.items():
            yield self._volume(venue, volume, year, limit)

    def _volume(self, venue: str, volume: str, year: int, limit: int) -> Iterator[Paper]:
        base = f"{SITE}{volume}/"
        response = venue_page(self.client, self.limiter, SOURCE, base, operation="volume_papers")
        listing = PaperHTML(response.text)
        candidates = dict.fromkeys(
            url for href, _ in listing.links if (url := public_link(base, href, HOSTS))
            and re.fullmatch(rf"/{volume}/[\w.-]+\.html", urlsplit(url).path)
            and urlsplit(url).path.rsplit("/", 1)[-1] not in {"index.html", "preface.html"}
        )
        failures = 0
        for url in islice(candidates, limit + min(10, limit)):
            response = venue_page(
                self.client, self.limiter, SOURCE, url, operation="paper_metadata", max_bytes=1024 * 1024, optional=True,
            )
            if response.status_code == 404:
                failures += 1
                continue
            page = PaperHTML(response.text)
            title = page.first("citation_title")
            if not title:
                failures += 1
                continue
            pdf = page.first("citation_pdf_url") or next((href for href, label in page.links if "pdf" in label.lower()), "")
            pdf_url = public_link(url, pdf, PDF_HOSTS) if pdf else None
            if pdf_url and urlsplit(pdf_url).hostname == "raw.githubusercontent.com":
                if not urlsplit(pdf_url).path.startswith(f"/mlresearch/{volume}/"):
                    pdf_url = None
            abstract = page.blocks.get("abstract", "") or page.first("citation_abstract")
            code = next((href for href, label in page.links if label.casefold() in {"software", "code"}), "")
            try:
                yield Paper(
                    title=title, abstract=abstract, authors=page.meta.get("citation_author", []), venue=venue,
                    published_date=publication_date(year, page.first("citation_publication_date"), page.first("citation_date")),
                    doi=paper_doi(page.first("citation_doi")), source=SOURCE, source_url=url, pdf_url=pdf_url,
                    code_url=public_link(url, code) or code_url(abstract),
                )
            except ValueError:
                failures += 1
        if failures:
            raise FetchError(f"{SOURCE} {venue}: {failures} unavailable or invalid paper pages")
