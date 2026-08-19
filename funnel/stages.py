"""The five funnel stages, parsed from CLAUDE.md.

CLAUDE.md is the source of truth for what each stage means. Editing the prose
there changes classification behaviour without touching code, which keeps the
stage definitions a consultancy artefact rather than a code detail.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DEFINITIONS_PATH = REPO_ROOT / "CLAUDE.md"

SECTION_HEADING = "## Funnel stage definitions"
NON_FUNNEL_HEADING = "### Handling non-funnel pages"

#: Reviewer-only value. The model never proposes it; a human writes it into
#: final_stage to drop a URL from the signed-off Channel Funnel Key.
EXCLUDE = "Exclude"


class StageDefinitionError(RuntimeError):
    """Raised when the stage definitions cannot be read from CLAUDE.md."""


@dataclass(frozen=True)
class Stage:
    name: str
    summary: str
    body: str

    def as_prompt_block(self) -> str:
        return f"### {self.name} — {self.summary}\n\n{self.body}".strip()


def load_stages(path: Path | None = None) -> list[Stage]:
    """Parse the stage definitions out of CLAUDE.md, in funnel order."""
    path = Path(path) if path else DEFAULT_DEFINITIONS_PATH
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise StageDefinitionError(f"cannot read stage definitions from {path}: {exc}") from exc

    start = text.find(SECTION_HEADING)
    if start == -1:
        raise StageDefinitionError(f"{path} has no '{SECTION_HEADING}' section")
    section = text[start + len(SECTION_HEADING) :]

    end = section.find(NON_FUNNEL_HEADING)
    if end != -1:
        section = section[:end]
    # Stop at the next top-level heading if the non-funnel section is absent.
    next_h2 = re.search(r"^## ", section, flags=re.MULTILINE)
    if next_h2:
        section = section[: next_h2.start()]

    stages: list[Stage] = []
    pattern = re.compile(r"^### (?P<name>[^\n—]+?)\s+—\s+(?P<summary>[^\n]+)$", flags=re.MULTILINE)
    matches = list(pattern.finditer(section))
    for i, match in enumerate(matches):
        body_start = match.end()
        body_end = matches[i + 1].start() if i + 1 < len(matches) else len(section)
        stages.append(
            Stage(
                name=match.group("name").strip(),
                summary=match.group("summary").strip(),
                body=section[body_start:body_end].strip(),
            )
        )

    if not stages:
        raise StageDefinitionError(f"{path} defines no stages under '{SECTION_HEADING}'")
    return stages


def stage_names(stages: list[Stage] | None = None) -> list[str]:
    return [stage.name for stage in (stages if stages is not None else load_stages())]


def definitions_prompt(stages: list[Stage]) -> str:
    return "\n\n".join(stage.as_prompt_block() for stage in stages)
