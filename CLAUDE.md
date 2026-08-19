# Funnel Contribution Model — project context

This repo is the build for the Funnel Contribution Model. Only the **sitemap
classifier** exists so far (roadmap item 1). No database, no dashboard, no
connectors.

---

## Product on a Page & Build Plan v0.1

### What it is

A site-centric measurement tool plus baked-in consultancy. The client's sitemap
is segmented into funnel stages; every channel is assigned a stage-specific job
and judged on observed on-site progression against a baseline; everything rolls
into one north-star throughput metric. The software computes; the retainer
interprets.

**Positioning in one line:** "Stop asking Meta and GA4 to agree. Judge every
channel on the job it was hired to do, measured on your own site."

**Business model:** setup fee (sitemap segmentation + channel job sheet — the
Channel Funnel Key engagement) + monthly retainer (the judgment report). The
software is the delivery mechanism, not the product.

### Data architecture — the three-tier ladder

The model degrades gracefully. s2s is the ceiling, not the floor.

- **Tier 1 — "Connect and go"** (every SME, day one). GA4 Data API, Google Ads
  API, Meta Marketing API, GSC API. OAuth only, no on-site code. Session-scoped:
  multi-session journeys invisible. Honest label in every report: "session-level
  model."
- **Tier 2 — BigQuery export** (free on standard GA4). Event-level data,
  `user_pseudo_id` → cross-session progression for consented users, path
  analysis, stronger baselines.
- **Tier 3 — s2s first-party ID** (premium; the only tier touching the client's
  site). ITP/ad-blocker-resilient ID, full cross-session journeys, call tracking
  and form fills stitched to the same ID.

Ad platform APIs supply spend, clicks, impressions (denominators) and nothing
about post-landing behaviour. GA4 supplies the behaviour. The combination is the
minimum viable spine.

### System architecture

```
[Connectors]           [Store]        [Engine]                 [Output]
GA4 Data API ─┐                       stage progression        monthly judgment
BigQuery      ├──► Postgres ──► ETL ──► baselines & deltas ──► report (HTML/PDF)
Google Ads    │    (per client)       north-star throughput    + dashboard (later)
Meta Ads      │                       capture-asset tracking
GSC (halo)   ─┘                       halo panel
```

- **Backend:** Python. One repo, one connector module per source, nightly cron ETL.
- **Channel Funnel Key as config:** per-client YAML — URL pattern rules per stage
  + per-page exception list + channel job sheet. This file IS the consultancy
  artefact.
- **AI-assisted onboarding:** crawl sitemap → LLM drafts per-page intent
  classification (title + content signals) → human review/override screen →
  signed-off config. Machine-assisted, judgment-signed.
- **Hosting:** any small VPS / Railway / Fly.io. Postgres. Nothing exotic.

### Deliberately avoid

Creative-level analytics; real-time dashboards; platform data passback; claiming
per-user deterministic attribution.

### Roadmap position of this repo

Short term item 1: *"Sitemap classifier: crawl + LLM draft + review UI (can be a
spreadsheet at first)."* That is what is built here — the spreadsheet is the
review UI, and the signed-off output is the Channel Funnel Key YAML.

---

## Funnel stage definitions

**These five definitions are the classifier's source of truth.** `funnel/stages.py`
parses this section at runtime, so editing the prose below changes how pages are
classified — no code change needed. Keep the `### <Stage> — <one-line summary>`
heading shape and the `**Typical pages:**` / `**Not this stage:**` lines intact.

Classify a page by **the job the page does for a visitor who lands on it**, not by
where it sits in the site's navigation and not by how much traffic it gets. One
page, one stage: pick the dominant intent it serves.

### Discover — the visitor does not yet know you, or has not yet named their problem

The page's job is to create or catch attention and put a name to a need. The
visitor arrives with a question about the world, not about you. Success here is
awareness and a first meaningful on-site step, not a lead.

**Typical pages:** editorial and thought-leadership blog posts, news, opinion,
industry commentary, glossary and "what is X" explainers, trend reports, general
guides aimed at a problem rather than a solution, brand campaign landing pages,
the homepage when it is primarily a brand shop window.

**Not this stage:** anything that presumes the visitor already knows what kind of
solution they want — that is Research.

### Research — the visitor has named the problem and is learning how it gets solved

The page's job is to explain a category of solution and the site's approach to
it, in enough depth to be shortlisted. The visitor is comparing approaches, not
yet vendors.

**Typical pages:** service pages, solution pages, product category and collection
listings, sector or use-case pages, "how it works" pages, in-depth how-to and
implementation guides, resource hubs, whitepaper and webinar landing pages,
capture assets that trade depth for an email address.

**Not this stage:** pages that set this site's offer against a named alternative
— that is Compare.

### Compare — the visitor is choosing between options, including yours

The page's job is to make the specific offer legible and defensible against
alternatives: what exactly you get, at what price, versus what else.

**Typical pages:** pricing and plans, individual product detail pages, package
and tier breakdowns, feature and spec comparison tables, "X vs Y" pages,
"alternatives to X" pages, service-level or scope-of-work detail, configurators
and quote calculators that do not submit.

**Not this stage:** proof that the site can be trusted to deliver — that is
Validate.

### Validate — the visitor is leaning towards you and is de-risking the decision

The page's job is to remove the last objections: can they deliver, are they
credible, what happens if it goes wrong. The visitor has largely decided *what*;
they are confirming *whom*.

**Typical pages:** case studies, client results, testimonials and reviews,
accreditations and certifications, about/team/leadership, careers-as-credibility
pages where they are clearly sales-facing, FAQs, delivery, returns, warranty,
guarantee, security, compliance and privacy-as-assurance pages, sample reports,
process and onboarding explainers.

**Not this stage:** the conversion action itself — that is Transact.

### Transact — the visitor is acting, or completing the act

The page's job is to take the conversion or its immediate mechanics. This is the
stage every channel is ultimately measured against, so keep it tight: a page
belongs here only if the primary action on it *is* the conversion.

**Typical pages:** contact, enquiry, quote request, book a demo, book a call,
booking and appointment flows, cart, basket, checkout, payment, signup and
registration, application forms, free-trial start, download-the-app pages, thank
you and confirmation pages.

**Not this stage:** a page that merely carries a contact CTA in the header —
almost every page does. Judge by the page's own primary action.

### Handling non-funnel pages

Some URLs do no funnel job at all: login and account screens, admin paths,
sitemaps, tag and pagination archives, legal boilerplate that serves no assurance
purpose, job adverts. The classifier still assigns one of the five stages (with
low confidence, and reasoning that says so), because the reviewer — not the model
— decides what leaves the model. Set `final_stage` to `Exclude` in the review CSV
to drop a URL from the signed-off Channel Funnel Key.

---

## Conventions

- Python 3.11+. Standard library first; `requests`, `beautifulsoup4`, `pyyaml`,
  `anthropic` are the only runtime dependencies.
- Claude model: `claude-opus-5`, called through the official `anthropic` SDK with
  structured outputs. Never hardcode an API key; read `ANTHROPIC_API_KEY`.
- Honest-confidence voice applies to the code's own output too: label what the
  classifier could not see (empty titles, missing meta descriptions, low
  confidence) rather than smoothing it over.
- The reviewer's judgment is the artefact. Nothing reaches the Channel Funnel Key
  without passing through the review CSV.
