"""ClinchTalent career sites — server-rendered Rails pages at
`{org}/jobs/search/...` (e.g. careers.untsystem.edu).

Search pages render job cards (`article.job-search-results-card-col`) with
title/location/summary; full descriptions live on per-job pages whose
JSON-LD `JobPosting` block carries `description`, `datePosted`, and
`jobLocation`. `match()` is intentionally broad (`/jobs/search/` in path)
because Clinch boards live on each org's own domain — `fetch()` validates
the Clinch asset marker and raises if the page isn't a Clinch board.
"""

import json
import logging
import re
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx

from app.services.jobsources.base import MAX_PAGES, JobPosting, make_client
from app.services.jobsources.htmltext import html_to_text

log = logging.getLogger(__name__)

# Matches both `/jobs/search/...` search-page slugs and bare `/jobs/search`
# filter URLs (e.g. UNT adjunct faculty board).
_SEARCH_PATH_RE = re.compile(r"/jobs/search(?:/|$)", re.I)
_CLINCH_MARKER = "clinchtalent"
_HTML_ACCEPT = {"Accept": "text/html,application/xhtml+xml"}

_CARD_RE = re.compile(
    r'<article[^>]*class="[^"]*job-search-results-card-col[^"]*"[^>]*>(.*?)</article>',
    re.S,
)
_TITLE_RE = re.compile(
    r'<h3[^>]*card-title[^>]*>\s*<a\b[^>]*href="([^"]+)"[^>]*>(.*?)</a>',
    re.S,
)
_LOCATION_RE = re.compile(
    r'job-component-location.*?<span[^>]*>\s*(.*?)\s*</span>', re.S
)
_SUMMARY_RE = re.compile(r'job-search-results-summary[^>]*>(.*?)</p>', re.S)
_ANCHOR_RE = re.compile(r"<a\b[^>]*>", re.I)
_HREF_RE = re.compile(r'href="([^"]+)"', re.I)
_LD_JSON_RE = re.compile(
    r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', re.S
)


class ClinchTalentAdapter:
    name = "clinchtalent"

    def match(self, url: str) -> bool:
        parsed = urlparse(url)
        host = parsed.netloc.lower()
        if _CLINCH_MARKER in host:
            return True
        return bool(_SEARCH_PATH_RE.search(parsed.path))

    def fetch(
        self, careers_url: str, client: httpx.Client | None = None
    ) -> list[JobPosting]:
        owns = client is None
        client = client or make_client()
        try:
            postings: list[JobPosting] = []
            seen: set[str] = set()
            url = careers_url
            first = True
            for _ in range(MAX_PAGES):
                html = self._get_html(client, url)
                if first:
                    first = False
                    if _CLINCH_MARKER not in html.lower():
                        raise ValueError(
                            f"not a ClinchTalent career board: {careers_url}"
                        )
                for card in _CARD_RE.findall(html):
                    posting = self._to_posting(card, url)
                    if posting and posting.url not in seen:
                        seen.add(posting.url)
                        postings.append(posting)
                nxt = _next_page(html, url)
                if not nxt or nxt == url:
                    break
                url = nxt
            return postings
        finally:
            if owns:
                client.close()

    def describe(
        self,
        careers_url: str,
        posting: JobPosting,
        client: httpx.Client | None = None,
    ) -> str | None:
        """Full posting body from the job page's JSON-LD JobPosting."""
        owns = client is None
        client = client or make_client()
        try:
            html = self._get_html(client, posting.url)
        finally:
            if owns:
                client.close()
        return _json_ld_description(html)

    @staticmethod
    def _get_html(client: httpx.Client, url: str) -> str:
        response = client.get(url, headers=_HTML_ACCEPT)
        # AWS WAF serves a JS challenge (202 + x-amzn-waf-action) under
        # load — fail loudly rather than parsing the challenge page.
        if (
            getattr(response, "status_code", None) == 202
            or getattr(response, "headers", {}).get("x-amzn-waf-action")
            == "challenge"
        ):
            raise RuntimeError("career site presented a bot challenge (AWS WAF)")
        response.raise_for_status()
        return response.text

    @staticmethod
    def _to_posting(card_html: str, base_url: str) -> JobPosting | None:
        match = _TITLE_RE.search(card_html)
        if not match:
            return None
        url = urljoin(base_url, match.group(1))
        location = _LOCATION_RE.search(card_html)
        summary = _SUMMARY_RE.search(card_html)
        return JobPosting(
            external_id=url,
            title=html_to_text(match.group(2)) or "(untitled)",
            url=url,
            location=html_to_text(location.group(1)) if location else None,
            description=html_to_text(summary.group(1)) if summary else None,
        )


def _next_page(html: str, base_url: str) -> str | None:
    """Follow the pagination `rel="next"` anchor, if present."""
    for anchor in _ANCHOR_RE.finditer(html):
        tag = anchor.group(0)
        if 'rel="next"' not in tag and "rel='next'" not in tag:
            continue
        href = _HREF_RE.search(tag)
        if href:
            return urljoin(base_url, href.group(1))
    return None


def _json_ld_description(html: str) -> str | None:
    """Extract `description` from the page's JSON-LD JobPosting block."""
    for match in _LD_JSON_RE.finditer(html):
        try:
            data = json.loads(match.group(1))
        except json.JSONDecodeError:
            continue
        if not isinstance(data, dict):
            continue
        if data.get("@type") != "JobPosting":
            continue
        description = data.get("description")
        if isinstance(description, str) and description.strip():
            return html_to_text(description) or None
    return None


ADAPTER = ClinchTalentAdapter()
