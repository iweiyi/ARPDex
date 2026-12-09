from __future__ import annotations

import re
from collections.abc import Iterator
from itertools import islice
from urllib.parse import urlsplit

import httpx

from ..models import Paper
from .http import FetchError, RateLimit, code_url
from .venue_metadata import PaperHTML, interleave, paper_doi, public_link, publication_date, venue_page

SOURCE = "cvf"
SITE = "https://openaccess.thecvf.com/"
HOSTS = {"openaccess.thecvf.com", "www.openaccess.thecvf.com"}
VENUES = ("CVPR", "ICCV", "WACV")


class CVFOpenAccessClient:
    def __init__(self, client: httpx.Client) -> None:
        self.client = client
        self.limiter = RateLimit(0.5)

    def fetch(self, year: int, limit: int = 30) -> Iterator[Paper]:
        return interleave((self._conference(venue, year, limit) for venue in VENUES), limit)

    def _conference(self, venue: str, year: int, limit: int) -> Iterator[Paper]:
        response = venue_page(
            self.client, self.limiter, SOURCE, f"{SITE}{venue}{year}", params={"day": "all"},
            operation="conference_index", optional=True,
        )
        if response.status_code == 404:
            return
        listing = PaperHTML(response.text)
        path = rf"/(?:content/{venue}{year}|content_{venue}_{year})/html/[^/]+_paper\.html"
        candidates = {}
        for href, title in listing.links:
            url = public_link(SITE, href, HOSTS)
            if url and re.fullmatch(path, urlsplit(url).path, re.I):
                candidates.setdefault(url, title)
        failures = 0
        for url, index_title in islice(candidates.items(), limit + min(10, limit)):
            response = venue_page(
                self.client, self.limiter, SOURCE, url, operation="paper_metadata", max_bytes=1024 * 1024, optional=True,
            )
            if response.status_code == 404:
                failures += 1
                continue
            page = PaperHTML(response.text)
            title = page.first("citation_title") or page.blocks.get("papertitle") or index_title
            abstract = page.blocks.get("abstract", "") or page.first("citation_abstract")
            month = re.search(r"\bmonth\s*=\s*\{([a-z]+)\}", page.blocks.get("bibtex", ""), re.I)
            pdf = page.first("citation_pdf_url") or next((href for href, label in page.links if label.casefold() == "pdf"), "")
            if not pdf:
                pdf = urlsplit(url).path.replace("/html/", "/papers/").removesuffix(".html") + ".pdf"
            authors = page.meta.get("citation_author")
            if not authors:
                names = page.blocks.get("authors", "").partition(";")[0]
                authors = [name.strip() for name in names.split(",") if name.strip()]
            code = next((href for href, label in page.links if label.casefold() in {"software", "code"}), "")
            try:
                yield Paper(
                    title=title, abstract=abstract, authors=authors, venue=venue, source=SOURCE,
                    published_date=publication_date(
                        year, page.first("citation_publication_date"), month[1] if month else "",
                    ),
                    doi=paper_doi(page.first("citation_doi")), source_url=url,
                    pdf_url=public_link(url, pdf, HOSTS), code_url=public_link(url, code) or code_url(abstract) or next(
                        (code for href, _ in page.links if (code := code_url(href))), None,
                    ),
                )
            except ValueError:
                failures += 1
        if failures:
            raise FetchError(f"{SOURCE} {venue}: {failures} unavailable or invalid paper pages")
