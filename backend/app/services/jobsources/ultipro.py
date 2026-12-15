"""UKG UltiPro / Recruiting job boards (`*.ultipro.com/{TENANT}/JobBoard/{id}/`).

The board SPA posts to `JobBoardView/LoadSearchResults` with an
`opportunitySearch` payload and returns every published opening in one
response (Title, RequisitionNumber, Locations, BriefDescription, PostedDate).
Full descriptions are not in the list payload — each posting links to
`OpportunityDetail?opportunityId={id}`, a server-rendered page embedding the
record as `new US.Opportunity.CandidateOpportunityDetail({...})` JSON, which
`describe()` extracts for the poller's detail fetch.
"""

import json
import logging
import re
from datetime import datetime
from typing import Any
from urllib.parse import urlparse, urlunparse

import httpx

from app.services.jobsources.base import MAX_PAGES, JobPosting, make_client
from app.services.jobsources.htmltext import html_to_text

log = logging.getLogger(__name__)

_PAGE_SIZE = 200
_HTML_ACCEPT = {"Accept": "text/html,application/xhtml+xml"}
_DETAIL_MARKER = "CandidateOpportunityDetail("
# Path segments that follow /JobBoard/ but are action routes, not board ids —
# the server 301s them to the real board-id URL, so they must not be treated
# as ids (e.g. /JobBoard/Search, /JobBoard/Opportunities).
RESERVED_BOARD_SEGMENTS = frozenset(
    {"opportunities", "search", "apply", "jobs", "jobboard"}
)


class UltiProAdapter:
    name = "ukg-ultipro"

    def match(self, url: str) -> bool:
        parsed = urlparse(url)
        host = parsed.netloc.lower()
        if host != "ultipro.com" and not host.endswith(".ultipro.com"):
            return False
        return "/jobboard" in parsed.path.lower()

    def fetch(
        self, careers_url: str, client: httpx.Client | None = None
    ) -> list[JobPosting]:
        owns = client is None
        client = client or make_client()
        try:
            base = self._board_base(client, careers_url)
            postings: list[JobPosting] = []
            seen: set[str] = set()
            total: int | None = None
            for page in range(MAX_PAGES):
                data = self._search(client, base, page * _PAGE_SIZE)
                total = data.get("totalCount")
                batch = data.get("opportunities") or []
                for opp in batch:
                    posting = _to_posting(opp, base)
                    if posting and posting.external_id not in seen:
                        seen.add(posting.external_id)
                        postings.append(posting)
                if not batch or (total is not None and len(postings) >= total):
                    break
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
        """Full description from the OpportunityDetail page's embedded JSON."""
        owns = client is None
        client = client or make_client()
        try:
            response = client.get(posting.url, headers=_HTML_ACCEPT)
            response.raise_for_status()
        finally:
            if owns:
                client.close()
        detail = _detail_json(response.text)
        if detail is None:
            return None
        text = html_to_text(detail.get("Description"))
        comp = _compensation_text(detail)
        if comp:
            text = f"{text}\n\n{comp}".strip()
        return text or None

    @staticmethod
    def _board_base(client: httpx.Client, careers_url: str) -> str:
        """`…/{tenant}/JobBoard/{boardId}` — resolves the board-id redirect."""
        base = _truncate_at_board_id(careers_url)
        if base is not None:
            return base
        # Bare /JobBoard/ 404s on some tenants; its action routes 301 to the
        # board-id URL, so probe them as redirect sources too.
        root = careers_url.rstrip("/")
        candidates = [careers_url] + [
            f"{root}/{action}" for action in ("Search", "Opportunities")
        ]
        for url in candidates:
            try:
                response = client.get(url, headers=_HTML_ACCEPT)
                response.raise_for_status()
            except httpx.HTTPError:
                continue
            final = str(getattr(response, "url", "") or url)
            base = _truncate_at_board_id(final)
            if base is not None:
                return base
        raise ValueError(f"could not resolve UltiPro job board id: {careers_url}")

    @staticmethod
    def _search(client: httpx.Client, base: str, skip: int) -> dict[str, Any]:
        url = f"{base}/JobBoardView/LoadSearchResults"
        payload = {
            "opportunitySearch": {
                "QueryString": "",
                "Filters": [],
                "Top": _PAGE_SIZE,
                "Skip": skip,
            }
        }
        response = client.post(
            url,
            json=payload,
            headers={"Content-Type": "application/json; charset=utf-8"},
        )
        response.raise_for_status()
        data = response.json()
        if not isinstance(data, dict) or "opportunities" not in data:
            raise ValueError(f"unexpected UltiPro search response from {url}")
        return data


def _truncate_at_board_id(url: str) -> str | None:
    """Keep scheme/host/path through `JobBoard/{id}`; None when no id segment."""
    parsed = urlparse(url)
    segs = [s for s in parsed.path.split("/") if s]
    lower = [s.lower() for s in segs]
    if "jobboard" not in lower:
        return None
    i = lower.index("jobboard")
    if i + 1 >= len(segs) or segs[i + 1].lower() in RESERVED_BOARD_SEGMENTS:
        return None  # bare /JobBoard/ or action route — needs redirect resolution
    keep = segs[: i + 2]
    return urlunparse(
        (parsed.scheme or "https", parsed.netloc, "/" + "/".join(keep), "", "", "")
    )


def _to_posting(opp: dict[str, Any], base: str) -> JobPosting | None:
    opp_id = opp.get("Id")
    title = opp.get("Title")
    if not opp_id or not title:
        return None
    return JobPosting(
        external_id=str(opp_id),
        title=str(title),
        url=f"{base}/OpportunityDetail?opportunityId={opp_id}",
        location=_location_text(opp.get("Locations")),
        description=html_to_text(opp.get("BriefDescription")) or None,
        posted_at=_parse_dt(opp.get("PostedDate")),
    )


def _location_text(locations: Any) -> str | None:
    """Join each location's display name/address; dedupe, '; '-separated."""
    if not isinstance(locations, list):
        return None
    parts: list[str] = []
    for loc in locations:
        if not isinstance(loc, dict):
            continue
        text = _one_location(loc)
        if text and text not in parts:
            parts.append(text)
    return "; ".join(parts) or None


def _one_location(loc: dict[str, Any]) -> str | None:
    addr = loc.get("Address") or {}
    if not isinstance(addr, dict):
        addr = {}
    state = addr.get("State")
    if isinstance(state, dict):
        state = state.get("Name") or state.get("Code")
    country = addr.get("Country")
    if isinstance(country, dict):
        country = country.get("Name")
    # Require City/State — name-only locations ("Remote") still carry a
    # Country in Address, which alone is not a useful location string.
    geo = [p for p in (addr.get("City"), state) if p]
    address_text = ", ".join(geo + ([country] if country else [])) if geo else ""
    name = loc.get("LocalizedName")
    # A real street address beats the site name ("Baylor Genetics" →
    # "Houston, Texas, United States"); name-only locations like "Remote"
    # fall through to LocalizedName.
    if loc.get("DisplayAddress") and address_text:
        return address_text
    if loc.get("DisplayName") and name:
        return str(name)
    if loc.get("DisplayAddress") and addr.get("Line1"):
        return str(addr["Line1"])
    desc = loc.get("LocalizedDescription")
    if loc.get("DisplayDescription") and desc:
        return str(desc)
    return str(name) if name else None


def _parse_dt(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _detail_json(html: str) -> dict[str, Any] | None:
    """Extract the `CandidateOpportunityDetail({...})` JSON from the page."""
    idx = html.find(_DETAIL_MARKER)
    if idx == -1:
        return None
    start = html.find("{", idx)
    if start == -1:
        return None
    depth = 0
    in_str = False
    esc = False
    for j in range(start, len(html)):
        c = html[j]
        if esc:
            esc = False
        elif c == "\\":
            esc = True
        elif c == '"':
            in_str = not in_str
        elif not in_str:
            if c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
                if depth == 0:
                    try:
                        data = json.loads(html[start : j + 1])
                    except json.JSONDecodeError:
                        return None
                    return data if isinstance(data, dict) else None
    return None


def _compensation_text(detail: dict[str, Any]) -> str | None:
    """'Compensation: $X–$Y USD/year' when the detail carries pay data."""
    currency = detail.get("CompensationCurrencyCode")
    pairs = [
        ("year", detail.get("CompensationAnnualMinimum"), detail.get("CompensationAnnualMaximum")),
        ("hour", detail.get("CompensationHourlyMinimum"), detail.get("CompensationHourlyMaximum")),
    ]
    for period, lo, hi in pairs:
        if lo is None and hi is None:
            continue
        lo_s = f"${lo:,.0f}" if isinstance(lo, (int, float)) else None
        hi_s = f"${hi:,.0f}" if isinstance(hi, (int, float)) else None
        span = (
            f"{lo_s}–{hi_s}"
            if lo_s and hi_s
            else (lo_s or hi_s or "")
        )
        suffix = f" {currency}/{period}" if currency else f"/{period}"
        return f"Compensation: {span}{suffix}".strip()
    return None


ADAPTER = UltiProAdapter()
