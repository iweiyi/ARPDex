from datetime import date

import httpx
import pytest

from arpdex.fetchers import http
from arpdex.fetchers.arxiv_oai import ArxivOAIClient
from arpdex.fetchers.arxiv_rss import ArxivRSSClient

START = date(2026, 12, 4)
END = date(2026, 12, 7)


def test_rss_parses_aggregated_items_and_excludes_revisions(tmp_path):
    rss = """
    <rss version="2.0" xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:arxiv="http://arxiv.org/schemas/atom">
      <channel>
        <item>
          <title>Learning &amp; tools</title><link>https://arxiv.org/abs/2612.00001v2</link>
          <dc:creator>Ada Lovelace, 王小明</dc:creator>
          <pubDate>Fri, 04 Dec 2026 00:00:00 -0500</pubDate>
          <description>arXiv:2612.00001v2 Announce Type: new
          Abstract: Tools help plan. Code: https://github.com/team/agent.</description>
          <arxiv:announce_type>new</arxiv:announce_type>
        </item>
        <item><title>Duplicate</title><guid>oai:arXiv.org:2612.00001v3</guid><arxiv:announce_type>cross</arxiv:announce_type></item>
        <item><title>Cross listing</title><link>https://example.com/invalid</link><guid>oai:arXiv.org:2612.00002v1</guid>
          <description>arXiv:2612.00002v1 Announce Type: cross Abstract: Cross-listed work.</description>
          <arxiv:announce_type>cross</arxiv:announce_type>
        </item>
        <item><title>Archived revision</title><link>https://arxiv.org/abs/1512.00003</link><arxiv:announce_type>replace</arxiv:announce_type></item>
        <item><title>Archived cross revision</title><link>https://arxiv.org/abs/1412.00004</link><arxiv:announce_type>replace-cross</arxiv:announce_type></item>
        <item><title>No announcement field</title><link>https://arxiv.org/abs/2612.00005</link><description>No template here.</description></item>
      </channel>
    </rss>
    """

    def respond(req):
        assert req.method == "GET"
        assert req.url == httpx.URL("https://rss.arxiv.org/rss/cs.AI+cs.LG")
        assert req.headers["User-Agent"] == "ARPDex/0.1.1 (AI research paper digest and explorer)"
        return httpx.Response(200, text=rss)

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        papers = ArxivRSSClient(client).latest(["cs.AI", "cs.LG"])
    assert [paper.arxiv_id for paper in papers] == ["2612.00001", "2612.00002", "2612.00005"]
    paper, cross, no_type = papers
    assert (paper.title, paper.authors, paper.published_date) == ("Learning & tools", ["Ada Lovelace", "王小明"], START)
    assert paper.abstract == "Tools help plan. Code: https://github.com/team/agent."
    assert paper.code_url == "https://github.com/team/agent"
    assert paper.pdf_url == "https://arxiv.org/pdf/2612.00001.pdf" and paper.source == "arxiv"
    assert cross.abstract == "Cross-listed work." and no_type.abstract == "No template here."


def test_rss_empty_channel_is_a_success(tmp_path):
    with httpx.Client(transport=httpx.MockTransport(
        lambda _: httpx.Response(200, text="<rss><channel><title>Weekend</title></channel></rss>")
    )) as client:
        assert ArxivRSSClient(client).latest(["cs.AI"]) == []


def test_oai_paginates_by_top_level_set_and_filters_created_dates_and_categories(tmp_path, monkeypatch):
    clock = [0.0]
    delays = []
    requests = []
    monkeypatch.setattr(http.time, "monotonic", lambda: clock[0])

    def sleep(seconds):
        delays.append(seconds)
        clock[0] += seconds

    monkeypatch.setattr(http.time, "sleep", sleep)

    def respond(req):
        assert req.url.host == "oaipmh.arxiv.org" and req.url.path == "/oai"
        params = dict(req.url.params)
        requests.append((clock[0], params))
        if len(requests) == 1:
            return httpx.Response(503, headers={"Retry-After": "4"})
        if "resumptionToken" in params:
            assert params == {"verb": "ListRecords", "resumptionToken": "next + / page"}
            return _response(_record("2612.00002", "2026-12-01", "cs.CL cs.LG"))
        assert params == {"verb": "ListRecords", "metadataPrefix": "arXiv", "set": params["set"],
                          "from": START.isoformat(), "until": END.isoformat()}
        if params["set"] == "cs":
            return _response(
                _record("2612.00001v2", "2026-11-30", "cs.AI stat.ML")  # inclusive 4-day grace boundary
                + _record("1512.00003", "2015-12-04", "cs.AI")
                + _record("2612.00004", "2026-12-04", "cs.DC")
                + _record("2612.00005", "2026-12-08", "cs.AI")
                + _record("2612.00008", "2026-11-29", "cs.AI")
                + _record("2612.00010", "", "cs.AI"),
                token="next + / page",
            )
        assert params["set"] == "stat"
        return _response(_record("2612.00001v3", "2026-11-30", "cs.AI stat.ML")
                         + _record("2612.00007", "2026-12-07", "stat.ML"))

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        papers = ArxivOAIClient(client).list_records(
            ["cs.AI", "cs.CL", "cs.LG", "cs.CV", "stat.ML"], start=START, end=END,
        )
    assert [paper.arxiv_id for paper in papers] == ["2612.00001", "2612.00002", "2612.00007"]
    assert delays == [4, 3, 3]
    assert [timestamp for timestamp, _ in requests] == [0, 4, 7, 10]
    paper = papers[0]
    assert (paper.title, paper.abstract, paper.authors) == ("Testing agents", "Results for testing agents.", ["Ada Lovelace", "Turing"])
    assert paper.doi == "10.1234/example" and paper.published_date == date(2026, 11, 30)
    assert paper.code_url == "https://gitlab.com/group/project"
    assert paper.pdf_url == "https://arxiv.org/pdf/2612.00001.pdf" and paper.source == "arxiv"


def test_oai_filters_misdated_old_ids_and_keeps_prior_month_grace(tmp_path):
    payload = (
        _record("2603.19802", "2026-12-04", "cs.AI")
        + _record("cs/0612001", "2026-12-04", "cs.AI")
        + _record("2611.00001", "2026-11-30", "cs.AI")
        + _record("2612.00001", "2026-11-30", "cs.AI")
    )
    with httpx.Client(transport=httpx.MockTransport(lambda _: _response(payload))) as client:
        papers = ArxivOAIClient(client).list_records(["cs.AI"], start=START, end=END)
    assert [paper.arxiv_id for paper in papers] == ["2611.00001", "2612.00001"]


@pytest.mark.parametrize("categories, group", [(["cs.AI"], "cs"), (["astro-ph.CO", "hep-th"], "physics")])
def test_oai_no_records_is_a_success(tmp_path, categories, group):
    def respond(req):
        assert req.url.params["set"] == group
        return httpx.Response(200, text='<OAI-PMH xmlns="http://www.openarchives.org/OAI/2.0/">'
                                        '<error code="noRecordsMatch">No matching records</error></OAI-PMH>')

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        assert ArxivOAIClient(client).list_records(categories, start=START, end=END) == []


def _record(identifier: str, created: str, categories: str) -> str:
    return (
        "<record><header><datestamp>2026-12-06</datestamp></header><metadata>"
        '<arXiv xmlns="http://arxiv.org/OAI/arXiv/">'
        f"<id>{identifier}</id><created>{created}</created><categories>{categories}</categories>"
        "<title> Testing   agents </title><abstract>Results for testing agents.</abstract>"
        "<authors><author><forenames>Ada</forenames><keyname>Lovelace</keyname></author>"
        "<author><keyname>Turing</keyname></author></authors>"
        "<doi>https://doi.org/10.1234/Example</doi>"
        "<comments>Code at https://gitlab.com/group/project.</comments>"
        "</arXiv></metadata></record>"
    )


def _response(records: str, *, token: str = "") -> httpx.Response:
    return httpx.Response(200, text=(
        '<OAI-PMH xmlns="http://www.openarchives.org/OAI/2.0/"><ListRecords>'
        f"{records}<resumptionToken>{token}</resumptionToken></ListRecords></OAI-PMH>"
    ))
