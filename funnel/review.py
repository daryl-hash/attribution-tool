"""The review CSV — the human gate between the model's draft and the key.

Columns
-------
url, title, meta_description   what the classifier saw
proposed_stage, confidence, reasoning   what the model drafted
final_stage                    YOUR override; blank means "accept the proposal"
reviewer_note                  why you overrode it (carried into the key)
fetch_note                     anything the classifier could not see
"""

from __future__ import annotations

import csv
from dataclasses import dataclass, fields
from pathlib import Path

from .classify import Classification
from .pages import Page
from .stages import EXCLUDE

FIELDNAMES = [
    "url",
    "title",
    "meta_description",
    "proposed_stage",
    "confidence",
    "reasoning",
    "final_stage",
    "reviewer_note",
    "fetch_note",
]


class ReviewError(RuntimeError):
    """Raised when a reviewed CSV cannot be trusted as a sign-off."""


@dataclass
class ReviewRow:
    url: str
    title: str = ""
    meta_description: str = ""
    proposed_stage: str = ""
    confidence: float = 0.0
    reasoning: str = ""
    final_stage: str = ""
    reviewer_note: str = ""
    fetch_note: str = ""

    @property
    def effective_stage(self) -> str:
        """The stage that counts: the override if present, else the proposal."""
        return self.final_stage or self.proposed_stage

    @property
    def reviewed(self) -> bool:
        """A human has put their name to this row's stage."""
        return bool(self.final_stage)

    @property
    def overridden(self) -> bool:
        return bool(self.final_stage) and self.final_stage != self.proposed_stage

    @property
    def excluded(self) -> bool:
        return self.effective_stage == EXCLUDE


def build_rows(pages: list[Page], classifications: list[Classification]) -> list[ReviewRow]:
    rows = []
    for page, classification in zip(pages, classifications, strict=True):
        notes = []
        if page.error:
            notes.append(page.error)
        else:
            missing = page.missing_signals()
            if missing:
                notes.append("no " + " or ".join(missing))
        if classification.error:
            notes.append(classification.error)
        rows.append(
            ReviewRow(
                url=page.url,
                title=page.title,
                meta_description=page.meta_description,
                proposed_stage=classification.stage,
                confidence=round(classification.confidence, 2),
                reasoning=classification.reasoning,
                fetch_note="; ".join(notes),
            )
        )
    return rows


def write_csv(rows: list[ReviewRow], path: Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDNAMES)
        writer.writeheader()
        for row in rows:
            writer.writerow({name: getattr(row, name) for name in FIELDNAMES})
    return path


def read_csv(path: Path, *, valid_stages: list[str]) -> list[ReviewRow]:
    """Read a reviewed CSV back, validating every override a human typed."""
    path = Path(path)
    allowed = {name.lower(): name for name in [*valid_stages, EXCLUDE]}
    known = {field.name for field in fields(ReviewRow)}

    with path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None or "url" not in reader.fieldnames:
            raise ReviewError(f"{path} has no 'url' column — is it the review CSV?")

        rows: list[ReviewRow] = []
        problems: list[str] = []
        seen: set[str] = set()

        for line_number, raw in enumerate(reader, start=2):
            data = {
                key.strip(): (value or "").strip()
                for key, value in raw.items()
                if key and key.strip() in known
            }
            url = data.get("url", "")
            if not url:
                continue
            if url in seen:
                problems.append(f"line {line_number}: duplicate url {url}")
                continue
            seen.add(url)

            try:
                data["confidence"] = float(data.get("confidence") or 0.0)
            except ValueError:
                data["confidence"] = 0.0

            for column in ("proposed_stage", "final_stage"):
                value = data.get(column, "")
                if not value:
                    continue
                canonical = allowed.get(value.lower())
                if canonical is None:
                    problems.append(
                        f"line {line_number}: {column} {value!r} is not one of "
                        f"{', '.join([*valid_stages, EXCLUDE])}"
                    )
                    continue
                data[column] = canonical

            row = ReviewRow(**data)
            if not row.effective_stage:
                problems.append(
                    f"line {line_number}: {url} has no stage — fill in final_stage before sign-off"
                )
            rows.append(row)

    if problems:
        raise ReviewError(
            f"{path} is not ready to sign off ({len(problems)} problem(s)):\n  "
            + "\n  ".join(problems)
        )
    if not rows:
        raise ReviewError(f"{path} contains no rows")
    return rows
