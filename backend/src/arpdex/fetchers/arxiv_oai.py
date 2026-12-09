from __future__ import annotations

import xml.etree.ElementTree as ET
from datetime import date, timedelta

import httpx

from ..dedup import normalize_arxiv_id, normalize_doi
from ..models import Paper
from .arxiv import pdf_url
from .http import USER_AGENT, FetchError, RateLimit, clean_text, code_url, request

OAI_URL = "https://oaipmh.arxiv.org/oai"
NAMESPACES = {"oai": "http://www.openarchives.org/OAI/2.0/", "arxiv": "http://arxiv.org/OAI/arXiv/"}
PHYSICS_ARCHIVES = {
    "astro-ph", "cond-mat", "gr-qc", "hep-ex", "hep-lat", "hep-ph", "hep-th",
    "math-ph", "nlin", "nucl-ex", "nucl-th", "physics", "quant-ph",
}


class ArxivOAIClient:
    def __init__(self, client: httpx.Client) -> None:
        self.client = client
        self.limiter = RateLimit(3.0)

    def list_records(self, categories: list[str], *, start: date, end: date) -> list[Paper]:
        if start > end:
            raise ValueError("invalid arXiv OAI-PMH date range")
        target = set(categories)
        archives = {category.partition(".")[0] for category in target}
        groups = sorted({"physics" if archive in PHYSICS_ARCHIVES else archive for archive in archives})
        earliest = start - timedelta(days=4)
        papers: dict[str, Paper] = {}
        for group in groups:
            params = {"verb": "ListRecords", "metadataPrefix": "arXiv", "set": group,
                      "from": start.isoformat(), "until": end.isoformat()}
            tokens: set[str] = set()
            while True:
                page = self._list_page(params)
                if page is None:
                    break
                for record in page.findall("oai:record/oai:metadata/arxiv:arXiv", NAMESPACES):
                    try:
                        paper = _parse_record(record, target, earliest, end)
                    except ValueError:
                        continue
                    if paper is not None and paper.arxiv_id is not None:
                        papers.setdefault(paper.arxiv_id, paper)
                token = page.findtext("oai:resumptionToken", default="", namespaces=NAMESPACES).strip()
                if not token:
                    break
                if token in tokens:
                    raise FetchError("arXiv OAI-PMH: repeated resumptionToken")
                tokens.add(token)
                params = {"verb": "ListRecords", "resumptionToken": token}
        return list(papers.values())

    def _list_page(self, params: dict[str, str]) -> ET.Element | None:
        response = request(
            self.client, self.limiter, "arXiv OAI-PMH", "GET", OAI_URL, params=params,
            operation="ListRecords", headers={"User-Agent": USER_AGENT},
        )
        try:
            root = ET.fromstring(response.content)
        except ET.ParseError:
            raise FetchError("arXiv OAI-PMH: invalid XML response") from None
        if root.tag != f"{{{NAMESPACES['oai']}}}OAI-PMH":
            raise FetchError("arXiv OAI-PMH: invalid response root")
        errors = root.findall("oai:error", NAMESPACES)
        if errors:
            codes = {element.get("code", "unknown") for element in errors}
            if codes == {"noRecordsMatch"}:
                return None
            raise FetchError(f"arXiv OAI-PMH: {', '.join(sorted(codes))}")
        page = root.find("oai:ListRecords", NAMESPACES)
        if page is None:
            raise FetchError("arXiv OAI-PMH: missing ListRecords response")
        return page


def _parse_record(record: ET.Element, categories: set[str], earliest: date, end: date) -> Paper | None:
    def field(name: str, element: ET.Element = record) -> str:
        return clean_text(element.findtext(f"arxiv:{name}", namespaces=NAMESPACES))

    if categories.isdisjoint(field("categories").split()):
        return None
    created = date.fromisoformat(field("created"))
    if not earliest <= created <= end:
        return None
    identifier = normalize_arxiv_id(field("id"))
    if not identifier or _identifier_month(identifier) < earliest.replace(day=1):
        return None

    authors = []
    for author in record.findall("arxiv:authors/arxiv:author", NAMESPACES):
        if name := " ".join(filter(None, (field("forenames", author), field("keyname", author)))):
            authors.append(name)
    try:
        doi = normalize_doi(field("doi"))
    except ValueError:
        doi = None
    abstract = field("abstract")
    return Paper(
        title=field("title"), abstract=abstract, authors=authors, arxiv_id=identifier, doi=doi,
        published_date=created, source="arxiv", source_url=f"https://arxiv.org/abs/{identifier}",
        pdf_url=pdf_url(identifier), code_url=code_url(field("comments")) or code_url(abstract),
    )


def _identifier_month(identifier: str) -> date:
    # A recent <created> can reflect a revision of a paper with an older identifier.
    _, separator, number = identifier.rpartition("/")
    year, month = int(number[:2]), int(number[2:4])
    if separator:
        century = 1900 if year >= 91 else 2000
    else:
        century = 2000 if year >= 7 else 2100
    return date(century + year, month, 1)
