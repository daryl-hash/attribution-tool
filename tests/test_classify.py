"""Classification tests against a stub client — no network, no API key."""

import json
from types import SimpleNamespace

import anthropic

from funnel import classify
from funnel.pages import Page
from funnel.stages import load_stages

STAGES = load_stages()
STAGE_NAMES = [stage.name for stage in STAGES]


class StubClient:
    """Records the request and replays a canned response."""

    def __init__(self, responder):
        self.calls = []
        outer = self

        class Messages:
            def create(self, **kwargs):
                outer.calls.append(kwargs)
                return responder(kwargs)

        self.messages = Messages()


def text_response(payload):
    return SimpleNamespace(content=[SimpleNamespace(type="text", text=json.dumps(payload))])


def sample_pages(count=3):
    return [
        Page(url=f"https://example.com/p{i}", title=f"Page {i}", meta_description="desc")
        for i in range(count)
    ]


def test_classify_pages_maps_results_back_in_order():
    def responder(kwargs):
        return text_response(
            {
                "classifications": [
                    {"index": 2, "stage": "Transact", "confidence": 0.95, "reasoning": "checkout"},
                    {"index": 0, "stage": "Discover", "confidence": 0.7, "reasoning": "blog"},
                    {"index": 1, "stage": "Compare", "confidence": 0.8, "reasoning": "pricing"},
                ]
            }
        )

    client = StubClient(responder)
    results = classify.classify_pages(
        sample_pages(), stages=STAGES, domain="example.com", client=client, workers=1
    )
    assert [r.stage for r in results] == ["Discover", "Compare", "Transact"]
    assert [r.url for r in results] == [f"https://example.com/p{i}" for i in range(3)]


def test_request_carries_schema_cached_system_prompt_and_effort():
    client = StubClient(
        lambda kwargs: text_response(
            {"classifications": [{"index": 0, "stage": "Discover", "confidence": 0.5, "reasoning": "x"}]}
        )
    )
    classify.classify_pages(
        sample_pages(1), stages=STAGES, domain="example.com", client=client, effort="high"
    )

    request = client.calls[0]
    assert request["model"] == "claude-opus-5"
    assert request["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert "Discover" in request["system"][0]["text"]  # definitions are inlined
    assert request["output_config"]["effort"] == "high"
    schema = request["output_config"]["format"]["schema"]
    item = schema["properties"]["classifications"]["items"]
    assert item["properties"]["stage"]["enum"] == STAGE_NAMES
    assert item["additionalProperties"] is False


def test_batching_splits_requests():
    client = StubClient(lambda kwargs: text_response({"classifications": []}))
    classify.classify_pages(
        sample_pages(5), stages=STAGES, domain="example.com", client=client, batch_size=2, workers=1
    )
    assert len(client.calls) == 3


def test_api_failure_becomes_error_rows_not_an_exception():
    def responder(kwargs):
        raise anthropic.APIConnectionError(request=None)

    results = classify.classify_pages(
        sample_pages(2), stages=STAGES, domain="example.com", client=StubClient(responder), workers=1
    )
    assert [r.stage for r in results] == ["", ""]
    assert all("classification failed" in r.error for r in results)


def test_malformed_json_becomes_error_rows():
    client = StubClient(lambda kwargs: SimpleNamespace(content=[SimpleNamespace(type="text", text="{oops")]))
    results = classify.classify_pages(
        sample_pages(1), stages=STAGES, domain="example.com", client=client, workers=1
    )
    assert results[0].stage == ""
    assert "classification failed" in results[0].error


def test_missing_and_unknown_entries_are_flagged():
    client = StubClient(
        lambda kwargs: text_response(
            {
                "classifications": [
                    {"index": 0, "stage": "Consideration", "confidence": 0.9, "reasoning": "?"},
                    {"index": 99, "stage": "Discover", "confidence": 0.9, "reasoning": "not ours"},
                ]
            }
        )
    )
    results = classify.classify_pages(
        sample_pages(2), stages=STAGES, domain="example.com", client=client, workers=1
    )
    assert results[0].stage == "" and "unknown stage" in results[0].error
    assert results[1].stage == "" and "no entry" in results[1].error


def test_confidence_is_clamped():
    client = StubClient(
        lambda kwargs: text_response(
            {"classifications": [{"index": 0, "stage": "Discover", "confidence": 4.2, "reasoning": "x"}]}
        )
    )
    results = classify.classify_pages(
        sample_pages(1), stages=STAGES, domain="example.com", client=client, workers=1
    )
    assert results[0].confidence == 1.0


def test_unreadable_page_is_still_sent_with_a_note():
    client = StubClient(lambda kwargs: text_response({"classifications": []}))
    page = Page(url="https://example.com/gone", error="HTTP 404")
    classify.classify_pages([page], stages=STAGES, domain="example.com", client=client, workers=1)
    prompt = client.calls[0]["messages"][0]["content"]
    assert "judge from the URL alone" in prompt
    assert "path: /gone" in prompt
