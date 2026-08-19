"""Find a site's pages: sitemap.xml first, nav crawl as the fallback."""

from __future__ import annotations

import gzip
import logging
import re
import xml.etree.ElementTree as ET
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urljoin, urlparse, urlunparse
from urllib.robotparser import RobotFileParser

import requests
from bs4 import BeautifulSoup

log = logging.getLogger(__name__)

USER_AGENT = "funnel-classifier/0.1 (+sitemap segmentation for funnel stage classification)"

COMMON_SITEMAP_PATHS = (
    "/sitemap.xml",
    "/sitemap_index.xml",
    "/sitemap-index.xml",
    "/sitemap.xml.gz",
    "/wp-sitemap.xml",
    "/sitemap/sitemap.xml",
    "/page-sitemap.xml",
)

# Assets and downloads are not pages; a funnel stage cannot be assigned to them.
NON_PAGE_SUFFIXES = (
    ".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".csv", ".txt",
    ".zip", ".gz", ".tar", ".rar", ".dmg", ".exe", ".pkg",
    ".jpg", ".jpeg", ".png", ".gif", ".svg", ".webp", ".avif", ".ico", ".bmp", ".tiff",
    ".mp3", ".mp4", ".m4a", ".mov", ".avi", ".webm", ".wav",
    ".css", ".js", ".json", ".xml", ".rss", ".atom", ".woff", ".woff2", ".ttf", ".eot",
)

TRACKING_PARAM_PREFIXES = ("utm_", "gclid", "fbclid", "msclkid", "mc_cid", "mc_eid", "_ga")

SITEMAP_NS = {"sm": "http://www.sitemaps.org/schemas/sitemap/0.9"}


@dataclass
class Discovery:
    """What discovery found, and how — the 'how' goes in the run summary."""

    base_url: str
    urls: list[str]
    method: str  # "sitemap" | "crawl" | "urls-file"
    sitemaps_seen: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    blocked: list[str] = field(default_factory=list)  # requests a WAF challenged


def build_session(timeout: float = 20.0) -> requests.Session:
    session = requests.Session()
    session.headers.update({"User-Agent": USER_AGENT, "Accept": "*/*"})
    session.request_timeout = timeout  # type: ignore[attr-defined]
    return session


def looks_like_bot_challenge(response: requests.Response) -> bool:
    """Is this a WAF interstitial rather than the page we asked for?

    Cloudflare, Akamai and friends answer automated clients with a JS challenge.
    Worth naming explicitly: it is a very different problem from a 404, and the
    fix is a WAF allowlist, not a different crawler setting.
    """
    if response.status_code not in (401, 403, 429, 503):
        return False
    headers = {key.lower(): value.lower() for key, value in response.headers.items()}
    if "cf-mitigated" in headers or "x-akamai-transformed" in headers:
        return True
    if "cloudflare" in headers.get("server", ""):
        return True
    body = response.text[:4000].lower() if "html" in headers.get("content-type", "") else ""
    markers = ("just a moment", "checking your browser", "enable javascript and cookies",
               "attention required", "access denied", "captcha")
    return any(marker in body for marker in markers)


def _get(
    session: requests.Session,
    url: str,
    timeout: float = 20.0,
    blocked: list[str] | None = None,
) -> requests.Response | None:
    try:
        response = session.get(url, timeout=timeout, allow_redirects=True)
    except requests.RequestException as exc:
        log.debug("GET %s failed: %s", url, exc)
        return None
    if response.status_code >= 400:
        log.debug("GET %s → HTTP %s", url, response.status_code)
        if blocked is not None and looks_like_bot_challenge(response):
            blocked.append(f"{url} → HTTP {response.status_code}")
        return None
    return response


def normalise_base_url(
    domain: str,
    session: requests.Session,
    timeout: float = 20.0,
    blocked: list[str] | None = None,
) -> str:
    """Turn 'example.com' into the URL the site actually answers on."""
    domain = domain.strip()
    if "://" in domain:
        candidates = [domain.rstrip("/")]
    else:
        bare = domain.strip("/")
        candidates = [f"https://{bare}", f"http://{bare}"]

    for candidate in candidates:
        response = _get(session, candidate, timeout=timeout, blocked=blocked)
        if response is not None:
            parsed = urlparse(response.url)
            return urlunparse((parsed.scheme, parsed.netloc, "", "", "", ""))
    # Nothing answered; keep the first candidate so the caller reports a clean error.
    return candidates[0]


def _host_key(url: str) -> str:
    host = urlparse(url).netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    return host.split(":")[0]


def same_site(url: str, base_url: str) -> bool:
    return _host_key(url) == _host_key(base_url)


def _strip_tracking(query: str) -> str:
    if not query:
        return ""
    kept = [
        part
        for part in query.split("&")
        if part and not any(part.lower().startswith(prefix) for prefix in TRACKING_PARAM_PREFIXES)
    ]
    return "&".join(kept)


def normalise_url(url: str, *, keep_query: bool = False) -> str:
    """Drop fragments and tracking params; normalise the trailing slash."""
    parsed = urlparse(url)
    query = _strip_tracking(parsed.query) if keep_query else ""
    path = parsed.path or "/"
    if len(path) > 1 and path.endswith("/"):
        path = path.rstrip("/")
    return urlunparse((parsed.scheme.lower(), parsed.netloc.lower(), path, "", query, ""))


def is_page_url(url: str) -> bool:
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        return False
    path = parsed.path.lower()
    return not path.endswith(NON_PAGE_SUFFIXES)


def sitemaps_from_robots(
    base_url: str,
    session: requests.Session,
    timeout: float = 20.0,
    blocked: list[str] | None = None,
) -> list[str]:
    response = _get(session, urljoin(base_url, "/robots.txt"), timeout=timeout, blocked=blocked)
    if response is None:
        return []
    found = []
    for line in response.text.splitlines():
        match = re.match(r"\s*sitemap\s*:\s*(\S+)", line, flags=re.IGNORECASE)
        if match:
            found.append(urljoin(base_url, match.group(1).strip()))
    return found


def _decode_sitemap(response: requests.Response) -> str:
    body = response.content
    if body[:2] == b"\x1f\x8b":  # gzip magic number
        try:
            body = gzip.decompress(body)
        except OSError:
            pass
    return body.decode("utf-8", errors="replace")


def parse_sitemap(text: str) -> tuple[list[str], list[str]]:
    """Return (page urls, nested sitemap urls) from one sitemap document."""
    try:
        root = ET.fromstring(text.strip())
    except ET.ParseError:
        return [], []

    tag = root.tag.split("}")[-1]
    locs = [
        element.text.strip()
        for element in root.iter()
        if element.tag.split("}")[-1] == "loc" and element.text and element.text.strip()
    ]
    if tag == "sitemapindex":
        return [], locs
    return locs, []


def collect_sitemap_urls(
    session: requests.Session,
    sitemap_urls: list[str],
    *,
    max_pages: int,
    max_sitemaps: int = 50,
    timeout: float = 20.0,
    blocked: list[str] | None = None,
) -> tuple[list[str], list[str]]:
    """Walk sitemaps (and sitemap indexes) breadth-first. Returns (urls, sitemaps seen)."""
    queue = deque(sitemap_urls)
    seen_sitemaps: set[str] = set()
    visited_order: list[str] = []
    urls: list[str] = []

    while queue and len(seen_sitemaps) < max_sitemaps and len(urls) < max_pages:
        sitemap_url = queue.popleft()
        if sitemap_url in seen_sitemaps:
            continue
        seen_sitemaps.add(sitemap_url)

        response = _get(session, sitemap_url, timeout=timeout, blocked=blocked)
        if response is None:
            continue
        visited_order.append(sitemap_url)

        page_urls, nested = parse_sitemap(_decode_sitemap(response))
        urls.extend(page_urls)
        queue.extend(nested)

    return urls, visited_order


def crawl_nav_links(
    session: requests.Session,
    base_url: str,
    *,
    max_pages: int,
    max_depth: int = 2,
    respect_robots: bool = True,
    timeout: float = 20.0,
    blocked: list[str] | None = None,
) -> list[str]:
    """Fallback discovery: breadth-first walk of internal links from the homepage.

    Navigation, header and footer links are queued ahead of body links, so a
    truncated crawl still returns the site's own idea of its important pages.
    """
    robots = RobotFileParser()
    if respect_robots:
        robots.set_url(urljoin(base_url, "/robots.txt"))
        try:
            robots.read()
        except Exception:  # noqa: BLE001 - an unreadable robots.txt must not stop discovery
            robots = RobotFileParser()
            robots.parse([])

    def allowed(url: str) -> bool:
        if not respect_robots:
            return True
        try:
            return robots.can_fetch(USER_AGENT, url)
        except Exception:  # noqa: BLE001
            return True

    start = normalise_url(base_url + "/")
    queue: deque[tuple[str, int]] = deque([(start, 0)])
    seen = {start}
    found: list[str] = []

    while queue and len(found) < max_pages:
        url, depth = queue.popleft()
        if not allowed(url):
            continue
        response = _get(session, url, timeout=timeout, blocked=blocked)
        if response is None or "html" not in response.headers.get("Content-Type", "").lower():
            continue
        found.append(url)
        if depth >= max_depth:
            continue

        soup = BeautifulSoup(response.text, "html.parser")
        priority: list[str] = []
        rest: list[str] = []
        for anchor in soup.find_all("a", href=True):
            href = anchor["href"].strip()
            if not href or href.startswith(("#", "mailto:", "tel:", "javascript:")):
                continue
            candidate = normalise_url(urljoin(url, href))
            if not is_page_url(candidate) or not same_site(candidate, base_url):
                continue
            in_chrome = anchor.find_parent(["nav", "header", "footer"]) is not None
            (priority if in_chrome else rest).append(candidate)

        for candidate in priority + rest:
            if candidate not in seen:
                seen.add(candidate)
                queue.append((candidate, depth + 1))

    return found


def read_urls_file(path: Path | str) -> list[str]:
    """Read a newline-delimited URL list. Blank lines and # comments are ignored.

    Accepts a bare CSV first column too, so a Screaming Frog or GSC export can be
    handed over unedited.
    """
    lines = Path(path).read_text(encoding="utf-8-sig").splitlines()
    urls = []
    for line in lines:
        candidate = line.split(",")[0].strip().strip('"')
        if not candidate or candidate.startswith("#"):
            continue
        if candidate.lower() in ("url", "address"):  # export header row
            continue
        if "://" in candidate:
            urls.append(candidate)
    return urls


def discover(
    domain: str,
    *,
    session: requests.Session | None = None,
    max_pages: int = 500,
    max_depth: int = 2,
    respect_robots: bool = True,
    keep_query: bool = False,
    timeout: float = 20.0,
    urls_file: Path | str | None = None,
) -> Discovery:
    """Discover a site's page URLs: sitemap.xml first, nav crawl if that fails.

    `urls_file` skips discovery entirely and uses a supplied list — the way in
    when a WAF blocks the crawler but the client can export their URLs.
    """
    session = session or build_session(timeout)
    blocked: list[str] = []
    base_url = normalise_base_url(domain, session, timeout=timeout, blocked=blocked)
    notes: list[str] = []
    sitemaps_seen: list[str] = []

    if urls_file:
        raw_urls = read_urls_file(urls_file)
        method = "urls-file"
        notes.append(f"{len(raw_urls)} URL(s) read from {urls_file} — no discovery crawl")
    else:
        sitemap_candidates = sitemaps_from_robots(base_url, session, timeout=timeout, blocked=blocked)
        if sitemap_candidates:
            notes.append(f"robots.txt advertised {len(sitemap_candidates)} sitemap(s)")
        sitemap_candidates += [urljoin(base_url, path) for path in COMMON_SITEMAP_PATHS]

        raw_urls, sitemaps_seen = collect_sitemap_urls(
            session, sitemap_candidates, max_pages=max_pages * 4, timeout=timeout, blocked=blocked
        )
        method = "sitemap"
        if not raw_urls:
            notes.append("no usable sitemap found — fell back to crawling nav links")
            method = "crawl"
            raw_urls = crawl_nav_links(
                session,
                base_url,
                max_pages=max_pages,
                max_depth=max_depth,
                respect_robots=respect_robots,
                timeout=timeout,
                blocked=blocked,
            )

    if blocked:
        notes.append(
            f"{len(blocked)} request(s) answered with a bot challenge — the site's WAF is "
            "blocking automated requests"
        )

    urls: list[str] = []
    seen: set[str] = set()
    skipped_offsite = 0
    skipped_assets = 0
    for raw in raw_urls:
        candidate = normalise_url(raw, keep_query=keep_query)
        if not is_page_url(candidate):
            skipped_assets += 1
            continue
        if not same_site(candidate, base_url):
            skipped_offsite += 1
            continue
        if candidate in seen:
            continue
        seen.add(candidate)
        urls.append(candidate)

    if skipped_assets:
        notes.append(f"skipped {skipped_assets} non-page URL(s) (assets/downloads)")
    if skipped_offsite:
        notes.append(f"skipped {skipped_offsite} off-site URL(s)")

    truncated = len(urls) > max_pages
    if truncated:
        notes.append(f"truncated to --max-pages={max_pages} of {len(urls)} discovered URLs")
        urls = urls[:max_pages]

    return Discovery(
        base_url=base_url,
        urls=urls,
        method=method,
        sitemaps_seen=sitemaps_seen,
        notes=notes,
        blocked=blocked,
    )
