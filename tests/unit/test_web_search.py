from ai_ecosystem.tools.local.web_search import web_search_tools
from urllib.parse import parse_qs, urlsplit
import pytest


HTML = """
<a class="result__a" href="https://example.com/a">Raphael result</a>
<a class="result__snippet">A useful summary.</a>
<a class="result__a" href="https://example.com/b">Second result</a>
<a class="result__snippet">Another summary.</a>
"""


@pytest.mark.parametrize(
    "target",
    [
        "http://[broken",
        "https://user:password@publisher.test/report",
        "https://127.0.0.1/report",
        "javascript:alert(1)",
        "//duckduckgo.com/l/?q=not-an-article",
    ],
)
def test_untrusted_result_urls_are_skipped(target):
    from ai_ecosystem.tools.local.web_search import article_url

    assert article_url(target) is None


def test_web_search_returns_bounded_sources(monkeypatch):
    tool, handler = web_search_tools()[0]

    def fake_open(request, timeout):
        class Response:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self, *args):
                return HTML.encode()

        assert request.full_url.startswith("https://html.duckduckgo.com/html/")
        assert timeout == 15.0
        return Response()

    monkeypatch.setattr("ai_ecosystem.tools.local.web_search.urlrequest.urlopen", fake_open)
    result = handler({"query": "raphael", "max_results": 1})
    assert result.success is True
    assert result.output["sources"] == [
        {
            "title": "Raphael result",
            "origin": "example.com",
            "url": "https://example.com/a",
            "content": "A useful summary.",
            "claims": [],
            "evidence_type": "search_snippet",
            "fetchable": True,
        }
    ]


def test_web_search_rejects_invalid_query():
    _, handler = web_search_tools()[0]
    result = handler({"query": "", "max_results": 5})
    assert result.success is False
    assert "query" in (result.error or "")


def test_web_search_network_failure_is_safe(monkeypatch):
    _, handler = web_search_tools()[0]

    def fail(*args, **kwargs):
        raise OSError("private detail")

    monkeypatch.setattr("ai_ecosystem.tools.local.web_search.urlrequest.urlopen", fail)
    result = handler({"query": "test", "max_results": 5})
    assert result.success is False
    assert result.error == "web search providers are unavailable"
    assert "private detail" not in result.error


def test_search_preserves_subjects_and_decodes_article_links(monkeypatch):
    query = '"Claude" AI IPO valuation 2026'
    markup = """<a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fpublisher.test%2Fclaude-ipo">Claude IPO valuation</a>
<a class="result__snippet">A report on AI company financing.</a><div>Unrelated footer</div>"""

    class Response:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self, *args):
            return markup.encode()

    def open_result(request, timeout):
        assert parse_qs(urlsplit(request.full_url).query)["q"] == [query]
        return Response()

    monkeypatch.setattr("ai_ecosystem.tools.local.web_search.urlrequest.urlopen", open_result)
    result = web_search_tools()[0][1]({"query": query})
    assert result.success
    assert result.output["sources"][0]["url"] == "https://publisher.test/claude-ipo"
    assert "footer" not in result.output["sources"][0]["content"]
    assert result.output["sources"][0]["evidence_type"] == "search_snippet"


def test_news_results_label_headlines_and_opaque_links(monkeypatch):
    class Response:
        def __init__(self, payload, status):
            self.payload, self.status = payload, status

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self, *args):
            return self.payload

    def open_result(request, timeout):
        if "duckduckgo" in request.full_url:
            return Response(b"challenge", 202)
        return Response(
            b"""<rss><channel><item><title>Claude IPO valuation report</title><link>https://news.google.com/rss/articles/opaque</link><description>&lt;a href="https://news.google.com/rss/articles/opaque"&gt;Claude IPO valuation report&lt;/a&gt;</description><source url="https://publisher.test">Publisher</source></item></channel></rss>""",
            200,
        )

    monkeypatch.setattr("ai_ecosystem.tools.local.web_search.urlrequest.urlopen", open_result)
    result = web_search_tools()[0][1]({"query": "Claude IPO valuation"})
    source = result.output["sources"][0]
    assert source["evidence_type"] == "news_headline"
    assert source["fetchable"] is False
    assert "<a" not in source["content"]
    assert source["publisher_url"] == "https://publisher.test"
