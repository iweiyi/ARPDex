from datetime import date

import httpx

from arpdex.fetchers import http
from arpdex.fetchers.arxiv import ArxivClient
from arpdex.fetchers.openalex import OpenAlexClient, restore_abstract
from arpdex.fetchers.semantic_scholar import SemanticScholarClient


def test_restore_inverted_abstract_uses_numeric_positions():
    assert restore_abstract({"agent": [2, 4], "The": [0], "LLM": [1], "helps": [3]}) == "The LLM agent helps agent"
    assert restore_abstract(None) == ""
    assert restore_abstract({"b": [90001], "a": [0], "ignored": [-1]}) == "a b"


def test_openalex_search_paginates_and_maps_oa_metadata():
    pages = []
    work = {
        "id": "https://openalex.org/W123", "title": "LLM agents",
        "abstract_inverted_index": {"control": [2], "Agents": [0], "use": [1]},
        "authorships": [{"author": {"display_name": "Ada Lovelace"}}], "publication_date": "2025-04-01",
        "primary_location": {"source": {"display_name": "ICML"}},
        "locations": [{"landing_page_url": "https://arxiv.org/abs/2504.00001v3"}],
        "best_oa_location": {"pdf_url": "https://example.org/sample.pdf"},
        "doi": "https://doi.org/10.1234/SAMPLE", "cited_by_count": 78,
    }

    def handler(req):
        assert req.url.host == "api.openalex.org"
        assert req.headers["User-Agent"] == "ARPDex/0.1.1 (AI research paper digest and explorer)"
        assert req.url.params["sort"] == "cited_by_count:desc"
        assert req.url.params["mailto"] == "test@example.org"
        assert req.url.params["search"] == '"LLM agents" OR "tool calling"'
        assert "from_publication_date:2024-01-01,to_publication_date:2026-12-31" in req.url.params["filter"]
        page = int(req.url.params["page"])
        pages.append(page)
        return httpx.Response(200, json={"results": [work] * (100 if page == 1 else 1)})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        papers = list(OpenAlexClient(client, email="test@example.org").search(
            ["LLM agents", "tool calling"], start_year=2024, end_year=2026, limit=101,
        ))
    assert pages == [1, 2]
    assert len(papers) == 101
    paper = papers[0]
    assert (paper.abstract, paper.authors, paper.published_date, paper.venue) == (
        "Agents use control", ["Ada Lovelace"], date(2025, 4, 1), "ICML",
    )
    assert (paper.doi, paper.arxiv_id, paper.pdf_url, paper.citation_count) == (
        "10.1234/sample", "2504.00001", "https://example.org/sample.pdf", 78,
    )


def test_semantic_scholar_429_backoff_then_failure_degrades(monkeypatch):
    moments = []
    clock = [0.0]
    monkeypatch.setattr(http.time, "monotonic", lambda: clock[0])

    def sleep(seconds):
        clock[0] += seconds

    monkeypatch.setattr(http.time, "sleep", sleep)

    def handler(req):
        assert req.method == "POST" and "x-api-key" not in req.headers
        moments.append(clock[0])
        return httpx.Response(429, headers={"Retry-After": "1"})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        metadata, errors = SemanticScholarClient(client).lookup(["DOI:10.1234/missing"])
    assert metadata == {}
    assert errors == ["Semantic Scholar: HTTP 429"]
    assert moments == [0.0, 1.1, 3.1]


def test_semantic_scholar_maps_present_and_missing_batch_entries():
    def handler(req):
        assert req.headers["x-api-key"] == "test-key"
        assert "influentialCitationCount" in req.url.params["fields"]
        return httpx.Response(200, json=[{
            "paperId": "xyz", "externalIds": {"ArXiv": "2601.00001"}, "venue": "ACL",
            "publicationVenue": {"name": "Annual Meeting of the Association for Computational Linguistics"},
            "openAccessPdf": {"url": "https://example.org/oa.pdf"}, "citationCount": 14, "influentialCitationCount": 3,
        }, None])

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        metadata, errors = SemanticScholarClient(client, api_key="test-key").lookup(["DOI:10.1234/a", "ARXIV:2601.00002"])
    assert errors == []
    assert list(metadata) == ["DOI:10.1234/a"]
    data = metadata["DOI:10.1234/a"]
    assert (data.arxiv_id, data.venues[0], data.pdf_url, data.influential_citation_count) == (
        "2601.00001", "ACL", "https://example.org/oa.pdf", 3,
    )


def test_arxiv_uses_atom_ids_and_category_queries_at_three_second_intervals(monkeypatch):
    clock = [0.0]
    calls = []
    monkeypatch.setattr(http.time, "monotonic", lambda: clock[0])

    def sleep(seconds):
        clock[0] += seconds

    monkeypatch.setattr(http.time, "sleep", sleep)
    atom = """<feed xmlns="http://www.w3.org/2005/Atom">
        <entry><id>http://arxiv.org/abs/hep-th/9901001v3</id><published>1999-01-02T12:34:00Z</published>
        <title> One  Paper </title><summary>A detailed abstract.</summary><author><name>Author</name></author></entry>
        </feed>"""

    def handler(req):
        calls.append((clock[0], req.url.params))
        return httpx.Response(200, text=atom)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        arxiv = ArxivClient(client)
        paper = arxiv.by_ids(["hep-th/9901001v2"])["hep-th/9901001"]
        arxiv.by_categories(["cs.AI", "cs.CL"], start=date(2026, 1, 1), end=date(2026, 3, 1))
    assert (paper.title, paper.abstract, paper.published_date, paper.pdf_url) == (
        "One Paper", "A detailed abstract.", date(1999, 1, 2), "https://arxiv.org/pdf/hep-th/9901001.pdf",
    )
    assert calls[0][1]["id_list"] == "hep-th/9901001"
    assert "cat:cs.AI OR cat:cs.CL" in calls[1][1]["search_query"]
    assert calls[1][0] - calls[0][0] >= 3.0
