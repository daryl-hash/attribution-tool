"""Draft a funnel stage for each page with the Claude API.

The model drafts; the reviewer signs off. Nothing here writes a Channel Funnel
Key — it writes a CSV a human argues with.
"""

from __future__ import annotations

import json
import logging
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from urllib.parse import urlparse

import anthropic

from .pages import Page
from .stages import Stage, definitions_prompt

log = logging.getLogger(__name__)

MODEL = "claude-opus-5"
DEFAULT_BATCH_SIZE = 20
DEFAULT_WORKERS = 4
MAX_TOKENS = 16000

SYSTEM_PROMPT = """\
You are segmenting a website's pages into funnel stages for the Channel Funnel \
Key — the config that decides which job each marketing channel is judged on. A \
consultant reviews and overrides every line you produce, so your value is an \
honest first draft with calibrated confidence, not confident-sounding filler.

Classify each page by the job the page does for a visitor who lands on it \
directly from search or an ad — not by where it sits in the navigation, and not \
by how much traffic it gets. One page, one stage: pick the dominant intent.

## Stage definitions

{definitions}

## How to judge

- The URL path is strong evidence of a site's own information architecture; the \
title and meta description tell you what the page actually offers. Weigh them \
together and say which one drove your call.
- A page whose primary action IS the conversion is Transact. A page that merely \
carries a contact CTA in its header is not.
- Utility and legal URLs (login, account, admin, tag or pagination archives, job \
adverts, boilerplate legal) do no funnel job. Still assign the closest stage, \
but set confidence at or below 0.3 and say plainly in the reasoning that the \
page is a candidate for exclusion from the key.
- Where the only signal is the URL — the title and meta description are missing \
— cap confidence at 0.5 and say so.

## Confidence

A calibrated 0.0–1.0 estimate that a careful reviewer would agree with you.
- 0.85–1.0: the page states its job unambiguously.
- 0.6–0.84: the evidence points one way, with a defensible alternative.
- 0.3–0.59: genuinely ambiguous, or two stages have equal claim.
- below 0.3: little evidence, or a page that probably does not belong in the key.

Do not cluster everything at 0.9. A draft where nothing needs review is a draft \
the reviewer cannot trust.

## Reasoning

One sentence, maximum 30 words, stating the evidence you used. Name the \
runner-up stage when the call was close. No restating the definitions.\
"""

USER_PROMPT = """\
Classify these {count} pages from {domain}. Return one entry per page, using the \
`index` given here.

{pages}\
"""


@dataclass
class Classification:
    url: str
    stage: str
    confidence: float
    reasoning: str
    error: str = ""


def _schema(stage_names: list[str]) -> dict:
    return {
        "type": "json_schema",
        "schema": {
            "type": "object",
            "properties": {
                "classifications": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "index": {"type": "integer"},
                            "stage": {"type": "string", "enum": stage_names},
                            "confidence": {"type": "number"},
                            "reasoning": {"type": "string"},
                        },
                        "required": ["index", "stage", "confidence", "reasoning"],
                        "additionalProperties": False,
                    },
                }
            },
            "required": ["classifications"],
            "additionalProperties": False,
        },
    }


def _render_page(index: int, page: Page) -> str:
    path = urlparse(page.url).path or "/"
    lines = [f"[{index}] path: {path}", f"    url: {page.url}"]
    lines.append(f"    title: {page.title}" if page.title else "    title: (none found)")
    lines.append(
        f"    meta description: {page.meta_description}"
        if page.meta_description
        else "    meta description: (none found)"
    )
    if page.h1:
        lines.append(f"    h1: {page.h1}")
    if page.error:
        lines.append(f"    note: page could not be read ({page.error}); judge from the URL alone")
    return "\n".join(lines)


def _batches(pages: list[Page], size: int) -> list[list[tuple[int, Page]]]:
    indexed = list(enumerate(pages))
    return [indexed[i : i + size] for i in range(0, len(indexed), size)]


def classify_batch(
    client: anthropic.Anthropic,
    batch: list[tuple[int, Page]],
    *,
    stages: list[Stage],
    domain: str,
    model: str = MODEL,
    effort: str = "medium",
) -> dict[int, Classification]:
    """Classify one batch. Never raises — API failures come back as error rows."""
    names = [stage.name for stage in stages]
    rendered = "\n\n".join(_render_page(index, page) for index, page in batch)

    try:
        response = client.messages.create(
            model=model,
            max_tokens=MAX_TOKENS,
            system=[
                {
                    "type": "text",
                    "text": SYSTEM_PROMPT.format(definitions=definitions_prompt(stages)),
                    "cache_control": {"type": "ephemeral"},
                }
            ],
            messages=[
                {
                    "role": "user",
                    "content": USER_PROMPT.format(
                        count=len(batch), domain=domain, pages=rendered
                    ),
                }
            ],
            output_config={"format": _schema(names), "effort": effort},
        )
        text = next(block.text for block in response.content if block.type == "text")
        payload = json.loads(text)
    except (anthropic.APIError, ValueError, StopIteration, json.JSONDecodeError) as exc:
        detail = f"{exc.__class__.__name__}: {exc}"
        log.warning("batch of %s pages failed — %s", len(batch), detail)
        return {
            index: Classification(page.url, "", 0.0, "", error=f"classification failed — {detail}")
            for index, page in batch
        }

    by_index = {index: page for index, page in batch}
    results: dict[int, Classification] = {}
    for item in payload.get("classifications", []):
        index = item.get("index")
        if index not in by_index:
            continue
        stage = item.get("stage", "")
        results[index] = Classification(
            url=by_index[index].url,
            stage=stage if stage in names else "",
            confidence=min(1.0, max(0.0, float(item.get("confidence", 0.0)))),
            reasoning=str(item.get("reasoning", "")).strip(),
            error="" if stage in names else f"model returned unknown stage {stage!r}",
        )

    for index, page in batch:
        if index not in results:
            results[index] = Classification(
                page.url, "", 0.0, "", error="model returned no entry for this page"
            )
    return results


def classify_pages(
    pages: list[Page],
    *,
    stages: list[Stage],
    domain: str,
    client: anthropic.Anthropic | None = None,
    model: str = MODEL,
    effort: str = "medium",
    batch_size: int = DEFAULT_BATCH_SIZE,
    workers: int = DEFAULT_WORKERS,
) -> list[Classification]:
    """Classify every page, in input order."""
    if not pages:
        return []
    client = client or anthropic.Anthropic()
    batches = _batches(pages, batch_size)
    log.info(
        "classifying %s pages in %s batch(es) of up to %s with %s",
        len(pages), len(batches), batch_size, model,
    )

    done = 0

    def run(batch: list[tuple[int, Page]]) -> dict[int, Classification]:
        nonlocal done
        result = classify_batch(
            client, batch, stages=stages, domain=domain, model=model, effort=effort
        )
        done += 1
        log.info("classified batch %s/%s", done, len(batches))
        return result

    merged: dict[int, Classification] = {}
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        for result in pool.map(run, batches):
            merged.update(result)

    return [merged[index] for index in range(len(pages))]
