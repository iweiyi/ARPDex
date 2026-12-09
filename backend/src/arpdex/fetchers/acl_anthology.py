from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections.abc import Iterator

import httpx

from ..models import Paper
from .http import FetchError, RateLimit, clean_text, code_url
from .venue_metadata import interleave, paper_doi, public_link, publication_date, venue_page

SOURCE = "acl_anthology"
SITE = "https://aclanthology.org/"
VOLUME_XML = "https://raw.githubusercontent.com/acl-org/acl-anthology/master/data/xml"
VENUES = ("ACL", "EMNLP", "NAACL", "EACL")
LEGACY_PREFIXES = {"ACL": "P", "EMNLP": "D", "NAACL": "N", "EACL": "E"}


class ACLAnthologyClient:
    def __init__(self, client: httpx.Client) -> None:
        self.client = client
        self.limiter = RateLimit(0.5)

    def fetch(self, year: int, limit: int = 30) -> Iterator[Paper]:
        return interleave((self._collection(year, venue) for venue in VENUES), limit)

    def _collection(self, year: int, venue: str) -> Iterator[Paper]:
        legacy = year < 2020
        collection = f"{LEGACY_PREFIXES[venue]}{year % 100:02}" if legacy else f"{year}.{venue.lower()}"
        response = venue_page(
            self.client, self.limiter, SOURCE, f"{VOLUME_XML}/{collection}.xml", operation="volume_xml", optional=True,
        )
        if response.status_code == 404:
            return
        try:
            if b"<!DOCTYPE" in response.content.upper():
                raise ValueError
            root = ET.fromstring(response.content)
            if root.tag != "collection" or root.get("id") != collection:
                raise ValueError
        except (ET.ParseError, ValueError):
            raise FetchError(f"{SOURCE} {venue}: invalid volume XML") from None
        for volume in root.iterfind("volume"):
            volume_id = volume.get("id", "")
            if not re.fullmatch(r"[a-z0-9-]+", volume_id):
                continue
            if legacy and not re.fullmatch(r"\d", volume_id):
                continue
            month = _field(volume, "meta/month")
            number_pattern = r"[1-9][0-9]{0,2}" if legacy else r"[1-9][0-9]*"
            for paper in volume.iterfind("paper"):
                number = paper.get("id", "")
                title = _field(paper, "title")
                if not title or not re.fullmatch(number_pattern, number):
                    continue
                identifier = f"{collection}-{volume_id}{int(number):03}" if legacy else f"{collection}-{volume_id}.{number}"
                abstract = _field(paper, "abstract")
                authors = [
                    name for author in paper.iterfind("author")
                    if (name := " ".join(filter(None, (_field(author, "first"), _field(author, "last")))))
                ]
                code = public_link("", _field(paper, "code")) or public_link("", _field(paper, "software"))
                try:
                    yield Paper(
                        title=title, abstract=abstract, authors=authors, venue=venue, source=SOURCE,
                        published_date=publication_date(year, _field(paper, "month"), month),
                        doi=paper_doi(_field(paper, "doi")), source_url=f"{SITE}{identifier}/",
                        pdf_url=f"{SITE}{identifier}.pdf",
                        code_url=code or code_url(abstract),
                    )
                except ValueError:
                    continue


def _field(node: ET.Element, path: str) -> str:
    child = node.find(path)
    return clean_text("".join(child.itertext())) if child is not None else ""
