from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from datetime import date
from email.utils import parsedate_to_datetime

import httpx

from ..dedup import normalize_arxiv_id
from ..models import Paper
from .arxiv import pdf_url
from .http import USER_AGENT, FetchError, RateLimit, clean_text, code_url, request

RSS_URL = "https://rss.arxiv.org/rss"
DC_CREATOR = "{http://purl.org/dc/elements/1.1/}creator"
ABSTRACT_PREFIX = re.compile(r"^arXiv:\s*\S+\s+Announce Type:\s*\S+\s+Abstract:\s*", re.IGNORECASE)


class ArxivRSSClient:
    def __init__(self, client: httpx.Client) -> None:
        self.client = client
        self.limiter = RateLimit(1.0)

    def latest(self, categories: list[str]) -> list[Paper]:
        if not categories:
            return []
        if not all(re.fullmatch(r"[a-zA-Z][a-zA-Z0-9.-]*", category) for category in categories):
            raise ValueError("invalid arXiv categories")
        response = request(
            self.client, self.limiter, "arXiv RSS", "GET", f"{RSS_URL}/{'+'.join(dict.fromkeys(categories))}",
            operation="latest", headers={"User-Agent": USER_AGENT},
        )
        try:
            root = ET.fromstring(response.content)
        except ET.ParseError:
            raise FetchError("arXiv RSS: invalid XML feed") from None
        channel = root.find("channel")
        if root.tag != "rss" or channel is None:
            raise FetchError("arXiv RSS: missing RSS channel")

        papers: dict[str, Paper] = {}
        channel_date = _published_date(channel.findtext("pubDate"))
        for item in channel.findall("item"):
            announcement = item.find("{*}announce_type")
            if announcement is not None and clean_text(announcement.text).casefold() not in {"new", "cross"}:
                continue
            identifier = _item_id(item)
            title = clean_text(item.findtext("title"))
            if not identifier or not title or identifier in papers:
                continue
            abstract = ABSTRACT_PREFIX.sub("", clean_text(item.findtext("description")), count=1)
            authors = [name for creator in item.findall(DC_CREATOR)
                       for part in (creator.text or "").split(",") if (name := clean_text(part))]
            papers[identifier] = Paper(
                title=title, abstract=abstract, authors=authors, arxiv_id=identifier,
                published_date=_published_date(item.findtext("pubDate")) or channel_date, source="arxiv",
                source_url=f"https://arxiv.org/abs/{identifier}", pdf_url=pdf_url(identifier), code_url=code_url(abstract),
            )
        return list(papers.values())


def _item_id(item: ET.Element) -> str | None:
    for key in ("link", "guid"):
        value = item.findtext(key, default="").strip()
        if value.casefold().startswith("oai:arxiv.org:"):
            value = value.split(":", 2)[2]
        try:
            if identifier := normalize_arxiv_id(value):
                return identifier
        except ValueError:
            continue
    return None


def _published_date(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return parsedate_to_datetime(value).date()
    except (OverflowError, ValueError):
        return None
