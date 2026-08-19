"""Turn a signed-off review CSV into the Channel Funnel Key YAML.

The key is URL pattern rules per stage + a per-page exception list + the channel
job sheet. Rules are derived, then *verified*: any page the rules would get wrong
is written out as an explicit exception, so the key always reproduces the CSV the
reviewer signed exactly.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from fnmatch import fnmatchcase
from pathlib import Path
from urllib.parse import urlparse

import yaml

from .review import ReviewRow
from .stages import Stage

DEFAULT_MIN_PAGES = 3
DEFAULT_PURITY = 0.8

# A starting point for the channel job sheet conversation, not an answer.
CHANNEL_JOB_SHEET_TEMPLATE = [
    {"channel": "google / organic", "hired_for": "Discover", "judge_on": "progression to Research"},
    {"channel": "google / cpc (brand)", "hired_for": "Transact", "judge_on": "progression to Transact"},
    {"channel": "google / cpc (non-brand)", "hired_for": "Research", "judge_on": "progression to Compare"},
    {"channel": "meta / paid", "hired_for": "Discover", "judge_on": "progression to Research"},
    {"channel": "email / newsletter", "hired_for": "Validate", "judge_on": "progression to Transact"},
    {"channel": "(direct) / (none)", "hired_for": "Transact", "judge_on": "progression to Transact"},
]

HEADER = """\
# Channel Funnel Key — {domain}
#
# The consultancy artefact. Generated from a human-reviewed classification CSV;
# every stage below was seen and signed off by a person, not by a model.
#
# Precedence when resolving a URL to a stage:
#   1. page_exceptions   (exact path match)
#   2. url_rules         (most specific pattern first)
#   3. default_stage
#
# Regenerate with:
#   python -m funnel build-key --csv {csv} --domain {domain} --out {out}
"""


@dataclass
class Rule:
    pattern: str
    stage: str
    pages: int


def path_of(url: str) -> str:
    parsed = urlparse(url)
    path = parsed.path or "/"
    if len(path) > 1 and path.endswith("/"):
        path = path.rstrip("/")
    return path


def _candidate_prefixes(path: str) -> list[str]:
    segments = [segment for segment in path.split("/") if segment]
    return ["/" + "/".join(segments[: i + 1]) for i in range(len(segments))]


def derive_rules(
    rows: list[ReviewRow],
    *,
    min_pages: int = DEFAULT_MIN_PAGES,
    purity: float = DEFAULT_PURITY,
) -> list[Rule]:
    """Find URL prefixes where a stage is the clear house rule for a section."""
    members: dict[str, list[ReviewRow]] = defaultdict(list)
    for row in rows:
        for prefix in _candidate_prefixes(path_of(row.url)):
            members[prefix].append(row)

    rules: list[Rule] = []
    # Shallow prefixes first: prefer one broad rule over several narrow ones.
    for prefix in sorted(members, key=lambda value: (value.count("/"), value)):
        group = [row for row in members[prefix] if path_of(row.url) != prefix]
        if len(group) < min_pages:
            continue
        counts = Counter(row.effective_stage for row in group)
        stage, count = counts.most_common(1)[0]
        if count / len(group) < purity:
            continue
        pattern = f"{prefix}/*"
        # Skip a rule an accepted ancestor already covers with the same stage.
        if any(
            rule.stage == stage and fnmatchcase(f"{prefix}/x", rule.pattern) for rule in rules
        ):
            continue
        rules.append(Rule(pattern=pattern, stage=stage, pages=len(group)))

    return sorted(rules, key=lambda rule: (-len(rule.pattern.rstrip("*")), rule.pattern))


def resolve(path: str, *, rules: list[Rule], exceptions: dict[str, str], default_stage: str) -> str:
    """Resolve one site-relative path to a stage, applying the key's precedence."""
    if path in exceptions:
        return exceptions[path]
    for rule in sorted(rules, key=lambda rule: (-len(rule.pattern.rstrip("*")), rule.pattern)):
        if fnmatchcase(path, rule.pattern):
            return rule.stage
    return default_stage


def build_key(
    rows: list[ReviewRow],
    *,
    domain: str,
    stages: list[Stage],
    csv_path: Path | str = "",
    out_path: Path | str = "",
    reviewer: str = "",
    signed_off_at: str | None = None,
    min_pages: int = DEFAULT_MIN_PAGES,
    purity: float = DEFAULT_PURITY,
) -> dict:
    """Build the Channel Funnel Key. Rules plus exceptions reproduce `rows` exactly."""
    in_key = [row for row in rows if not row.excluded]
    excluded = [row for row in rows if row.excluded]
    if not in_key:
        raise ValueError("every row is excluded — nothing to write a key for")

    rules = derive_rules(in_key, min_pages=min_pages, purity=purity)
    default_stage = Counter(row.effective_stage for row in in_key).most_common(1)[0][0]

    # Verification pass: anything the rules get wrong becomes an explicit exception.
    exceptions: dict[str, str] = {}
    notes: dict[str, str] = {}
    for row in in_key:
        path = path_of(row.url)
        if resolve(path, rules=rules, exceptions=exceptions, default_stage=default_stage) != row.effective_stage:
            exceptions[path] = row.effective_stage
            if row.reviewer_note:
                notes[path] = row.reviewer_note

    mismatches = [
        row.url
        for row in in_key
        if resolve(path_of(row.url), rules=rules, exceptions=exceptions, default_stage=default_stage)
        != row.effective_stage
    ]
    if mismatches:  # pragma: no cover - defensive; the pass above is exhaustive
        raise AssertionError(f"key does not reproduce the reviewed CSV for: {mismatches[:5]}")

    overridden = [row for row in rows if row.overridden]
    counts = Counter(row.effective_stage for row in in_key)

    return {
        "client": {
            "domain": domain,
            "site_url": f"https://{domain}" if "://" not in domain else domain,
        },
        "provenance": {
            "generated_by": "funnel sitemap classifier",
            "generated_at": signed_off_at or datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "reviewed_from": str(csv_path),
            "signed_off_by": reviewer or "UNSIGNED — set --reviewer before this key is used",
            "pages_reviewed": len(rows),
            "pages_in_key": len(in_key),
            "pages_excluded": len(excluded),
            "reviewer_overrides": len(overridden),
        },
        "stages": [{"name": stage.name, "means": stage.summary} for stage in stages],
        "default_stage": default_stage,
        "url_rules": [
            {"pattern": rule.pattern, "stage": rule.stage, "pages": rule.pages} for rule in rules
        ],
        "page_exceptions": [
            {"path": path, "stage": stage, **({"note": notes[path]} if path in notes else {})}
            for path, stage in sorted(exceptions.items())
        ],
        "excluded_paths": sorted(path_of(row.url) for row in excluded),
        "stage_distribution": {name: counts.get(name, 0) for name in [s.name for s in stages]},
        "channel_job_sheet": CHANNEL_JOB_SHEET_TEMPLATE,
    }


def write_key(key: dict, path: Path, *, csv_path: Path | str = "") -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    header = HEADER.format(domain=key["client"]["domain"], csv=csv_path or "review.csv", out=path)
    body = yaml.safe_dump(key, sort_keys=False, allow_unicode=True, width=100)
    path.write_text(header + "\n" + body, encoding="utf-8")
    return path


def load_key(path: Path) -> dict:
    return yaml.safe_load(Path(path).read_text(encoding="utf-8"))


def stage_for_url(url: str, key: dict) -> str:
    """Resolve a URL against a loaded key — the downstream ETL's entry point."""
    rules = [
        Rule(pattern=rule["pattern"], stage=rule["stage"], pages=rule.get("pages", 0))
        for rule in key.get("url_rules", [])
    ]
    exceptions = {item["path"]: item["stage"] for item in key.get("page_exceptions", [])}
    path = path_of(url)
    if path in set(key.get("excluded_paths", [])):
        return ""
    return resolve(path, rules=rules, exceptions=exceptions, default_stage=key["default_stage"])
