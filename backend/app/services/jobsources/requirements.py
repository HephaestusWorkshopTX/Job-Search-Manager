"""Hard-requirement detection for job descriptions.

Keyword coverage can't see credential gates: a posting can match the
resume term-for-term and still be unattainable ("PhD in Physics…"
under Basic Qualifications for a master's-level candidate). This module
detects required degree levels from the qualifications section and
compares them against the degree level inferable from the resume.

Conservative by design — borderline credential language never gates:

- "PhD preferred" / bonus-section mentions are ignored entirely.
- Alternative pathways ("PhD or Master's + 5 years", "PhD or equivalent
  experience") are not hard requirements — they set a ``borderline``
  flag so the listing is marked for human review instead of capped.
- Only a clean single-path requirement above the held degree caps the
  match score.
"""

import re

_DEGREE_LABEL = {1: "bachelors", 2: "masters", 3: "phd"}

# Qualifications-section headers — the window after these is where
# "required" is implied even without the word ("PhD in Physics, Medical
# Physics…" under Basic Qualifications is a requirement, not a wish).
_REQ_SECTION_RE = re.compile(
    r"(?:basic|min(?:imum)?|required|core|essential|minimum)\s+"
    r"(?:and\s+\w+\s+|&)??qualifications|"
    r"minimum\s+(?:requirements|qualifications)|"
    r"required\s+(?:qualifications|skills|experience)|"
    r"what\s+(?:we|you(?:'ll| will))\s+(?:need|require)",
    re.I,
)

# Sections that end the requirements window — preferred/bonus quals and
# boilerplate mean later degree mentions aren't requirements.
_NEXT_SECTION_RE = re.compile(
    r"preferred\s+qualifications?|nice[- ]to[- ]have|bonus|desired|"
    r"about\s+(?:us|the company|the role|the team)|benefits|"
    r"equal\s+opportunity|eeo\b|what\s+we\s+offer|our\s+(?:benefits|team|"
    r"values)|compensation|pay\s+range|salary",
    re.I,
)

_SECTION_WINDOW = 3000
# Chars after a degree mention where "preferred" disqualifies it as a
# hard requirement.
_MENTION_GUARD = 100

_PHD_MENTION_RE = re.compile(
    r"\bph\.?d\.?\b|\bphd\b|doctorate|doctoral\s+degree", re.I
)
_MASTERS_MENTION_RE = re.compile(
    r"\bmaster'?s\b|\bms\b|\bm\.s\.\b|\bmba\b|master\s+of\b", re.I
)
_BACHELORS_MENTION_RE = re.compile(
    r"\bbachelor'?s\b|\bbs\b|\bb\.s\.\b|bachelor\s+of\b", re.I
)
_MENTION_RES = (
    (3, _PHD_MENTION_RE),
    (2, _MASTERS_MENTION_RE),
    (1, _BACHELORS_MENTION_RE),
)

# "or <another path>" inside a qualifications bullet — the requirement
# offers alternatives, so no single credential is mandatory. Field
# lists ("Physics, Medical Physics, or a related discipline") don't
# match: "discipline"/"field" aren't degree-or-experience words.
_ALT_PATH_RE = re.compile(
    r"\bor\s+(?:a\s+|an\s+)?[^.;\n]{0,40}?\b(?:"
    r"master'?s|bachelor'?s|ph\.?d\.?|phd|ms\b|bs\b|mba|"
    r"advanced\s+degree|degree|equivalent|experience|substitute)\b|"
    r"\bequivalent\s+(?:experience|substitute|combination)\b",
    re.I,
)

_SOFTENER_RE = re.compile(r"\bpreferred\b", re.I)

# Segment boundaries: bullets, newlines, semicolons, and sentence ends
# (capital/dash follows the period so "Ph.D." doesn't split itself).
_SEGMENT_SPLIT_RE = re.compile(r"[\n•·;]+|(?<=\.)\s+(?=[A-Z\-–—*])")

# Explicit required-language anywhere in the text — fallback for JDs
# without a recognizable qualifications header.
_EXPLICIT_REQ_RES = [
    (
        3,
        re.compile(
            r"(?:ph\.?d\.?|phd|doctorate|doctoral)[^.\n]{0,60}"
            r"\brequired\b|\brequired\b[^.\n]{0,60}"
            r"(?:ph\.?d\.?|phd|doctorate|doctoral)",
            re.I,
        ),
    ),
    (
        2,
        re.compile(
            r"(?:master'?s|advanced\s+degree|mba?)[^.\n]{0,60}"
            r"\brequired\b|\brequired\b[^.\n]{0,60}"
            r"(?:master'?s|advanced\s+degree|mba?)",
            re.I,
        ),
    ),
    (
        1,
        re.compile(
            r"(?:bachelor'?s|undergraduate\s+degree|bs\b|b\.s\.)[^.\n]"
            r"{0,60}\brequired\b|\brequired\b[^.\n]{0,60}"
            r"(?:bachelor'?s|undergraduate\s+degree|bs\b|b\.s\.)",
            re.I,
        ),
    ),
]

# Resume-side inference. "PhD Candidate"/ABD means the doctorate is not
# conferred — the held level is whatever degree IS conferred.
_RESUME_CANDIDATE_RE = re.compile(
    r"ph\.?d\.?\s+candidate|doctoral\s+candidate|phd\s+candidate|"
    r"candidate\s+in\s+(?:a\s+)?ph|all\s+but\s+dissertation|\babd\b|"
    r"dissertation\s+(?:in\s+)?(?:progress|writing|pre-?defense)|"
    r"expected\s+to\s+(?:earn|receive|confer)",
    re.I,
)
_RESUME_PHD_RE = re.compile(r"\bph\.?d\.?\b|\bphd\b|doctorate|doctoral", re.I)
_RESUME_MASTERS_RE = re.compile(
    r"\bmaster'?s\b|\bms\b|\bm\.s\.\b|\bmba\b|master\s+of\b", re.I
)
_RESUME_BACHELORS_RE = re.compile(
    r"\bbachelor'?s\b|\bbs\b|\bb\.s\.\b|bachelor\s+of\b", re.I
)


def _mention_is_preferred(segment: str, start: int) -> bool:
    guard = segment[start : start + _MENTION_GUARD]
    return bool(_SOFTENER_RE.search(guard))


def _segment_levels(segment: str) -> tuple[list[int], list[int]]:
    """(hard_levels, alt_levels) for one qualifications bullet/sentence.

    A segment offering alternatives — multiple degree mentions or an
    explicit "or <path>" — contributes every mention to alt_levels:
    none of them is individually mandatory.
    """
    mentions: list[tuple[int, int]] = []  # (rank, start)
    for rank, pattern in _MENTION_RES:
        for match in pattern.finditer(segment):
            if not _mention_is_preferred(segment, match.start()):
                mentions.append((rank, match.start()))
    if not mentions:
        return [], []
    if len({rank for rank, _ in mentions}) > 1 or _ALT_PATH_RE.search(segment):
        return [], [rank for rank, _ in mentions]
    return [mentions[0][0]], []


def _requirements_windows(text: str) -> list[str]:
    """Qualifications-section windows where "required" is implied."""
    windows: list[str] = []
    for match in _REQ_SECTION_RE.finditer(text):
        window = text[match.end() : match.end() + _SECTION_WINDOW]
        end = _NEXT_SECTION_RE.search(window)
        if end:
            window = window[: end.start()]
        windows.append(window)
    return windows


def requirements_text(text: str) -> str:
    """Concatenated qualifications-window text for tier-aware scoring.

    Empty string when no recognizable qualifications section exists —
    callers should treat that as "no tier information", not "no
    requirements".
    """
    return "\n".join(_requirements_windows(text or ""))


def _scan_requirements_window(text: str) -> tuple[list[int], list[int]]:
    """Collect (hard, alt) degree levels across all qualifications windows."""
    hard: list[int] = []
    alt: list[int] = []
    for window in _requirements_windows(text):
        for segment in _SEGMENT_SPLIT_RE.split(window):
            seg_hard, seg_alt = _segment_levels(segment)
            hard.extend(seg_hard)
            alt.extend(seg_alt)
    return hard, alt


def _explicit_fallback(text: str) -> tuple[list[int], list[int]]:
    """"X required" phrasing when no qualifications header is found."""
    for rank, pattern in _EXPLICIT_REQ_RES:
        match = pattern.search(text)
        if match:
            ctx = text[max(0, match.start() - 150) : match.end() + 150]
            if _ALT_PATH_RE.search(ctx):
                return [], [rank]
            return [rank], []
    return [], []


def resume_degree_level(resume_text: str | None) -> int:
    """Highest *conferred* degree rank inferable from resume text.

    Doctoral candidates hold master's-level (or lower) conferred degrees —
    "PhD Candidate" is not a conferred doctorate.
    """
    if not resume_text:
        return 0
    text = resume_text
    if _RESUME_CANDIDATE_RE.search(text):
        if _RESUME_MASTERS_RE.search(text):
            return 2
        if _RESUME_BACHELORS_RE.search(text):
            return 1
        return 0
    if _RESUME_PHD_RE.search(text):
        return 3
    if _RESUME_MASTERS_RE.search(text):
        return 2
    if _RESUME_BACHELORS_RE.search(text):
        return 1
    return 0


def degree_assessment(
    job_text: str | None, resume_text: str | None
) -> dict:
    """Credential assessment for a posting vs the candidate's resume.

    Returns ``required`` (easiest hard-required degree rank, or None),
    ``held`` (conferred degree rank), ``gap`` (a hard requirement above
    the held degree), and ``borderline`` (alternative credential
    pathways exist above the held degree — mark for review, don't cap).
    """
    text = job_text or ""
    held = resume_degree_level(resume_text)
    hard, alt = _scan_requirements_window(text)
    if not hard and not alt:
        hard, alt = _explicit_fallback(text)
    required = min(hard) if hard else None
    mentioned_above_held = [lv for lv in hard + alt if lv > held]
    borderline = bool(alt) and bool(mentioned_above_held)
    return {
        "required": required,
        "held": held,
        "alt_levels": sorted(set(alt)),
        "gap": required is not None and held < required,
        "borderline": borderline,
        "levels": sorted(set(hard + alt)),
    }


def required_degree(job_text: str | None) -> int | None:
    """Required degree rank (1=bachelors, 2=masters, 3=phd), or None.

    Returns the *easiest* hard-required level across qualifications
    windows — alternative pathways never count as hard requirements.
    """
    return degree_assessment(job_text, None)["required"]


def hard_gaps(job_text: str | None, resume_text: str | None) -> list[str]:
    """True credential gaps that make the posting unattainable as written.

    Returns stable gap labels (e.g. "degree-phd-required") for the match
    breakdown; empty when nothing is clearly required beyond the
    candidate's held degree — borderline alternatives are flags, not
    gaps.
    """
    assessment = degree_assessment(job_text, resume_text)
    if not assessment["gap"]:
        return []
    return [f"degree-{_DEGREE_LABEL[assessment['required']]}-required"]


def degree_flags(job_text: str | None, resume_text: str | None) -> list[str]:
    """Soft credential flags for the match breakdown.

    Borderline alternative pathways ("PhD or Master's + experience")
    don't cap the score but are recorded so the listing can be marked
    for a human check.
    """
    if degree_assessment(job_text, resume_text)["borderline"]:
        return ["degree-paths-borderline"]
    return []


# --- Fit flags: visible stretch signals, never filters ---

_DEGREE_DISPLAY = {0: "no conferred degree", 1: "bachelor's", 2: "master's", 3: "PhD"}

# Terms that carry no skill signal inside a user-declared missing-skill
# phrase — JD boilerplate that would make every phrase match everything.
_PHRASE_STOPWORDS = {
    "the", "and", "for", "with", "required", "preferred", "plus", "years",
    "year", "degree", "experience", "related", "field", "position", "role",
    "team", "work", "working", "ability", "able", "skills", "skill",
    "knowledge", "including", "include", "minimum", "strong", "excellent",
    "must", "will", "are", "was", "were", "has", "have", "had", "this",
    "that", "from", "into", "over", "under", "per", "via", "etc", "new",
    # Short function words that become visible now that 3-letter tokens
    # are extracted ("AWS", "SQL", "API" must survive; these must not).
    "not", "all", "any", "can", "may", "our", "out", "use", "used",
    "using", "its", "who", "how", "you", "your",
}
# 3+ chars so real skills like AWS/SQL/API/GCP survive; 2-letter tokens
# ("R", "Go", "C") stay excluded — too ambiguous to match safely.
_PHRASE_TOKEN_RE = re.compile(r"[a-z][a-z0-9+#.]{2,}")

# Canonical spellings for equivalent skill terms — applied to both the
# saved phrase and the JD window so either side's dialect matches.
_TERM_ALIASES = {
    "js": "javascript",
    "ts": "typescript",
    "k8s": "kubernetes",
    "golang": "go",
    "csharp": "c#",
    "nodejs": "node",
    "node.js": "node",
    "postgresql": "postgres",
    "psql": "postgres",
}

# Two-letter alias tokens ("JS", "TS") sit below the main token regex's
# 3-char floor — extract them separately, aliases only, so "go" or "R"
# can't turn every JD into a match.
_SHORT_ALIAS_RE = re.compile(r"\b[a-z]{2}\b")


def _canon_term(term: str) -> str:
    """Normalize a token: alias expansion, then light depluralization."""
    term = _TERM_ALIASES.get(term, term)
    if len(term) > 4 and term.endswith("ies"):
        return term[:-3] + "y"
    if len(term) > 3 and term.endswith("s") and not term.endswith("ss"):
        return term[:-1]
    return term


def _term_covered(term: str, window_terms: set[str]) -> bool:
    """Term matches a window term exactly, or by shared prefix —
    citizen/citizenship, manage/management — without a stemmer.
    Prefix requires 5+ chars on the shorter side so "data" can't
    claim "database" or "post" can't claim "postgres"."""
    for wt in window_terms:
        if wt == term:
            return True
        if min(len(term), len(wt)) >= 5 and (
            term.startswith(wt) or wt.startswith(term)
        ):
            return True
    return False

# Pure credential phrases ("PhD", "master's degree") are owned by degree
# detection — flagging them again as missing-skills would double-count.
_DEGREE_VOCAB = {
    "phd", "ph.d", "ph.d.", "doctorate", "doctoral", "master", "masters",
    "bachelor", "bachelors", "degree", "ms", "m.s", "m.s.", "bs", "b.s",
    "b.s.", "mba", "pharmd",
}


def _phrase_terms(phrase: str) -> set[str]:
    raw = phrase.lower()
    terms = {
        _canon_term(t)
        for t in _PHRASE_TOKEN_RE.findall(raw)
        if t not in _PHRASE_STOPWORDS
    }
    terms.update(
        _TERM_ALIASES[t]
        for t in _SHORT_ALIAS_RE.findall(raw)
        if t in _TERM_ALIASES
    )
    return terms


def _missing_skill_flags(
    text: str, missing_skills: list[str] | None
) -> list[dict]:
    """Flags for user-confirmed missing skills found in requirements.

    A skill matches when every significant term of the phrase appears
    inside one qualifications window — so "wet-lab experience" fires on
    JDs whose requirements mention both terms, while preferred-section
    or responsibilities-only mentions don't count.
    """
    if not missing_skills:
        return []
    windows = _requirements_windows(text)
    if not windows:
        return []
    window_terms = [_phrase_terms(window) for window in windows]
    flags: list[dict] = []
    seen: set[str] = set()
    for skill in missing_skills:
        phrase = " ".join(str(skill).split())
        key = phrase.lower()
        if not phrase or key in seen:
            continue
        seen.add(key)
        terms = _phrase_terms(phrase)
        if not terms or terms <= _DEGREE_VOCAB:
            continue
        if any(
            all(_term_covered(t, wt) for t in terms) for wt in window_terms
        ):
            flags.append({"code": "missing-skill", "label": phrase})
    return flags


def skill_covers_requirement(req_text: str, skill: str) -> bool:
    """True when a saved skill phrase is fully covered by a requirement's
    text — same alias/deplural/prefix tolerance as missing-skill flags,
    applied phrase→requirement instead of phrase→JD-window. Used to let
    profile overrides adjust report scores."""
    skill_terms = _phrase_terms(skill)
    if not skill_terms:
        return False
    req_terms = _phrase_terms(req_text)
    return all(_term_covered(t, req_terms) for t in skill_terms)


def fit_flags(
    job_text: str | None,
    resume_text: str | None,
    missing_skills: list[str] | None = None,
) -> dict:
    """Visible stretch signals for a posting — flags, never filters.

    Returns ``flags`` (``{code, label}`` dicts for the match breakdown)
    and ``flexible`` (the JD offers credential paths the candidate
    satisfies — earns a small score bonus upstream).
    """
    assessment = degree_assessment(job_text, resume_text)
    flags: list[dict] = []
    if assessment["gap"]:
        flags.append(
            {
                "code": "degree-gap",
                "label": (
                    f"Requires {_DEGREE_DISPLAY[assessment['required']]}; "
                    f"you hold {_DEGREE_DISPLAY[assessment['held']]}"
                ),
            }
        )
    flexible = False
    if assessment["borderline"]:
        flags.append(
            {
                "code": "degree-borderline",
                "label": "Alternative credential paths (degree or equivalent experience)",
            }
        )
        flexible = bool(assessment["alt_levels"]) and min(
            assessment["alt_levels"]
        ) <= assessment["held"]
    flags.extend(_missing_skill_flags(job_text or "", missing_skills))
    return {"flags": flags, "flexible": flexible}
