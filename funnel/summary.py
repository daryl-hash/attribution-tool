"""Stage distribution summary — what the run actually produced."""

from __future__ import annotations

from collections import Counter

from .review import ReviewRow
from .stages import EXCLUDE

LOW_CONFIDENCE = 0.6


def distribution(rows: list[ReviewRow], stage_names: list[str]) -> dict[str, int]:
    counts = Counter(row.effective_stage for row in rows)
    ordered = {name: counts.get(name, 0) for name in stage_names}
    for name, count in counts.items():
        if name not in ordered:
            ordered[name] = count
    return ordered


def bar(share: float, width: int = 24) -> str:
    filled = int(round(share * width))
    return "█" * filled + "·" * (width - filled)


def format_summary(
    rows: list[ReviewRow],
    stage_names: list[str],
    *,
    title: str = "Stage distribution",
    low_confidence: float = LOW_CONFIDENCE,
) -> str:
    counts = distribution(rows, stage_names)
    in_key = [row for row in rows if not row.excluded]
    total = len(in_key) or 1

    lines = [title, "=" * len(title), ""]
    for name in [n for n in counts if n != EXCLUDE]:
        count = counts[name]
        share = count / total
        label = name if name else "(unclassified)"
        lines.append(f"  {label:<14} {count:>5}  {share:>6.1%}  {bar(share)}")

    excluded = counts.get(EXCLUDE, 0)
    lines.append("")
    lines.append(f"  {'in key':<14} {len(in_key):>5}")
    if excluded:
        lines.append(f"  {'excluded':<14} {excluded:>5}")

    # A row the reviewer has signed is no longer the model's call to be unsure about.
    unsure = [
        row
        for row in in_key
        if not row.reviewed and row.effective_stage and row.confidence < low_confidence
    ]
    unclassified = [row for row in in_key if not row.effective_stage]
    overridden = [row for row in rows if row.overridden]

    lines.append("")
    if overridden:
        lines.append(f"  {len(overridden)} row(s) overridden by the reviewer")
    if unsure:
        lines.append(
            f"  {len(unsure)} row(s) below {low_confidence:.2f} confidence — review these first"
        )
    if unclassified:
        lines.append(f"  {len(unclassified)} row(s) the model could not classify — fill in by hand")
    if not (unsure or unclassified or overridden):
        lines.append("  no low-confidence or failed rows")

    return "\n".join(lines)


def low_confidence_rows(
    rows: list[ReviewRow], threshold: float = LOW_CONFIDENCE
) -> list[ReviewRow]:
    return sorted(
        (
            row
            for row in rows
            if not row.excluded and not row.reviewed and row.confidence < threshold
        ),
        key=lambda row: row.confidence,
    )
