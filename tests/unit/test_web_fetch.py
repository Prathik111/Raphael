import pytest

from ai_ecosystem.tools.local.web_fetch import public_url, extract_text, web_guard


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/x",
        "https://localhost/x",
        "https://169.254.169.254/x",
        "https://user:pass@example.com",
        "file:///tmp/a",
    ],
)
def test_fetch_rejects_private_or_credential_targets(url):
    with pytest.raises(ValueError):
        public_url(url)


def test_html_is_evidence_without_scripts():
    text = extract_text("<html><script>bad()</script><h1>Report</h1><p>Revenue rose.</p></html>")
    assert "Revenue rose." in text
    assert "bad()" not in text


def test_web_privacy_guard_prevents_known_credentials():
    assert web_guard({"query": "sk-" + "a" * 24})
    assert web_guard({"query": "public climate report"}) is None


def test_news_index_is_not_misreported_as_an_article_or_fetched(monkeypatch):
    from ai_ecosystem.tools.local.web_fetch import _fetch

    monkeypatch.setattr(
        "ai_ecosystem.tools.local.web_fetch._download",
        lambda _: pytest.fail("Do not request an opaque index"),
    )
    result = _fetch({"url": "https://news.google.com/rss/articles/opaque"})
    assert not result.success
    assert "news-index reference" in result.error
    assert "direct article URL" in result.error


def test_tls_failure_is_reported_without_claiming_a_redirect(monkeypatch):
    import ssl
    import httpcore
    from ai_ecosystem.tools.local.web_fetch import _fetch

    async def failed(url):
        try:
            raise ssl.SSLCertVerificationError(1, "certificate has expired")
        except ssl.SSLCertVerificationError as error:
            raise httpcore.ConnectError("public TLS failed") from error

    monkeypatch.setattr("ai_ecosystem.tools.local.web_fetch._download", failed)
    result = _fetch({"url": "https://publisher.test/report"})
    assert not result.success
    assert "TLS certificate verification failed" in result.error
    assert "redirect" not in result.error
    assert result.output["error_code"] == "tls_verification"
