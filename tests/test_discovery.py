from funnel import discovery


def test_parse_sitemap_urlset():
    xml = """<?xml version="1.0" encoding="UTF-8"?>
    <urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
      <url><loc>https://example.com/</loc></url>
      <url><loc>https://example.com/pricing</loc></url>
    </urlset>"""
    urls, nested = discovery.parse_sitemap(xml)
    assert urls == ["https://example.com/", "https://example.com/pricing"]
    assert nested == []


def test_parse_sitemap_index():
    xml = """<?xml version="1.0" encoding="UTF-8"?>
    <sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
      <sitemap><loc>https://example.com/post-sitemap.xml</loc></sitemap>
    </sitemapindex>"""
    urls, nested = discovery.parse_sitemap(xml)
    assert urls == []
    assert nested == ["https://example.com/post-sitemap.xml"]


def test_parse_sitemap_rejects_garbage():
    assert discovery.parse_sitemap("<html>not a sitemap</html>") == ([], [])


def test_normalise_url_strips_fragment_slash_and_tracking():
    assert discovery.normalise_url("https://Example.com/Pricing/#plans") == "https://example.com/Pricing"
    assert (
        discovery.normalise_url("https://example.com/a?utm_source=x&id=7", keep_query=True)
        == "https://example.com/a?id=7"
    )
    assert discovery.normalise_url("https://example.com/a?id=7") == "https://example.com/a"


def test_is_page_url_rejects_assets():
    assert discovery.is_page_url("https://example.com/guide")
    assert not discovery.is_page_url("https://example.com/brochure.pdf")
    assert not discovery.is_page_url("ftp://example.com/x")


def test_same_site_ignores_www():
    assert discovery.same_site("https://www.example.com/a", "https://example.com")
    assert not discovery.same_site("https://other.com/a", "https://example.com")
