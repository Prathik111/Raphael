import json

from ai_ecosystem.agent.orchestrator.evidence import (
    compact_observation,
    source_id,
    expand_citations,
    resolve_source,
    cited_urls,
)


def test_projection_keeps_complete_json_without_opaque_url_entropy():
    sources = [
        {
            "url": "https://news.google.com/rss/articles/" + "a" * 800 + str(i),
            "title": "Relevant headline",
            "content": "summary " * 200,
            "fetchable": False,
            "evidence_type": "news_headline",
        }
        for i in range(10)
    ]
    raw = json.dumps({"status": "success", "data": {"sources": sources}})
    projected = compact_observation(raw, 42)
    data = json.loads(projected)["data"]
    assert len(projected) < 6000
    assert data["sources_returned"] == 10
    assert data["full_record"] == 42
    assert len(data["sources"]) == 5
    assert data["sources"][0]["fetchable"] is False
    assert sources[0]["url"] not in projected
    assert sources[0]["url"] in raw
    assert data["sources"][0]["url"] == "source:" + source_id(sources[0]["url"])


def test_references_expand_only_observed_urls_and_respect_readability():
    url = "https://publisher.test/report_(company)"
    known = {url: {"fetchable": True}}
    reference = source_id(url)
    answer, unknown = expand_citations("Report [source:" + reference + "]", known)
    assert answer == "Report " + url
    assert not unknown
    assert cited_urls("Report (" + url + ").", known) == {url}
    assert resolve_source("source:" + reference, known) == url
    assert resolve_source("source:" + reference, {url: {"fetchable": False}}) is None
    assert resolve_source("source:unobserved", known) is None
    assert expand_citations("[source:unobserved]", known)[1] is True
    assert cited_urls("https://publisher.test/invented", known) == {
        "https://publisher.test/invented"
    }
