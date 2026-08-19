from funnel import pages as pages_mod
from funnel import stages as stages_mod

HTML = """
<html><head>
  <title>  Pricing &amp; Plans  </title>
  <meta name="description" content="Compare our three plans.">
</head><body><h1>Simple pricing</h1></body></html>
"""


def test_extract_page():
    page = pages_mod.extract_page("https://example.com/pricing", HTML, status=200)
    assert page.title == "Pricing & Plans"
    assert page.meta_description == "Compare our three plans."
    assert page.h1 == "Simple pricing"
    assert page.missing_signals() == []


def test_extract_page_falls_back_to_og_tags():
    html = """<html><head>
      <meta property="og:title" content="OG title">
      <meta property="og:description" content="OG description">
    </head></html>"""
    page = pages_mod.extract_page("https://example.com/x", html)
    assert page.title == "OG title"
    assert page.meta_description == "OG description"


def test_extract_page_reports_missing_signals():
    page = pages_mod.extract_page("https://example.com/x", "<html></html>")
    assert page.missing_signals() == ["title", "meta description"]
    assert not page.has_signals


def test_pages_round_trip(tmp_path):
    original = [pages_mod.extract_page("https://example.com/pricing", HTML)]
    path = tmp_path / "pages.json"
    pages_mod.save_pages(original, path)
    assert pages_mod.load_pages(path) == original


def test_stage_definitions_load_from_claude_md():
    stages = stages_mod.load_stages()
    assert [stage.name for stage in stages] == [
        "Discover",
        "Research",
        "Compare",
        "Validate",
        "Transact",
    ]
    assert all(stage.summary and stage.body for stage in stages)
    assert "Typical pages" in stages[0].body
