"""Command line entry point: classify → review in a spreadsheet → build the key."""

from __future__ import annotations

import argparse
import logging
import os
import sys
from pathlib import Path
from urllib.parse import urlparse

from . import credentials, discovery, keyfile, pages as pages_mod, review, summary
from .stages import EXCLUDE, StageDefinitionError, load_stages

log = logging.getLogger("funnel")


def _configure_logging(verbose: bool) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(message)s",
        stream=sys.stderr,
    )
    # The SDK's transport logs a line per request at INFO; only useful with -v.
    logging.getLogger("httpx").setLevel(logging.DEBUG if verbose else logging.WARNING)


def _domain_from_rows(rows: list[review.ReviewRow]) -> str:
    for row in rows:
        host = urlparse(row.url).netloc
        if host:
            return host
    return "unknown-domain"


def cmd_classify(args: argparse.Namespace) -> int:
    stages = load_stages(args.definitions)
    log.info("stages: %s", ", ".join(stage.name for stage in stages))

    # Checked before the crawl: a missing key should not cost 300 page fetches.
    if not args.no_classify:
        try:
            name, key = credentials.require_api_key()
        except credentials.MissingKeyError as exc:
            log.error("%s", exc)
            return 2
        log.info("API key: %s (%s)", credentials.mask(key), name)

    if args.from_pages:
        fetched = pages_mod.load_pages(args.from_pages)
        log.info("loaded %s pages from %s", len(fetched), args.from_pages)
        domain = args.domain or _domain_from_rows(
            [review.ReviewRow(url=page.url) for page in fetched]
        )
        notes: list[str] = [f"pages loaded from {args.from_pages}"]
        method = "cached"
    else:
        if not args.domain and args.urls_file:
            listed = discovery.read_urls_file(args.urls_file)
            if not listed:
                log.error("%s contains no URLs", args.urls_file)
                return 2
            args.domain = urlparse(listed[0]).netloc
        if not args.domain:
            log.error("--domain is required unless --from-pages or --urls-file is given")
            return 2
        session = discovery.build_session(args.timeout)
        found = discovery.discover(
            args.domain,
            session=session,
            max_pages=args.max_pages,
            max_depth=args.max_depth,
            respect_robots=not args.ignore_robots,
            keep_query=args.keep_query,
            timeout=args.timeout,
            urls_file=args.urls_file,
        )
        domain = urlparse(found.base_url).netloc
        notes = found.notes
        method = found.method
        log.info("discovered %s URL(s) via %s from %s", len(found.urls), method, found.base_url)
        for note in notes:
            log.info("  note: %s", note)
        if not found.urls:
            if found.blocked:
                log.error(
                    "%s is behind a bot challenge — %s request(s) were answered with a WAF "
                    "interstitial rather than a page:",
                    args.domain, len(found.blocked),
                )
                for entry in found.blocked[:5]:
                    log.error("    %s", entry)
                log.error(
                    "This is the site's WAF, not its robots.txt. Two ways forward:\n"
                    "  1. allowlist the classifier in the WAF — its User-Agent is %r —\n"
                    "     then re-run this command unchanged; or\n"
                    "  2. export the URLs (sitemap, Screaming Frog, GSC, the CMS) and pass\n"
                    "     them with --urls-file urls.txt. Pages that stay blocked are still\n"
                    "     classified from the URL alone, at capped confidence.",
                    discovery.USER_AGENT,
                )
            else:
                log.error(
                    "no URLs discovered for %s — try --ignore-robots, a larger --max-depth, "
                    "or pass a URL list with --urls-file",
                    args.domain,
                )
            return 1

        urls = found.urls[: args.limit] if args.limit else found.urls
        fetched = pages_mod.fetch_pages(
            urls,
            session=session,
            workers=args.fetch_workers,
            timeout=args.timeout,
            delay=args.delay,
        )
        if args.save_pages:
            pages_mod.save_pages(fetched, args.save_pages)
            log.info("saved fetched page signals to %s", args.save_pages)

    unreadable = [page for page in fetched if page.error]
    if unreadable:
        log.info("%s page(s) could not be read; classifying those from the URL alone", len(unreadable))

    # Imported late so --no-classify runs without an API key configured.
    from .classify import Classification, classify_pages

    if args.no_classify:
        classifications = [
            Classification(page.url, "", 0.0, "", error="not classified (--no-classify)")
            for page in fetched
        ]
    else:
        classifications = classify_pages(
            fetched,
            stages=stages,
            domain=domain,
            model=args.model,
            effort=args.effort,
            batch_size=args.batch_size,
            workers=args.workers,
        )

    rows = review.build_rows(fetched, classifications)
    out = review.write_csv(rows, args.out)

    stage_names = [stage.name for stage in stages]
    print()
    print(summary.format_summary(rows, stage_names, title=f"Proposed stage distribution — {domain}"))
    print()
    print(f"Review CSV: {out}")
    print(f"  {len(rows)} row(s). Discovery method: {method}.")
    for note in notes:
        print(f"  note: {note}")
    print()
    print("Next: open the CSV, set final_stage on anything you disagree with")
    print(f"      (any stage name, or {EXCLUDE} to drop the URL), add a reviewer_note, then:")
    print(f"      python -m funnel build-key --csv {out} --reviewer \"Your Name\"")

    failed = [row for row in rows if not row.proposed_stage and not args.no_classify]
    return 1 if failed and len(failed) == len(rows) else 0


def cmd_build_key(args: argparse.Namespace) -> int:
    stages = load_stages(args.definitions)
    stage_names = [stage.name for stage in stages]

    try:
        rows = review.read_csv(args.csv, valid_stages=stage_names)
    except review.ReviewError as exc:
        log.error("%s", exc)
        return 1

    domain = args.domain or _domain_from_rows(rows)
    try:
        key = keyfile.build_key(
            rows,
            domain=domain,
            stages=stages,
            csv_path=args.csv,
            out_path=args.out,
            reviewer=args.reviewer,
            min_pages=args.min_pages,
            purity=args.purity,
        )
    except ValueError as exc:
        log.error("%s", exc)
        return 1

    out = keyfile.write_key(key, args.out, csv_path=args.csv)

    print()
    print(summary.format_summary(rows, stage_names, title=f"Signed-off stage distribution — {domain}"))
    print()
    print(f"Channel Funnel Key: {out}")
    print(f"  {len(key['url_rules'])} URL rule(s), {len(key['page_exceptions'])} page exception(s), "
          f"default stage {key['default_stage']}")
    print(f"  {key['provenance']['pages_in_key']} page(s) in the key, "
          f"{key['provenance']['pages_excluded']} excluded, "
          f"{key['provenance']['reviewer_overrides']} reviewer override(s)")
    print("  verified: rules + exceptions reproduce every reviewed row exactly")
    if not args.reviewer:
        print("  WARNING: no --reviewer given — the key is marked UNSIGNED")
    print()
    print("Still to agree by hand: channel_job_sheet (the template is a starting point).")
    return 0


def cmd_summary(args: argparse.Namespace) -> int:
    stages = load_stages(args.definitions)
    stage_names = [stage.name for stage in stages]
    try:
        rows = review.read_csv(args.csv, valid_stages=stage_names)
    except review.ReviewError as exc:
        log.error("%s", exc)
        return 1

    print(summary.format_summary(rows, stage_names, title=f"Stage distribution — {args.csv}"))
    unsure = summary.low_confidence_rows(rows, args.threshold)
    if unsure:
        print()
        print(f"Lowest-confidence rows (below {args.threshold:.2f}):")
        for row in unsure[: args.show]:
            print(f"  {row.confidence:>4.2f}  {row.effective_stage:<10}  {row.url}")
            if row.reasoning:
                print(f"        {row.reasoning}")
    return 0


def cmd_check_key(args: argparse.Namespace) -> int:
    """Say whether a key is configured, where it came from, and (optionally) whether it works."""
    name, key = credentials.find_api_key()
    if not key:
        log.error("%s", credentials.missing_message())
        return 2

    from_file = name in getattr(args, "env_file_names", [])
    source = args.env_file_used if from_file else "the environment"
    print(f"API key: {credentials.mask(key)}  ({name}, from {source})")
    if not args.probe:
        print("Not verified against the API — re-run with --probe to check it works.")
        return 0

    import anthropic

    try:
        anthropic.Anthropic().models.list(limit=1)
    except Exception as exc:  # noqa: BLE001 — any failure is reported, not raised
        log.error("the key was rejected by the API: %s: %s", type(exc).__name__, exc)
        return 1
    print("Verified: the API accepted this key.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="funnel",
        description="Classify a site's pages into funnel stages and build the Channel Funnel Key.",
    )
    parser.add_argument("-v", "--verbose", action="store_true", help="debug logging")
    parser.add_argument(
        "--env-file",
        type=Path,
        default=None,
        help="read KEY=value lines from this file before running "
        "(default: .env in the working directory, then the project root). "
        "Real environment variables always win.",
    )
    parser.add_argument(
        "--definitions",
        type=Path,
        default=None,
        help="markdown file holding the stage definitions (default: CLAUDE.md at the repo root)",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    classify = subparsers.add_parser(
        "classify", help="discover pages, draft a stage for each, write the review CSV"
    )
    classify.add_argument("--domain", help="e.g. example.com")
    classify.add_argument("--out", type=Path, default=Path("review.csv"), help="review CSV path")
    classify.add_argument("--max-pages", type=int, default=500, help="cap on discovered URLs")
    classify.add_argument("--limit", type=int, default=0, help="classify only the first N URLs")
    classify.add_argument("--max-depth", type=int, default=2, help="crawl depth when no sitemap exists")
    classify.add_argument("--fetch-workers", type=int, default=8, help="concurrent page fetches")
    classify.add_argument("--workers", type=int, default=4, help="concurrent classification batches")
    classify.add_argument("--batch-size", type=int, default=20, help="pages per API call")
    classify.add_argument("--model", default="claude-opus-5", help="Claude model id")
    classify.add_argument(
        "--effort",
        default="medium",
        choices=["low", "medium", "high", "xhigh", "max"],
        help="reasoning effort per batch (default: medium)",
    )
    classify.add_argument("--delay", type=float, default=0.0, help="seconds to wait before each fetch")
    classify.add_argument("--timeout", type=float, default=20.0, help="HTTP timeout in seconds")
    classify.add_argument("--keep-query", action="store_true", help="keep query strings on URLs")
    classify.add_argument("--ignore-robots", action="store_true", help="crawl paths robots.txt disallows")
    classify.add_argument(
        "--urls-file",
        type=Path,
        help="classify this list of URLs instead of discovering them "
        "(one per line, or a CSV export's first column) — use when a WAF blocks the crawler",
    )
    classify.add_argument("--save-pages", type=Path, help="write fetched page signals to JSON")
    classify.add_argument("--from-pages", type=Path, help="reclassify from a saved page JSON, no crawling")
    classify.add_argument(
        "--no-classify",
        action="store_true",
        help="crawl and write the CSV without calling the API (no API key needed)",
    )
    classify.set_defaults(func=cmd_classify)

    build_key = subparsers.add_parser(
        "build-key", help="re-ingest the reviewed CSV as the signed-off Channel Funnel Key YAML"
    )
    build_key.add_argument("--csv", type=Path, required=True, help="the reviewed CSV")
    build_key.add_argument(
        "--out", type=Path, default=Path("channel_funnel_key.yaml"), help="key YAML path"
    )
    build_key.add_argument("--domain", help="defaults to the host in the CSV's URLs")
    build_key.add_argument("--reviewer", default="", help="who signed this off")
    build_key.add_argument(
        "--min-pages", type=int, default=keyfile.DEFAULT_MIN_PAGES,
        help="minimum pages in a section before it earns a URL rule",
    )
    build_key.add_argument(
        "--purity", type=float, default=keyfile.DEFAULT_PURITY,
        help="share of a section that must agree before it earns a URL rule",
    )
    build_key.set_defaults(func=cmd_build_key)

    summary_cmd = subparsers.add_parser("summary", help="print the stage distribution for a CSV")
    summary_cmd.add_argument("--csv", type=Path, required=True)
    summary_cmd.add_argument("--threshold", type=float, default=summary.LOW_CONFIDENCE)
    summary_cmd.add_argument("--show", type=int, default=20, help="how many low-confidence rows to list")
    summary_cmd.set_defaults(func=cmd_summary)

    check = subparsers.add_parser(
        "check-key", help="say whether an Anthropic API key is configured, and where from"
    )
    check.add_argument(
        "--probe",
        action="store_true",
        help="also call the API to confirm the key is accepted (no tokens are spent)",
    )
    check.set_defaults(func=cmd_check_key)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    _configure_logging(args.verbose)

    env_path, loaded = credentials.load_env_file(args.env_file)
    args.env_file_used = str(env_path) if env_path else ""
    args.env_file_names = loaded
    if loaded:
        log.debug("loaded %s from %s", ", ".join(sorted(loaded)), env_path)
    elif args.env_file and env_path is None:
        log.error("--env-file %s does not exist", args.env_file)
        return 2

    try:
        return args.func(args)
    except StageDefinitionError as exc:
        log.error("%s", exc)
        return 2
    except KeyboardInterrupt:
        log.error("interrupted")
        return 130


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
