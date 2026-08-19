"""Fetch each discovered URL and extract the signals the classifier reads."""

from __future__ import annotations

import json
import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from pathlib import Path

import requests
from bs4 import BeautifulSoup

from .discovery import build_session, looks_like_bot_challenge

log = logging.getLogger(__name__)

WHITESPACE = re.compile(r"\s+")


@dataclass
class Page:
    url: str
    title: str = ""
    meta_description: str = ""
    h1: str = ""
    status: int | None = None
    error: str = ""

    @property
    def has_signals(self) -> bool:
        return bool(self.title or self.meta_description or self.h1)

    def missing_signals(self) -> list[str]:
        missing = []
        if not self.title:
            missing.append("title")
        if not self.meta_description:
            missing.append("meta description")
        return missing


def _clean(text: str | None) -> str:
    if not text:
        return ""
    return WHITESPACE.sub(" ", text).strip()


def extract_page(url: str, html: str, status: int | None = None) -> Page:
    """Pull title, meta description and h1 out of a page's HTML."""
    soup = BeautifulSoup(html, "html.parser")

    title = _clean(soup.title.string if soup.title and soup.title.string else "")
    if not title:
        og_title = soup.find("meta", attrs={"property": "og:title"})
        title = _clean(og_title.get("content") if og_title else "")

    description = ""
    for finder in (
        {"name": "description"},
        {"property": "og:description"},
        {"name": "twitter:description"},
    ):
        tag = soup.find("meta", attrs=finder)
        description = _clean(tag.get("content") if tag else "")
        if description:
            break

    h1_tag = soup.find("h1")
    h1 = _clean(h1_tag.get_text(" ") if h1_tag else "")

    return Page(url=url, title=title, meta_description=description, h1=h1, status=status)


def fetch_page(session: requests.Session, url: str, *, timeout: float = 20.0, delay: float = 0.0) -> Page:
    if delay:
        time.sleep(delay)
    try:
        response = session.get(url, timeout=timeout, allow_redirects=True)
    except requests.RequestException as exc:
        return Page(url=url, error=f"request failed: {exc.__class__.__name__}")

    if response.status_code >= 400:
        if looks_like_bot_challenge(response):
            return Page(
                url=url,
                status=response.status_code,
                error=f"blocked by bot challenge (HTTP {response.status_code})",
            )
        return Page(url=url, status=response.status_code, error=f"HTTP {response.status_code}")
    if "html" not in response.headers.get("Content-Type", "").lower():
        return Page(url=url, status=response.status_code, error="not an HTML page")

    return extract_page(url, response.text, status=response.status_code)


def fetch_pages(
    urls: list[str],
    *,
    session: requests.Session | None = None,
    workers: int = 8,
    timeout: float = 20.0,
    delay: float = 0.0,
    progress: bool = True,
) -> list[Page]:
    """Fetch pages concurrently, preserving input order."""
    session = session or build_session(timeout)
    done = 0
    total = len(urls)

    def worker(url: str) -> Page:
        nonlocal done
        page = fetch_page(session, url, timeout=timeout, delay=delay)
        done += 1
        if progress and (done % 25 == 0 or done == total):
            log.info("fetched %s/%s pages", done, total)
        return page

    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        return list(pool.map(worker, urls))


def save_pages(pages: list[Page], path: Path) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps([asdict(page) for page in pages], indent=2, ensure_ascii=False),
        encoding="utf-8",
    )


def load_pages(path: Path) -> list[Page]:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    fields = {"url", "title", "meta_description", "h1", "status", "error"}
    return [Page(**{key: value for key, value in item.items() if key in fields}) for item in raw]
