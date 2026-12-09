from datetime import date

import httpx

from ..dedup import normalize_arxiv_id
from ..models import Paper
from .arxiv import pdf_url
from .http import USER_AGENT, FetchError, RateLimit, clean_text, code_url, count, request

URL = "https://huggingface.co/api/daily_papers"


class HuggingFaceClient:
    def __init__(self, client: httpx.Client) -> None:
        self.client = client
        self.limiter = RateLimit(0.5)

    def daily(self, day: date) -> list[Paper]:
        response = request(
            self.client, self.limiter, "Hugging Face", "GET", URL,
            operation="daily", allowed_statuses={400}, params={"date": day.isoformat()}, headers={"User-Agent": USER_AGENT},
        )
        if response.status_code == 400:
            if _is_unpublished_date_error(response):
                return []
            raise FetchError("Hugging Face: HTTP 400")
        try:
            records = response.json()
        except ValueError:
            raise FetchError("Hugging Face: invalid Daily Papers JSON") from None
        if not isinstance(records, list):
            raise FetchError("Hugging Face: invalid Daily Papers response")
        papers = []
        for record in records:
            try:
                papers.append(_parse_paper(record))
            except (AttributeError, KeyError, TypeError, ValueError):
                continue
        return papers


def _is_unpublished_date_error(response: httpx.Response) -> bool:
    try:
        payload = response.json()
    except ValueError:
        return False
    if not isinstance(payload, dict):
        return False
    error = payload.get("error")
    if not isinstance(error, str):
        return False
    lowered = error.casefold()
    return "date" in lowered and "must be less than or equal to" in lowered


def _parse_paper(record: dict) -> Paper:
    paper = record["paper"]
    identifier = normalize_arxiv_id(paper["id"])
    if identifier is None:
        raise ValueError("missing arXiv ID")
    abstract = clean_text(paper.get("summary") or record.get("summary"))
    published = clean_text(paper.get("publishedAt"))
    github = record.get("githubRepo") or paper.get("githubRepo")
    if isinstance(github, dict):
        github = github.get("url")
    return Paper(
        title=clean_text(paper.get("title") or record.get("title")), abstract=abstract, arxiv_id=identifier,
        authors=[name for author in (paper.get("authors") or []) if (name := clean_text(author.get("name")))],
        published_date=date.fromisoformat(published[:10]) if published else None,
        hf_upvotes=count(paper.get("upvotes", record.get("upvotes"))), code_url=code_url(clean_text(github)) or code_url(abstract),
        pdf_url=pdf_url(identifier), source="huggingface", source_url=f"https://huggingface.co/papers/{identifier}",
    )
