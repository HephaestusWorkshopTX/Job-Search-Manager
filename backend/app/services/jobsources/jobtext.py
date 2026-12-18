"""Extract the job-specific core of a posting description.

Full descriptions carry company boilerplate ("About us", benefits/perks,
EEO/legal tails) that dilutes similarity scoring. Rather than assuming
sections appear in a fixed order, this splits the posting by section
headings and drops boilerplate sections wherever they occur — so
"Qualifications" after "Compensation & Benefits" is preserved, and
"About Us" at the bottom is still removed.

Falls back to the full text when stripping would leave nothing.
"""

import re

from app.services.jobsources.htmltext import html_to_text

_HTML_TAG_RE = re.compile(
    r"<(?:div|p|br|ul|ol|li|h[1-6]|section|article|strong|em|span|a|table|tr|td)\b[^>]*>",
    re.IGNORECASE,
)

# Leading scraped-page chrome & auth-wall controls (LinkedIn guest pages,
# generic job-board sign-in walls, apply/save button bars, AI-upsell prompts).
_AUTH_CHROME_LINE_RE = re.compile(
    r"^(?:"
    r"join or sign in.*|"
    r"join to (?:apply|save)\b.*|"
    r"sign in(?:\s+(?:with|to)\b.*)?|"
    r"log in(?:\s+(?:with|to)\b.*)?|"
    r"email or phone|email address|password|show|hide|forgot password\??|or|"
    r"new to [a-z0-9 ._-]+\?\s*join now|"
    r"by clicking continue.*(?:user agreement|privacy policy|cookie policy).*|"
    r"use ai to assess how you fit|"
    r"get ai-powered advice.*|"
    r"am i a good fit for this job\??|"
    r"tailor my resume|"
    r"see who .+ has hired for this role|"
    r"skip to (?:main )?content|"
    r"accept (?:all )?cookies|manage cookie preferences|cookie settings"
    r")$",
    re.IGNORECASE,
)

_ACTION_CHROME_LINE_RE = re.compile(
    r"^(?:"
    r"apply(?: now| on company (?:site|website))?|"
    r"easy apply|save(?: job)?|saved|share|report this job|"
    r"\d+\+?\s+applicants?|"
    r"(?:re)?posted\s+\d+\s+(?:minute|hour|day|week|month)s?\s+ago|"
    r"\d+\s+(?:minute|hour|day|week|month)s?\s+ago|"
    r"over \d+\s+applicants?"
    r")$",
    re.IGNORECASE,
)

# Trailing job-board UI footers & sidebar widgets (everything from here down
# is page chrome, not part of the employer's job description).
_TRAILING_CHROME_RE = re.compile(
    r"^(?:"
    r"show more|show less|"
    r"referrals increase your chances.*|"
    r"see who you know|"
    r"similar jobs|people also viewed|recommended jobs|"
    r"get notified when a new .* job is posted|"
    r"set alert for similar jobs|"
    r"sign in to create job alert|"
    r"report this job|"
    r"apply on company (?:site|website)"
    r")$",
    re.IGNORECASE,
)

_SIDEBAR_META_HEADING_RE = re.compile(
    r"^(?:seniority level|employment type|job function|industries)$",
    re.IGNORECASE,
)

# Legal/EEO/accommodation headings whose entire section is non-role boilerplate.
_LEGAL_HEADING_RE = re.compile(
    r"^(?:#+\s*)?(?:"
    r"eeo(?:\s+statement)?|equal (?:employment )?opportunity(?:\s+statement)?|"
    r"reasonable accommodations?|accommodations?|"
    r"notice to applicants|applicant privacy(?:\s+notice)?|privacy notice|"
    r"affirmative action(?:\s+statement)?|non[- ]discrimination(?:\s+statement)?"
    r")\s*:?$",
    re.IGNORECASE,
)

# Headings that start actual job-requirement / role-duty content.
# Anchored to the full heading text so duty sentences ("Experience with...")
# are never mistaken for headings.
_KEEP_HEADING_RE = re.compile(
    r"^(?:#+\s*)?(?:"
    r"position summary|job summary|role summary|role overview|job description|"
    r"overview|summary|"
    r"about (?:the |this |our )?(?:role|position|opportunity|job|team)|"
    r"the (?:role|opportunity|position)|"
    r"what you(?:'| wi)?ll do|what you will do|your impact|the impact|"
    r"(?:key |primary |essential )?(?:responsibilities|duties|accountabilities)|"
    r"(?:required |minimum |basic |preferred |desired |additional )?qualifications|"
    r"(?:required |minimum |job |role )?requirements|"
    r"(?:required |preferred |technical )?skills(?:\s+(?:&|and)\s+\w+)?|"
    r"who you are|what you bring|what we(?:'| a)?re looking for|"
    r"experience(?:\s+(?:&|and)\s+education)?|education(?:\s+(?:&|and)\s+experience)?"
    r")\s*$",
    re.IGNORECASE,
)

# Headings that start non-role boilerplate (company pitch, benefits, legal).
# Anchored to the full heading text so duty lines like "Pay vendors..."
# are never mistaken for a compensation heading.
_DROP_HEADING_RE = re.compile(
    r"^(?:#+\s*)?(?:"
    r"about us|about\s+(?:the\s+)?company|company overview|company profile|"
    r"who we are|our company|our mission|our culture|our values|our story|"
    r"why join(?:\s+us)?|why\s+work\s+(?:with|for)\s+us|"
    r"benefits(?:\s*(?:&|and)\s*perks)?|perks(?:\s*(?:&|and)\s*benefits)?|"
    r"what we offer|total rewards|"
    r"compensation(?:\s*(?:&|and)\s*benefits)?|salary(?:\s+range)?|pay(?:\s+range)?|"
    r"eeo|equal (?:employment )?opportunity|diversity(?:\s*(?:&|and)\s*inclusion)?|"
    r"reasonable accommodations?|accommodations?|"
    r"notice to applicants|applicant privacy|privacy notice|"
    r"physical demands|work environment|how to apply|application process"
    r")\s*$",
    re.IGNORECASE,
)

# "About Acme" / "About Acme Corp:" company-intro heading (not "About the role").
_ABOUT_ORG_RE = re.compile(
    r"^(?:#+\s*)?(?i:about)\s+(?!(?i:(?:(?:the|this|our)\s+)?(?:role|position|opportunity|job|team)(?:\s*:|$)))"
    r"[A-Z][A-Za-z0-9 &.,'-]{1,40}(?:\s*:|$)",
)

# Legal/EEO sentences that may appear inline without their own heading.
_LEGAL_LINE_RE = re.compile(
    r"equal (?:employment )?opportunity|reasonable accommodation|"
    r"affirmative action|drug[- ]free workplace|background check requirements|"
    r"without regard to race|protected veteran|e-verify",
    re.IGNORECASE,
)

# Headings are short standalone lines (or "Heading: inline text").
_MAX_HEADING_LEN = 80


_COMPOUND_SPLIT_RE = re.compile(r"\s*(?:&|/|\band\b)\s*", re.IGNORECASE)


def _classify_heading(line: str) -> str | None:
    """Return 'keep', 'drop', or None when `line` is not a section heading."""
    s = line.strip()
    if not s:
        return None
    head = s.split(":", 1)[0].strip() if ":" in s else s
    if len(head) <= _MAX_HEADING_LEN:
        if _KEEP_HEADING_RE.match(head):
            return "keep"
        if _DROP_HEADING_RE.match(head):
            return "drop"
        parts = [p.strip() for p in _COMPOUND_SPLIT_RE.split(head) if p.strip()]
        if len(parts) >= 2:
            if all(_KEEP_HEADING_RE.match(p) for p in parts):
                return "keep"
            if all(_DROP_HEADING_RE.match(p) for p in parts):
                return "drop"
    # Check "About <Company>: ..." after keep headings so "About Role" stays kept.
    if _ABOUT_ORG_RE.match(s):
        return "drop"
    return None


def core_text(description: str | None) -> str:
    """Order-independent job-content slice of a description for scoring.

    Drops company-intro, benefits/compensation, and EEO/legal sections
    regardless of where they appear in the posting. Falls back to the
    full text if nothing survives.
    """
    if not description:
        return ""
    raw = description.strip()
    if not raw:
        return ""

    kept: list[str] = []
    mode = "keep"  # keep leading title/summary unless a drop heading appears

    for line in raw.splitlines():
        stripped = line.strip()
        if not stripped:
            if mode == "keep" and kept and kept[-1] != "":
                kept.append("")
            continue

        heading_kind = _classify_heading(stripped)
        if heading_kind is not None:
            mode = heading_kind
            if mode == "keep":
                kept.append(stripped)
            continue

        if mode == "drop":
            continue

        if _LEGAL_LINE_RE.search(stripped):
            continue

        kept.append(stripped)

    result = "\n".join(kept).strip()
    return result or raw


def _strip_leading_chrome(lines: list[str]) -> list[str]:
    """Drop leading job-board sign-in walls, apply/save chrome, and header
    metadata that sit above the actual job description."""
    last_auth_idx = -1
    for i, line in enumerate(lines[:100]):
        s = line.strip()
        if not s:
            continue
        if len(s) <= 180 and _AUTH_CHROME_LINE_RE.match(s):
            last_auth_idx = i

    start = 0
    if last_auth_idx >= 0 and last_auth_idx < len(lines) - 1:
        start = last_auth_idx + 1
    # Also trim any immediately following bare action/chrome lines.
    while start < len(lines):
        s = lines[start].strip()
        if not s or (len(s) <= 120 and (_ACTION_CHROME_LINE_RE.match(s) or _AUTH_CHROME_LINE_RE.match(s))):
            start += 1
        else:
            break
    return lines[start:]


def _strip_trailing_chrome(lines: list[str]) -> list[str]:
    """Truncate trailing job-board footers ('Show more', 'Referrals...',
    LinkedIn metadata widgets, similar jobs blocks)."""
    # First check for explicit footer cut markers in the bottom half (or anywhere
    # after at least 3 content lines).
    non_empty_seen = 0
    for i, line in enumerate(lines):
        s = line.strip()
        if not s:
            continue
        if non_empty_seen >= 1 and len(s) <= 140 and _TRAILING_CHROME_RE.match(s):
            lines = lines[:i]
            break
        non_empty_seen += 1

    # Also trim trailing sidebar metadata blocks (Seniority level / Employment
    # type / Job function / Industries) at the very bottom if present without
    # a preceding "Show more".
    non_empty_indices = [i for i, l in enumerate(lines) if l.strip()]
    if len(non_empty_indices) >= 6:
        tail_indices = non_empty_indices[-10:]
        meta_hits = [
            idx for idx in tail_indices if _SIDEBAR_META_HEADING_RE.match(lines[idx].strip())
        ]
        if len(meta_hits) >= 2:
            lines = lines[: meta_hits[0]]

    return lines


def clean_job_description(description: str | None) -> str:
    """Clean a raw/scraped job description for display and LLM consumption.

    Removes non-job-description content while preserving the employer's actual
    role summary, responsibilities, qualifications, skills, compensation, and
    remote/travel info:
      1. Converts raw HTML markup to clean plain text when tags are present.
      2. Strips scraped web-page chrome & auth modals (login forms, Apply/Save
         bars, AI upsell prompts, applicant counts, cookie banners).
      3. Truncates trailing job-board footers (Show more/less, LinkedIn
         sidebar metadata, referral/similar-jobs prompts).
      4. Drops EEO / Equal Opportunity / Reasonable Accommodation legal
         boilerplate sections and standalone legal sentences.

    Falls back safely to HTML-stripped plain text if cleaning would discard
    nearly everything on an unusually short posting.
    """
    if not description:
        return ""
    text = description
    if _HTML_TAG_RE.search(text):
        text = html_to_text(text)
    plain = text.strip()
    if not plain:
        return ""

    lines = _strip_leading_chrome(plain.splitlines())
    lines = _strip_trailing_chrome(lines)

    kept: list[str] = []
    in_legal_section = False
    for line in lines:
        s = line.strip()
        if not s:
            if not in_legal_section and kept and kept[-1] != "":
                kept.append("")
            continue
        if len(s) <= _MAX_HEADING_LEN and _LEGAL_HEADING_RE.match(s):
            in_legal_section = True
            continue
        if in_legal_section:
            # Resume keeping if a real job heading appears after a legal block.
            if _classify_heading(s) == "keep":
                in_legal_section = False
                kept.append(s)
            continue
        if _LEGAL_LINE_RE.search(s):
            continue
        kept.append(s)

    cleaned = "\n".join(kept).strip()
    if len(cleaned) < 40 and len(plain) >= 40:
        return plain
    return cleaned or plain
