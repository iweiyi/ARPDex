from contextlib import closing
from datetime import UTC, date, datetime

import httpx
import pytest

from arpdex.db import connect, initialize_database
from arpdex.fetchers import acl_anthology, cvf, openreview, pmlr
from arpdex.fetchers.http import FetchError, RateLimit, academic_logging
from arpdex.fetchers.venue_metadata import venue_page

YEAR = 2025
ACL_XML = """<?xml version="1.0" encoding="UTF-8"?>
<collection id="2025.acl"><volume id="long">
  <meta><month>July</month><year>2025</year></meta>
  <frontmatter><title>Proceedings</title></frontmatter>
  <paper id="1"><title>Agent <fixed-case>R</fixed-case>esearch</title>
    <author><first>Ada</first><last>Lovelace</last></author>
    <abstract>Agents use &amp; share tools. https://github.com/example/project</abstract>
    <doi>https://doi.org/10.1000/Shared</doi>
  </paper>
  <paper id="2"><title>Agent planning without a DOI</title></paper>
</volume></collection>"""
PMLR_INDEX = """<ul>
<li><a href="v292"><b>Volume 292</b></a> TerraBytes at ICML 2025</li>
<li><a href="v267"><b>Volume 267</b></a> Proceedings of ICML 2025</li>
<li><a href="v291"><b>Volume 291</b></a> Proceedings of COLT 2025</li>
<li><a href="v258"><b>Volume 258</b></a> Proceedings of AISTATS 2025</li>
</ul>"""
CVF_PATH = "/content/CVPR2025/html/Lovelace_Agent_Research_CVPR_2025_paper.html"
CVF_PDF = CVF_PATH.replace("/html/", "/papers/").replace(".html", ".pdf")


def openreview_note(identifier="paper123", venue="ICLR.cc/2025/Conference"):
    return {
        "id": identifier, "forum": identifier + "forum",
        "pdate": int(datetime(2025, 4, 24, tzinfo=UTC).timestamp() * 1000),
        "content": {key: {"value": value} for key, value in {
            "title": "Agent Research", "abstract": "Tools used by agents.", "authors": ["Ada Lovelace", None],
            "venueid": venue, "doi": "10.1000/shared", "pdf": f"/pdf/{identifier}.pdf",
            "code": "https://github.com/example/project",
        }.items()},
    }


def venue_fixture(request):
    host, path = request.url.host, request.url.path
    if host == "api2.openreview.net":
        assert path == "/notes"
        venue = request.url.params["content.venueid"]
        assert venue.endswith("/2025/Conference")
        if not venue.startswith("ICLR"):
            return httpx.Response(200, json={"notes": [], "count": 0})
        return httpx.Response(200, json={
            "notes": [openreview_note("rejected", venue + "/Rejected_Submission"), openreview_note()], "count": 2,
        })
    if host == "raw.githubusercontent.com":
        if path.endswith("/2025.acl.xml"):
            return httpx.Response(200, text=ACL_XML)
        assert path.endswith(("/2025.emnlp.xml", "/2025.naacl.xml", "/2025.eacl.xml"))
        return httpx.Response(404)
    if host == "proceedings.mlr.press":
        if path == "/":
            return httpx.Response(200, text=PMLR_INDEX)
        assert path != "/v292/"
        if path in {"/v291/", "/v258/"}:
            return httpx.Response(200, text="<html><body></body></html>")
        if path == "/v267/":
            return httpx.Response(200, text="""
                <a href="https://other.example/v267/untrusted.html">abs</a>
                <a href="./lovelace25.html">abs</a>
            """)
        assert path == "/v267/lovelace25.html"
        return httpx.Response(200, text="""
            <meta name="citation_title" content="Agent Research">
            <meta name="citation_author" content="Ada Lovelace">
            <meta name="citation_publication_date" content="2025/10/06">
            <meta name="citation_doi" content="10.1000/SHARED">
            <meta name="citation_pdf_url" content="https://raw.githubusercontent.com/mlresearch/v267/main/paper.pdf">
            <div id="abstract"><p>Tools used by agents.</p></div>
            <a href="https://research.example.org/software">Software</a>
        """)
    assert host == "openaccess.thecvf.com"
    if path in {"/WACV2025", "/ICCV2025"}:
        return httpx.Response(404)
    if path == "/CVPR2025":
        assert request.url.params["day"] == "all"
        return httpx.Response(200, text=f'<dt class="ptitle"><a href="{CVF_PATH}">Agent Research</a></dt>')
    assert path == CVF_PATH
    return httpx.Response(200, text=f"""
        <meta name="citation_title" content="Agent Research">
        <meta name="citation_author" content="Ada Lovelace">
        <meta name="citation_publication_date" content="2025">
        <meta name="citation_doi" content="10.1000/shared">
        <div id="abstract">Tools used by agents.</div>
        <div id="bibtex">month = {{June}}</div>
        <a href="{CVF_PDF}">pdf</a>
        <a href="https://github.com/example/project">Code</a>
    """)


CLIENTS = [
    (openreview.OpenReviewClient, "openreview", "ICLR", date(2025, 4, 24), "accepted_notes"),
    (acl_anthology.ACLAnthologyClient, "acl_anthology", "ACL", date(2025, 7, 1), "volume_xml"),
    (pmlr.PMLRClient, "pmlr", "ICML", date(2025, 10, 6), "volume_index"),
    (cvf.CVFOpenAccessClient, "cvf", "CVPR", date(2025, 6, 1), "conference_index"),
]


@pytest.mark.parametrize(("factory", "source", "venue", "published", "operation"), CLIENTS)
def test_venue_fetcher_parses_bounded_papers_and_writes_logs(settings, factory, source, venue, published, operation):
    initialize_database(settings.paths.sqlite_path)
    with (
        httpx.Client(transport=httpx.MockTransport(venue_fixture)) as client,
        academic_logging(settings.paths.sqlite_path),
    ):
        paper, = list(factory(client).fetch(YEAR, limit=1))
    assert (paper.source, paper.venue, paper.published_date) == (source, venue, published)
    assert paper.title == "Agent Research" and paper.authors == ["Ada Lovelace"] and paper.abstract
    expected_code = "https://research.example.org/software" if source == "pmlr" else "https://github.com/example/project"
    assert paper.doi == "10.1000/shared" and paper.code_url == expected_code
    assert paper.source_url.startswith("https://") and paper.pdf_url.startswith("https://")
    if source == "openreview":
        assert paper.source_url == "https://openreview.net/forum?id=paper123forum"
        assert paper.pdf_url == "https://openreview.net/pdf?id=paper123"
    elif source == "acl_anthology":
        assert paper.pdf_url == "https://aclanthology.org/2025.acl-long.1.pdf"
    with closing(connect(settings.paths.sqlite_path)) as connection:
        logs = connection.execute("SELECT source, operation, method, status_code, status FROM external_api_logs ORDER BY id")
        assert tuple(logs.fetchone()) == (source, operation, "GET", 200, "ok")
        followups = {"pmlr": ["volume_papers", "paper_metadata"], "cvf": ["paper_metadata"]}
        assert [row["operation"] for row in logs] == followups.get(source, [])


@pytest.mark.parametrize(("factory", "source", "_venue", "_published", "_operation"), CLIENTS)
def test_venue_fetcher_empty_and_http_failure(settings, monkeypatch, factory, source, _venue, _published, _operation):
    monkeypatch.setattr(RateLimit, "wait", lambda self: None)
    initialize_database(settings.paths.sqlite_path)

    def empty(_):
        if source == "openreview":
            return httpx.Response(200, json={"count": 0, "notes": []})
        if source == "acl_anthology":
            return httpx.Response(404)
        return httpx.Response(200, text="<html><body><dl></dl></body></html>")

    with httpx.Client(transport=httpx.MockTransport(empty)) as client:
        assert list(factory(client).fetch(YEAR, limit=2)) == []

    with (
        httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(403))) as client,
        academic_logging(settings.paths.sqlite_path),
    ):
        with pytest.raises(FetchError, match="HTTP 403"):
            list(factory(client).fetch(YEAR, limit=2))
    with closing(connect(settings.paths.sqlite_path)) as connection:
        rows = connection.execute("SELECT DISTINCT source, status_code, status, error_type FROM external_api_logs")
        assert [tuple(row) for row in rows] == [(source, 403, "error", "HTTPStatusError")]


def test_acl_missing_optional_fields_and_bounded_response(monkeypatch):
    monkeypatch.setattr(RateLimit, "wait", lambda self: None)
    with httpx.Client(transport=httpx.MockTransport(venue_fixture)) as client:
        papers = list(acl_anthology.ACLAnthologyClient(client).fetch(YEAR, limit=2))
        assert papers[1].doi is None and not papers[1].abstract
        with pytest.raises(FetchError, match="size limit"):
            venue_page(
                client, RateLimit(0), "acl_anthology", f"{acl_anthology.VOLUME_XML}/2025.acl.xml",
                operation="volume_xml", max_bytes=64,
            )


def test_acl_legacy_proceedings_use_canonical_paper_id():
    def respond(request):
        assert request.url.path.endswith("/P19.xml")
        return httpx.Response(200, text="""
            <collection id="P19"><volume id="1">
              <paper id="21"><title>Historic paper</title></paper>
            </volume></collection>
        """)

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        paper, = list(acl_anthology.ACLAnthologyClient(client).fetch(2019, limit=1))
    assert paper.pdf_url == "https://aclanthology.org/P19-1021.pdf"


def test_openreview_uses_offsets_and_filters_malformed_notes(monkeypatch):
    monkeypatch.setattr(RateLimit, "wait", lambda self: None)
    offsets = []

    def respond(request):
        if not request.url.params["content.venueid"].startswith("ICLR"):
            return httpx.Response(200, json={"notes": []})
        offset = int(request.url.params["offset"])
        offsets.append(offset)
        if offset == 0:
            return httpx.Response(200, json={
                "count": 12, "notes": [None, *[openreview_note(str(n)) for n in range(9)]],
            })
        return httpx.Response(200, json={"count": 12, "notes": [openreview_note("10"), openreview_note("11")]})

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        papers = list(openreview.OpenReviewClient(client).fetch(YEAR, limit=11))
    assert offsets == [0, 10] and len(papers) == 11
    assert papers[-1].source_url.endswith("id=11forum")
