# Sitemap funnel classifier

Roadmap item 1 of the Funnel Contribution Model: **crawl a site, draft a funnel
stage for every page with Claude, hand a human a spreadsheet to argue with, and
re-ingest their sign-off as the Channel Funnel Key YAML.**

No database, no dashboard, no connectors. The review CSV *is* the review UI.

```
domain ──► sitemap.xml (or nav crawl) ──► title + meta description
                                              │
                                    Claude (claude-opus-5)
                                              │
                                     review.csv  ◄── you override here
                                              │
                                   channel_funnel_key.yaml
```

## Install

```bash
pip install -r requirements.txt
export ANTHROPIC_API_KEY=sk-ant-...      # or copy .env.example to .env and edit it
```

Python 3.11+.

### The API key

The key is read from the environment and never stored by the tool. Three places
it can come from, in priority order:

1. a real environment variable — `ANTHROPIC_API_KEY` (or `ANTHROPIC_AUTH_TOKEN`
   if you front the API with a gateway);
2. a `.env` file in the working directory or the project root — `KEY=value` per
   line, loaded automatically at startup. `.env` is git-ignored; `.env.example`
   is the template. A real environment variable always wins over the file, so
   you can override `.env` for one run without editing it;
3. `--env-file path/to/other.env` for a key file kept somewhere else.

Confirm what the tool can see before spending a run on it:

```bash
python -m funnel check-key            # is a key configured, and where from
python -m funnel check-key --probe    # ...and does the API accept it
```

`check-key` prints a masked fragment (`sk-ant-api0…1234`), never the whole key,
and `--probe` lists models rather than sampling, so verifying costs no tokens.

`classify` runs the same check *before* it crawls, so a missing key costs you an
error message rather than 300 page fetches. The placeholder value from
`.env.example` counts as missing — it is named as such rather than sent to the
API. To crawl with no key at all, use `--no-classify`.

## 1. Classify

```bash
python -m funnel classify --domain example.com --out review.csv
```

What it does:

1. **Discovery** — reads `robots.txt` for `Sitemap:` lines, then tries
   `/sitemap.xml`, `/sitemap_index.xml`, `/wp-sitemap.xml` and friends; follows
   sitemap indexes and gzipped sitemaps. If nothing usable exists it **falls back
   to crawling nav links** breadth-first from the homepage (header/nav/footer
   links are queued first, so a truncated crawl still gets the important pages).
   Assets, off-site links and duplicates are dropped.
2. **Extraction** — fetches each page and pulls `<title>`, meta description
   (falling back to `og:`/`twitter:` tags) and the first `<h1>`.
3. **Classification** — batches pages to `claude-opus-5` with the stage
   definitions from `CLAUDE.md`, using structured outputs so every response is a
   validated stage, confidence and one-sentence reason. The definitions sit in a
   cached system prompt, so batches after the first are ~90% cheaper on input.
4. **Output** — `review.csv` plus a stage distribution printed to the terminal.

Useful flags:

| Flag | Why |
|---|---|
| `--limit 50` | classify only the first 50 URLs — cheap dry run on a big site |
| `--no-classify` | crawl and write the CSV with no API call at all (no key needed) |
| `--save-pages pages.json` / `--from-pages pages.json` | re-run classification without re-crawling |
| `--urls-file urls.txt` | skip discovery and classify a supplied URL list — the way past a WAF |
| `--max-pages`, `--max-depth`, `--delay`, `--ignore-robots` | crawl scope and politeness |
| `--effort high`, `--model`, `--batch-size`, `--workers` | classification quality/throughput |
| `--env-file secrets.env` | read the API key from a file other than `.env` (global flag) |

### When the site is behind a WAF

Cloudflare and friends answer automated clients with a JS challenge, so a site
can permit the classifier in `robots.txt` and still block it in practice. The
tool names this rather than reporting an empty site: it lists the challenged
requests and stops with a non-zero exit code. Two fixes:

1. **Allowlist the classifier** in the WAF — a rule matching its User-Agent,
   `funnel-classifier/0.1` — then re-run unchanged. Best result: full titles and
   meta descriptions.
2. **Supply the URLs** from the sitemap, Screaming Frog, GSC or the CMS:

   ```bash
   python -m funnel classify --urls-file urls.txt --out review.csv
   ```

   One URL per line, or a CSV export's first column (header rows and `#`
   comments are skipped). Pages that stay blocked are still classified — from
   the URL path alone, at confidence capped at 0.5, with `blocked by bot
   challenge` in `fetch_note`. A URL-only draft is thinner but still a usable
   starting point for review.

## 2. Review — the override step

Open `review.csv` in Sheets or Excel. Columns:

| Column | Meaning |
|---|---|
| `url`, `title`, `meta_description` | exactly what the classifier saw |
| `proposed_stage` | the model's draft — one of Discover, Research, Compare, Validate, Transact |
| `confidence` | 0.00–1.00, the model's own calibration. Sort ascending and start there |
| `reasoning` | one sentence of evidence, naming the runner-up stage when it was close |
| **`final_stage`** | **your override.** Blank = you accept the proposal |
| `reviewer_note` | why you overrode it; carried into the key as a comment |
| `fetch_note` | what the classifier could not see (missing title, HTTP 404, API failure) |

`final_stage` accepts any stage name (case-insensitive) or **`Exclude`** to drop a
URL from the key entirely — that is the right answer for logins, tag archives and
legal boilerplate.

Check the distribution any time without rebuilding:

```bash
python -m funnel summary --csv review.csv        # lists lowest-confidence rows too
```

## 3. Build the Channel Funnel Key

```bash
python -m funnel build-key --csv review.csv --reviewer "Your Name" \
                           --out channel_funnel_key.yaml
```

The CSV is validated before anything is written: unknown stage names, duplicate
URLs and rows with no stage at all are rejected with line numbers, so a
half-finished review cannot be signed off by accident.

The key contains URL pattern rules per stage, a per-page exception list, the
excluded paths, provenance (who signed it, from which CSV, how many overrides),
the stage distribution, and a channel job sheet scaffold to fill in by hand:

```yaml
default_stage: Research
url_rules:
- pattern: /blog/*
  stage: Discover
  pages: 42
page_exceptions:
- path: /blog/free-survey
  stage: Transact
  note: survey booking form is the primary action
excluded_paths:
- /login
channel_job_sheet:
- channel: google / cpc (non-brand)
  hired_for: Research
  judge_on: progression to Compare
```

Rules are **derived and then verified**: a section only earns a rule when at least
`--min-pages` (3) of its pages agree at `--purity` (0.8) or better, and every page
the rules would then get wrong is written out as an explicit exception. The key
therefore reproduces the signed-off CSV exactly — the tool says so on every run,
and a test asserts it.

Downstream code resolves a URL with one call:

```python
from funnel.keyfile import load_key, stage_for_url

key = load_key("channel_funnel_key.yaml")
stage_for_url("https://example.com/blog/what-is-epdm", key)   # "Discover"
stage_for_url("https://example.com/login", key)               # "" — excluded
```

Re-running `build-key` on an updated CSV regenerates the key; the CSV stays the
editable artefact.

## Stage definitions live in CLAUDE.md

`funnel/stages.py` parses the **Funnel stage definitions** section of `CLAUDE.md`
at runtime. Edit the prose there — add a client's vocabulary, sharpen the
Compare/Validate boundary — and the next run classifies against it. No code
change, and the definitions stay readable to a client.

## Design notes

- **The model drafts, the human signs.** Nothing reaches the key except through
  the CSV. The key records who signed it, and says `UNSIGNED` if you skipped
  `--reviewer`.
- **Honest confidence.** The prompt asks for calibrated confidence and explicitly
  discourages clustering at 0.9; utility pages and URL-only judgements are capped
  low. `fetch_note` records what could not be seen rather than smoothing over it.
- **Failures degrade, they don't abort.** A failed batch or an unreadable page
  becomes a blank `proposed_stage` with the reason in `fetch_note`, so one bad
  batch does not lose a 500-page crawl.

## Tests

```bash
python -m pytest tests -q      # 54 tests, no network and no API key required
```

The Claude call is covered with a stub client (schema shape, batching, prompt
caching, malformed JSON, missing entries, API failure). Everything else —
sitemap parsing, HTML extraction, CSV round-trip and override validation, rule
derivation and key verification, key discovery and masking — is tested directly.
