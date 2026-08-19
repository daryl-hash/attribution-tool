"""A WAF challenge must be reported as a WAF challenge, not as an empty site."""

from types import SimpleNamespace

from funnel import discovery, pages as pages_mod


def response(status=403, headers=None, body="", url="https://example.com/"):
    return SimpleNamespace(
        status_code=status,
        headers=headers or {},
        text=body,
        content=body.encode(),
        url=url,
    )


def test_cloudflare_challenge_is_recognised():
    assert discovery.looks_like_bot_challenge(
        response(403, {"cf-mitigated": "challenge", "server": "cloudflare"})
    )


def test_challenge_recognised_from_body_when_headers_are_bare():
    assert discovery.looks_like_bot_challenge(
        response(503, {"content-type": "text/html"}, "<title>Just a moment...</title>")
    )


def test_ordinary_404_is_not_a_challenge():
    assert not discovery.looks_like_bot_challenge(response(404, {"content-type": "text/html"}, "Not found"))


def test_success_is_not_a_challenge():
    assert not discovery.looks_like_bot_challenge(response(200, {"server": "cloudflare"}))


def test_blocked_page_fetch_says_so(monkeypatch):
    session = SimpleNamespace(
        get=lambda url, timeout, allow_redirects: response(
            403, {"cf-mitigated": "challenge", "content-type": "text/html"}, "Just a moment..."
        )
    )
    page = pages_mod.fetch_page(session, "https://example.com/pricing")
    assert page.error == "blocked by bot challenge (HTTP 403)"
    assert not page.has_signals


def test_read_urls_file_handles_comments_blanks_and_csv_exports(tmp_path):
    path = tmp_path / "urls.txt"
    path.write_text(
        "\n".join(
            [
                "# exported from Screaming Frog",
                "Address",
                "https://example.com/",
                "",
                '"https://example.com/pricing",200,"Pricing"',
                "not-a-url",
                "https://example.com/contact",
            ]
        ),
        encoding="utf-8",
    )
    assert discovery.read_urls_file(path) == [
        "https://example.com/",
        "https://example.com/pricing",
        "https://example.com/contact",
    ]


def test_discover_from_urls_file_skips_crawling(tmp_path, monkeypatch):
    path = tmp_path / "urls.txt"
    path.write_text("https://example.com/a\nhttps://example.com/b\nhttps://other.com/c\n")

    monkeypatch.setattr(discovery, "normalise_base_url", lambda *a, **k: "https://example.com")

    def explode(*args, **kwargs):  # pragma: no cover - must not be reached
        raise AssertionError("discovery must not crawl when a URL list is supplied")

    monkeypatch.setattr(discovery, "collect_sitemap_urls", explode)
    monkeypatch.setattr(discovery, "crawl_nav_links", explode)

    found = discovery.discover(
        "example.com", session=SimpleNamespace(), urls_file=path, max_pages=100
    )
    assert found.method == "urls-file"
    assert found.urls == ["https://example.com/a", "https://example.com/b"]  # off-site dropped
