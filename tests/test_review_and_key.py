import pytest

from funnel import keyfile, review, summary
from funnel.classify import Classification
from funnel.pages import Page
from funnel.stages import load_stages

STAGES = load_stages()
STAGE_NAMES = [stage.name for stage in STAGES]


def row(url, proposed, final="", confidence=0.9, note=""):
    return review.ReviewRow(
        url=url, proposed_stage=proposed, final_stage=final, confidence=confidence, reviewer_note=note
    )


def sample_rows():
    rows = [row(f"https://example.com/blog/post-{i}", "Discover") for i in range(6)]
    rows += [row(f"https://example.com/services/service-{i}", "Research") for i in range(4)]
    rows += [
        row("https://example.com/pricing", "Compare"),
        row("https://example.com/case-studies/acme", "Validate"),
        row("https://example.com/contact", "Transact"),
        # A page whose section rule would get it wrong — must become an exception.
        row("https://example.com/blog/free-consultation", "Discover", final="Transact", note="lead form"),
    ]
    return rows


def test_build_rows_records_what_could_not_be_seen():
    pages = [Page(url="https://example.com/a"), Page(url="https://example.com/b", error="HTTP 404")]
    classifications = [
        Classification("https://example.com/a", "Discover", 0.7, "blog-shaped path"),
        Classification("https://example.com/b", "", 0.0, "", error="model returned no entry for this page"),
    ]
    rows = review.build_rows(pages, classifications)
    assert rows[0].fetch_note == "no title or meta description"
    assert "HTTP 404" in rows[1].fetch_note
    assert "no entry" in rows[1].fetch_note


def test_csv_round_trip_and_override(tmp_path):
    path = tmp_path / "review.csv"
    review.write_csv(sample_rows(), path)
    read_back = review.read_csv(path, valid_stages=STAGE_NAMES)

    assert len(read_back) == len(sample_rows())
    override = next(r for r in read_back if r.url.endswith("free-consultation"))
    assert override.effective_stage == "Transact"
    assert override.overridden
    assert not read_back[0].overridden


def test_read_csv_accepts_case_insensitive_stage_names(tmp_path):
    path = tmp_path / "review.csv"
    review.write_csv([row("https://example.com/x", "Discover", final="transact")], path)
    assert review.read_csv(path, valid_stages=STAGE_NAMES)[0].final_stage == "Transact"


def test_read_csv_rejects_unknown_stage(tmp_path):
    path = tmp_path / "review.csv"
    review.write_csv([row("https://example.com/x", "Discover", final="Consideration")], path)
    with pytest.raises(review.ReviewError, match="Consideration"):
        review.read_csv(path, valid_stages=STAGE_NAMES)


def test_read_csv_rejects_row_with_no_stage(tmp_path):
    path = tmp_path / "review.csv"
    review.write_csv([row("https://example.com/x", "")], path)
    with pytest.raises(review.ReviewError, match="no stage"):
        review.read_csv(path, valid_stages=STAGE_NAMES)


def test_exclude_is_a_valid_override(tmp_path):
    path = tmp_path / "review.csv"
    review.write_csv([row("https://example.com/login", "Transact", final="Exclude")], path)
    assert review.read_csv(path, valid_stages=STAGE_NAMES)[0].excluded


def test_key_reproduces_every_reviewed_row():
    rows = sample_rows()
    key = keyfile.build_key(rows, domain="example.com", stages=STAGES, reviewer="Daryl")
    for reviewed in rows:
        assert keyfile.stage_for_url(reviewed.url, key) == reviewed.effective_stage


def test_key_derives_section_rules_and_records_the_exception():
    key = keyfile.build_key(sample_rows(), domain="example.com", stages=STAGES)
    patterns = {rule["pattern"]: rule["stage"] for rule in key["url_rules"]}
    assert patterns.get("/blog/*") == "Discover"
    assert patterns.get("/services/*") == "Research"

    exceptions = {item["path"]: item for item in key["page_exceptions"]}
    assert exceptions["/blog/free-consultation"]["stage"] == "Transact"
    assert exceptions["/blog/free-consultation"]["note"] == "lead form"


def test_key_excludes_excluded_rows():
    rows = sample_rows() + [row("https://example.com/login", "Transact", final="Exclude")]
    key = keyfile.build_key(rows, domain="example.com", stages=STAGES)
    assert "/login" in key["excluded_paths"]
    assert keyfile.stage_for_url("https://example.com/login", key) == ""
    assert key["provenance"]["pages_excluded"] == 1


def test_key_marks_itself_unsigned_without_a_reviewer():
    key = keyfile.build_key(sample_rows(), domain="example.com", stages=STAGES)
    assert "UNSIGNED" in key["provenance"]["signed_off_by"]


def test_key_write_and_load_round_trip(tmp_path):
    key = keyfile.build_key(sample_rows(), domain="example.com", stages=STAGES, reviewer="Daryl")
    path = keyfile.write_key(key, tmp_path / "key.yaml")
    loaded = keyfile.load_key(path)
    assert loaded["client"]["domain"] == "example.com"
    assert loaded["channel_job_sheet"]
    assert keyfile.stage_for_url("https://example.com/blog/post-1", loaded) == "Discover"


def test_key_refuses_when_everything_is_excluded():
    rows = [row("https://example.com/login", "Transact", final="Exclude")]
    with pytest.raises(ValueError, match="excluded"):
        keyfile.build_key(rows, domain="example.com", stages=STAGES)


def test_summary_counts_and_flags():
    rows = sample_rows() + [row("https://example.com/unsure", "Compare", confidence=0.3)]
    text = summary.format_summary(rows, STAGE_NAMES)
    assert "Discover" in text and "Transact" in text
    assert "1 row(s) overridden" in text
    assert "below 0.60 confidence" in text
    counts = summary.distribution(rows, STAGE_NAMES)
    assert counts["Discover"] == 6  # the overridden blog post now counts as Transact
    assert counts["Transact"] == 2


def test_reviewed_rows_are_not_flagged_as_low_confidence():
    rows = [row("https://example.com/a", "Compare", final="Validate", confidence=0.1)]
    assert summary.low_confidence_rows(rows) == []
    assert "below" not in summary.format_summary(rows, STAGE_NAMES)


def test_low_confidence_rows_sorted():
    rows = [row("https://example.com/a", "Compare", confidence=0.9), row("https://example.com/b", "Compare", confidence=0.2)]
    assert [r.url for r in summary.low_confidence_rows(rows)] == ["https://example.com/b"]
