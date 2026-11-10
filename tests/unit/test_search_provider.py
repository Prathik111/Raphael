from ai_ecosystem.tools.local.web_search import _search


def test_configured_json_search_provider_preserves_query_and_observed_urls(monkeypatch):
    from ai_ecosystem.intelligence.models import compatible
    seen = []
    def request(url, payload, headers, timeout):
        seen.append(url)
        return {"results": [{"title": "Anthropic financing", "url": "https://example.test/article", "content": "An observed funding report."}]}
    monkeypatch.setenv("AI_ECO_SEARCH_ENDPOINT", "http://127.0.0.1:8080")
    monkeypatch.setattr(compatible, "request_json", request)
    result = _search({"query": 'Anthropic "IPO" valuation'})
    assert result.success
    assert result.output["sources"][0]["url"] == "https://example.test/article"
    assert result.output["provider"] == "searxng"
    assert "q=Anthropic+%22IPO%22+valuation" in seen[0] and "format=json" in seen[0]


def test_configured_search_failure_does_not_silently_change_provider(monkeypatch):
    from ai_ecosystem.intelligence.models import compatible
    monkeypatch.setenv("AI_ECO_SEARCH_ENDPOINT", "http://127.0.0.1:8080")
    def fail(*args):
        raise RuntimeError("synthetic error")
    monkeypatch.setattr(compatible, "request_json", fail)
    result = _search({"query": "今日の日付"})
    assert not result.success and "configured" in result.error.lower()
