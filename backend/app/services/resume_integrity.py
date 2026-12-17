"""Deterministic structural-preservation checks for tailored resumes.

Verifies that a tailored resume retains every structural metadata element
present in the source resume:
- Header: name, emails, phones, profile/portfolio links, location
- Every dated entry (experience, community, education): job/role/degree
  title, company/organization/institution, date range(s), and location(s)

Pure, deterministic, and independent of any specific person, company, or
institution names — detects and compares elements strictly by structure.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

# ─── Normalization & structural patterns ─────────────────────────────

_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", re.IGNORECASE)
_PHONE_RE = re.compile(
    r"(?:\+?1[\s.-]?)?\(?\d{3}\)?[\s.-]\d{3}[\s.-]\d{4}"
)
_MD_LINK_RE = re.compile(r"\[([^\]]*)\]\(([^)\s]+)\)")
_URL_OR_DOMAIN_RE = re.compile(
    r"(?:https?://|www\.)[^\s|•·,)>]+"
    r"|\b[\w-]+(?:\.[\w-]+)*\.[a-z]{2,10}/[^\s|•·,)>]+",
    re.IGNORECASE,
)

_MONTH_MAP = {
    "jan": "jan", "january": "jan",
    "feb": "feb", "february": "feb",
    "mar": "mar", "march": "mar",
    "apr": "apr", "april": "apr",
    "may": "may",
    "jun": "jun", "june": "jun",
    "jul": "jul", "july": "jul",
    "aug": "aug", "august": "aug",
    "sep": "sep", "sept": "sep", "september": "sep",
    "oct": "oct", "october": "oct",
    "nov": "nov", "november": "nov",
    "dec": "dec", "december": "dec",
}
_MONTH_PAT = (
    r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|"
    r"Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|"
    r"Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\.?"
)
_DASH_PAT = r"\s*(?:[–—-]|to)\s*"
_DATE_RANGE_RE = re.compile(
    rf"(?P<sm>{_MONTH_PAT})?\s*(?P<sy>(?:19|20)\d{{2}})"
    rf"{_DASH_PAT}"
    rf"(?:(?P<pres>present|current)|(?:(?P<em>{_MONTH_PAT})?\s*(?P<ey>(?:19|20)\d{{2}})))",
    re.IGNORECASE,
)

_CITY_STATE_RE = re.compile(
    r"\b[A-Z][A-Za-z.'-]+(?:\s+[A-Z][A-Za-z.'-]+){0,2},\s*[A-Z]{2}\b"
)
_METRO_LOC_RE = re.compile(
    r"\b[A-Z][A-Za-z-]+(?:\s+[A-Z][A-Za-z-]+){0,3}\s+"
    r"(?:Metroplex|Metro(?:politan)?\s+Area|Area)\b"
)

_SEP_SPLIT_RE = re.compile(r"\s*(?:[•|·]|—)\s*")
_BULLET_PREFIX_RE = re.compile(r"^\s*(?:[-*•·▪◦]|\d+[.)])\s+")
_ALL_CAPS_SECTION_RE = re.compile(r"^[A-Z][A-Z0-9 &/'-]{2,47}$")
_KNOWN_SECTION_RE = re.compile(
    r"^(?:professional\s+summary|summary|profile|objective|"
    r"professional\s+experience|work\s+experience|experience|"
    r"community(?:\s*&\s*(?:public\s+)?(?:service|leadership))?|"
    r"education|skills|technical\s+skills|publications(?:\s*&\s*presentations)?)\b",
    re.IGNORECASE,
)
_MD_HR_RE = re.compile(r"^ {0,3}([-*_])(\s*\1){2,}\s*$")


# ─── Data models ─────────────────────────────────────────────────────


@dataclass(frozen=True)
class DateSpan:
    start_month: str | None
    start_year: int
    end_month: str | None
    end_year: int | None
    is_present: bool
    raw: str

    def canonical(self) -> tuple:
        return (
            self.start_month,
            self.start_year,
            self.end_month,
            self.end_year,
            self.is_present,
        )


@dataclass
class HeaderElements:
    name: str = ""
    tagline: str = ""
    emails: list[str] = field(default_factory=list)
    phones: list[str] = field(default_factory=list)
    links: list[str] = field(default_factory=list)
    locations: list[str] = field(default_factory=list)


@dataclass
class EntryRecord:
    title: str
    orgs: list[str]
    dates: list[DateSpan]
    locations: list[str]
    raw_line: str


@dataclass(frozen=True)
class MissingElement:
    scope: str  # "header" | "entry"
    entry: str  # e.g. "header" or entry title/line label
    field: str  # "name"|"email"|"phone"|"link"|"location"|"title"|"company"|"dates"
    expected: str

    def as_dict(self) -> dict[str, str]:
        return {
            "scope": self.scope,
            "entry": self.entry,
            "field": self.field,
            "expected": self.expected,
        }


@dataclass
class IntegrityReport:
    missing: list[MissingElement] = field(default_factory=list)
    source_entries: int = 0
    matched_entries: int = 0

    @property
    def ok(self) -> bool:
        return len(self.missing) == 0

    def as_dict(self) -> dict:
        return {
            "ok": self.ok,
            "source_entries": self.source_entries,
            "matched_entries": self.matched_entries,
            "missing_count": len(self.missing),
            "missing": [m.as_dict() for m in self.missing],
        }

    def summary(self) -> str:
        if self.ok:
            return "All structural header and entry elements preserved."
        lines = []
        for m in self.missing:
            prefix = "Header" if m.scope == "header" else f"Entry '{m.entry}'"
            lines.append(f"- {prefix} is missing {m.field}: {m.expected}")
        return "\n".join(lines)


# ─── Helpers ─────────────────────────────────────────────────────────


def _strip_md(line: str) -> str:
    """Strip Markdown heading/emphasis/link syntax while preserving text."""
    s = line.strip()
    s = re.sub(r"^#{1,6}\s+", "", s)
    s = _MD_LINK_RE.sub(r"\1", s)
    s = s.replace("**", "").replace("__", "").replace("`", "")
    s = re.sub(r"\*([^*\n]+?)\*", r"\1", s)
    return " ".join(s.split())


def _norm_tokens(text: str) -> set[str]:
    """Alphanumeric word tokens with abbreviation dots collapsed
    (e.g. 'Ph.D.' and 'PhD' both normalize to 'phd')."""
    collapsed = re.sub(r"(?<=[A-Za-z])\.(?=[A-Za-z])", "", text)
    collapsed = collapsed.replace(".", "")
    return {
        tok
        for tok in re.findall(r"[a-z0-9]+", collapsed.lower())
        if len(tok) >= 2 or tok.isdigit()
    }


def _norm_phone(phone: str) -> str:
    digits = re.sub(r"\D", "", phone)
    return digits[-10:] if len(digits) > 10 and digits.startswith("1") else digits


def _norm_link(url: str) -> str:
    u = url.strip().rstrip(".,;)>")
    u = re.sub(r"^https?://", "", u, flags=re.IGNORECASE)
    u = re.sub(r"^www\.", "", u, flags=re.IGNORECASE)
    return u.rstrip("/").lower()


def _extract_links(text: str) -> list[str]:
    found: list[str] = []
    seen: set[str] = set()
    # Capture both markdown link targets and bare domain/URL tokens.
    candidates: list[str] = []
    for label, target in _MD_LINK_RE.findall(text):
        if target.lower().startswith(("http://", "https://")):
            candidates.append(target)
        candidates.extend(_URL_OR_DOMAIN_RE.findall(label))
    cleaned = _MD_LINK_RE.sub(r"\1", text)
    # Remove emails before scanning bare domains so 'user@domain.com' isn't
    # misread as a web URL.
    cleaned = _EMAIL_RE.sub(" ", cleaned)
    candidates.extend(_URL_OR_DOMAIN_RE.findall(cleaned))
    for raw in candidates:
        if "@" in raw:
            continue
        norm = _norm_link(raw)
        if norm and norm not in seen:
            seen.add(norm)
            found.append(norm)
    return found


def _extract_locations(text: str) -> list[str]:
    found: list[str] = []
    seen: set[str] = set()
    for pat in (_CITY_STATE_RE, _METRO_LOC_RE):
        for m in pat.finditer(text):
            val = " ".join(m.group(0).split())
            key = val.lower()
            if key not in seen:
                seen.add(key)
                found.append(val)
    return found


def _parse_month(token: str | None) -> str | None:
    if not token:
        return None
    return _MONTH_MAP.get(token.rstrip(".").lower())


def _extract_dates(text: str) -> list[DateSpan]:
    spans: list[DateSpan] = []
    for m in _DATE_RANGE_RE.finditer(text):
        is_pres = bool(m.group("pres"))
        spans.append(
            DateSpan(
                start_month=_parse_month(m.group("sm")),
                start_year=int(m.group("sy")),
                end_month=None if is_pres else _parse_month(m.group("em")),
                end_year=None if is_pres else int(m.group("ey")),
                is_present=is_pres,
                raw=m.group(0).strip(),
            )
        )
    return spans


def _is_section_line(raw_line: str) -> bool:
    s = raw_line.strip()
    if not s:
        return False
    if re.match(r"^#{2,6}\s+", s):
        return True
    if _MD_HR_RE.match(raw_line):
        return True
    plain = _strip_md(s)
    if _KNOWN_SECTION_RE.match(plain) and len(plain) <= 48 and "•" not in plain and "|" not in plain:
        return True
    if (
        len(plain) <= 48
        and len(plain.split()) <= 6
        and not any(ch in plain for ch in (",", "|", "•", ".", ":", ";"))
        and len([c for c in plain if c.isalpha()]) >= 4
        and bool(_ALL_CAPS_SECTION_RE.match(plain))
    ):
        return True
    return False


def _header_end_index(lines: list[str]) -> int:
    for i, line in enumerate(lines):
        if i > 0 and _is_section_line(line):
            return i
    return min(len(lines), 6)


# ─── Extractors ──────────────────────────────────────────────────────


def extract_header_elements(text: str) -> HeaderElements:
    """Extract structural header elements (name, emails, phones, links,
    locations) from lines preceding the first section heading."""
    lines = text.splitlines()
    end = _header_end_index(lines)
    header_lines = [l for l in lines[:end] if l.strip()]
    if not header_lines:
        return HeaderElements()

    first_plain = _strip_md(header_lines[0])
    # Only treat line 0 as a candidate name when the source looks like an
    # actual multi-line resume header (proper/uppercase words, <= 6 words).
    name = (
        first_plain
        if len(lines) >= 2
        and 1 <= len(first_plain.split()) <= 6
        and any(c.isupper() for c in first_plain)
        and not _EMAIL_RE.search(first_plain)
        and not _PHONE_RE.search(first_plain)
        else ""
    )
    joined = "\n".join(header_lines)
    emails = list(dict.fromkeys(e.lower() for e in _EMAIL_RE.findall(joined)))
    phones = list(dict.fromkeys(p.strip() for p in _PHONE_RE.findall(joined)))
    links = _extract_links(joined)
    # Extract locations from header lines after the name.
    loc_text = "\n".join(_strip_md(l) for l in header_lines[1:])
    locations = _extract_locations(loc_text)
    # Tagline: a concise non-contact, non-link, non-location headline
    # line in the header (e.g. 'Role A | Role B | Role C'). Fair game
    # for tailoring, so we verify presence rather than verbatim text.
    tagline = ""
    for raw_line in header_lines[1:]:
        p = _strip_md(raw_line)
        if not p or len(p) > 120:
            continue
        if (
            _EMAIL_RE.search(p)
            or _PHONE_RE.search(p)
            or _extract_links(raw_line)
            or _is_location_segment(p)
            or (p.endswith(".") and len(p) > 60)
        ):
            continue
        tagline = p
        break
    return HeaderElements(
        name=name,
        tagline=tagline,
        emails=emails,
        phones=phones,
        links=links,
        locations=locations,
    )


def _is_location_segment(seg: str) -> bool:
    s = seg.strip()
    if not s:
        return False
    return bool(_CITY_STATE_RE.fullmatch(s) or _METRO_LOC_RE.fullmatch(s))


def extract_entry_elements(text: str) -> list[EntryRecord]:
    """Extract every dated resume entry (job, sub-role, community role,
    education degree) along with its title, company/org, dates, and
    locations."""
    lines = text.splitlines()
    start = _header_end_index(lines)
    entries: list[EntryRecord] = []

    for i in range(start, len(lines)):
        raw = lines[i].strip()
        if not raw or _is_section_line(lines[i]):
            continue
        # Strip leading bullet marker in case an entry (e.g. Education)
        # was formatted as a bullet list.
        is_bullet = bool(_BULLET_PREFIX_RE.match(raw))
        unbulleted = _BULLET_PREFIX_RE.sub("", raw) if is_bullet else raw
        plain = _strip_md(unbulleted)
        # Find date ranges; for long bullet lines (where an LLM merged
        # '**Role (Org | Dates):** description' onto one line), only inspect
        # the leading metadata prefix before the colon.
        first_date = _DATE_RANGE_RE.search(plain)
        if not first_date:
            continue
        if len(plain) > 165:
            # Ignore narrative sentences that only mention a date deep in prose.
            if first_date.start() > 120:
                continue
            colon_idx = plain.find(":", first_date.end())
            if colon_idx != -1:
                plain = plain[:colon_idx].strip()
            else:
                continue
        elif is_bullet and not any(sep in plain for sep in ("•", "|", "—", "(")):
            continue
        dates = _extract_dates(plain)
        if not dates:
            continue

        # Mask date ranges before splitting on em-dash/bullet/pipe so
        # em-dash date ranges like 'August 2018 — May 2022' are never
        # torn apart by _SEP_SPLIT_RE.
        masked = _DATE_RANGE_RE.sub(" • ", plain)
        # Normalize parenthesized inline metadata like 'Role (Org | Dates)'
        # into separator-delimited segments so title/org/date split cleanly.
        norm_for_split = re.sub(r"\s*\(([^)]+)\)\s*", r" • \1 • ", masked)
        segs = [s.strip(" ,;:") for s in _SEP_SPLIT_RE.split(norm_for_split) if s.strip(" ,;:")]
        locations: list[str] = []
        non_meta: list[str] = []
        for seg in segs:
            if _is_location_segment(seg):
                locations.append(seg)
                continue
            # Catch locations appended with a comma inside an org segment
            # (e.g. 'Oakwood Estates HOA, Flower Mound, TX').
            embedded_locs = _extract_locations(seg)
            if embedded_locs:
                locations.extend(embedded_locs)
                rem = seg
                for loc in embedded_locs:
                    rem = rem.replace(loc, "")
                rem = rem.strip(" ,;-–—|•")
                if rem:
                    non_meta.append(rem)
            else:
                non_meta.append(seg)

        # Deduplicate locations preserving order.
        locations = list(dict.fromkeys(locations))

        if len(non_meta) >= 2:
            title = non_meta[0]
            orgs = non_meta[1:]
        else:
            # Standalone meta line ('Org • Dates • City') — pair with the
            # immediately preceding non-empty, non-bullet, non-heading line.
            title = ""
            for prev_i in range(i - 1, max(start - 1, i - 4), -1):
                prev_raw = lines[prev_i].strip()
                if not prev_raw:
                    continue
                if _is_section_line(lines[prev_i]) or _BULLET_PREFIX_RE.match(prev_raw):
                    break
                prev_plain = _strip_md(prev_raw)
                if prev_plain and not _extract_dates(prev_plain) and len(prev_plain) <= 120:
                    title = prev_plain
                break
            orgs = non_meta

        entries.append(
            EntryRecord(
                title=title,
                orgs=orgs,
                dates=dates,
                locations=locations,
                raw_line=plain,
            )
        )
    return entries


# ─── Preservation validator ──────────────────────────────────────────


def _token_recall(expected: str, haystack_tokens: set[str]) -> float:
    exp_tokens = _norm_tokens(expected)
    if not exp_tokens:
        return 1.0
    return len(exp_tokens & haystack_tokens) / len(exp_tokens)


def _entry_haystack(entry: EntryRecord) -> str:
    parts = [entry.title, *entry.orgs, *entry.locations, entry.raw_line]
    return " ".join(p for p in parts if p)


def _match_entry(
    src: EntryRecord,
    candidates: list[EntryRecord],
    used: set[int],
) -> tuple[int | None, float]:
    src_dates = {d.canonical() for d in src.dates}
    best_i: int | None = None
    best_score = 0.0
    for idx, cand in enumerate(candidates):
        if idx in used:
            continue
        cand_dates = {d.canonical() for d in cand.dates}
        cand_tokens = _norm_tokens(_entry_haystack(cand))
        score = 0.0
        if src_dates and (src_dates & cand_dates):
            score += 3.0
        if src.title:
            score += 2.0 * _token_recall(src.title, cand_tokens)
        if src.orgs:
            org_rec = sum(_token_recall(o, cand_tokens) for o in src.orgs) / len(src.orgs)
            score += 2.0 * org_rec
        if score > best_score:
            best_score = score
            best_i = idx
    return (best_i, best_score) if best_score >= 2.0 else (None, 0.0)


def _find_undated_line_match(src: EntryRecord, tailored_lines: list[str]) -> str | None:
    """When dates were dropped from an entry, check if its title line still
    exists in the tailored text so we can pinpoint which fields vanished."""
    if not src.title:
        return None
    best_line = None
    best_rec = 0.0
    for idx, raw in enumerate(tailored_lines):
        plain = _strip_md(_BULLET_PREFIX_RE.sub("", raw.strip()))
        if not plain or len(plain) > 165:
            continue
        rec = _token_recall(src.title, _norm_tokens(plain))
        if rec > best_rec:
            best_rec = rec
            # Include the following line in case org/location sits underneath.
            nxt = (
                _strip_md(tailored_lines[idx + 1])
                if idx + 1 < len(tailored_lines)
                else ""
            )
            best_line = f"{plain} {nxt}".strip()
    return best_line if best_rec >= 0.6 else None


def check_structural_preservation(
    source_text: str, tailored_md: str
) -> IntegrityReport:
    """Compare source resume against tailored output and report every
    dropped structural element in the header or any dated entry."""
    missing: list[MissingElement] = []

    # 1. Header checks
    src_h = extract_header_elements(source_text)
    dst_h = extract_header_elements(tailored_md)
    dst_header_lines = tailored_md.splitlines()[: _header_end_index(tailored_md.splitlines())]
    dst_header_plain = _strip_md(" ".join(dst_header_lines)).lower()
    dst_header_tokens = _norm_tokens(dst_header_plain)

    if src_h.name and _token_recall(src_h.name, dst_header_tokens) < 0.6:
        missing.append(MissingElement("header", "header", "name", src_h.name))

    # Tagline is fair game for tailoring — require that a tagline line
    # still exists when the source header had one, not exact text match.
    if src_h.tagline and not dst_h.tagline:
        missing.append(MissingElement("header", "header", "tagline", src_h.tagline))

    dst_emails = set(dst_h.emails)
    for email in src_h.emails:
        if email not in dst_emails:
            missing.append(MissingElement("header", "header", "email", email))

    dst_phones = {_norm_phone(p) for p in dst_h.phones}
    for phone in src_h.phones:
        if _norm_phone(phone) not in dst_phones:
            missing.append(MissingElement("header", "header", "phone", phone))

    dst_links = set(dst_h.links)
    for link in src_h.links:
        if link not in dst_links and link not in dst_header_plain:
            missing.append(MissingElement("header", "header", "link", link))

    for loc in src_h.locations:
        if loc.lower() not in dst_header_plain and _token_recall(loc, dst_header_tokens) < 0.8:
            missing.append(MissingElement("header", "header", "location", loc))

    # 2. Entry checks
    src_entries = extract_entry_elements(source_text)
    dst_entries = extract_entry_elements(tailored_md)
    tailored_lines = tailored_md.splitlines()
    used_dst: set[int] = set()
    matched = 0

    for src in src_entries:
        label = src.title or (src.orgs[0] if src.orgs else src.raw_line[:60])
        cand_i, _score = _match_entry(src, dst_entries, used_dst)
        if cand_i is not None:
            used_dst.add(cand_i)
            matched += 1
            cand = dst_entries[cand_i]
            cand_hay = _entry_haystack(cand)
            cand_tokens = _norm_tokens(cand_hay)
            cand_dates = {d.canonical() for d in cand.dates}

            if src.title and _token_recall(src.title, cand_tokens) < 0.5:
                missing.append(MissingElement("entry", label, "title", src.title))
            for org in src.orgs:
                if _token_recall(org, cand_tokens) < 0.6:
                    missing.append(MissingElement("entry", label, "company", org))
            for d in src.dates:
                if d.canonical() not in cand_dates:
                    missing.append(MissingElement("entry", label, "dates", d.raw))
            for loc in src.locations:
                if _token_recall(loc, cand_tokens) < 0.8:
                    missing.append(MissingElement("entry", label, "location", loc))
        else:
            # Entry's date range was missing or the whole entry was dropped.
            undated = _find_undated_line_match(src, tailored_lines)
            if undated is not None:
                u_tokens = _norm_tokens(undated)
                for org in src.orgs:
                    if _token_recall(org, u_tokens) < 0.6:
                        missing.append(MissingElement("entry", label, "company", org))
                for d in src.dates:
                    missing.append(MissingElement("entry", label, "dates", d.raw))
                for loc in src.locations:
                    if _token_recall(loc, u_tokens) < 0.8:
                        missing.append(MissingElement("entry", label, "location", loc))
            else:
                if src.title:
                    missing.append(MissingElement("entry", label, "title", src.title))
                for org in src.orgs:
                    missing.append(MissingElement("entry", label, "company", org))
                for d in src.dates:
                    missing.append(MissingElement("entry", label, "dates", d.raw))
                for loc in src.locations:
                    missing.append(MissingElement("entry", label, "location", loc))

    return IntegrityReport(
        missing=missing,
        source_entries=len(src_entries),
        matched_entries=matched,
    )
