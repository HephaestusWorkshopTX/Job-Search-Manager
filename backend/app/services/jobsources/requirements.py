"""Hard-requirement detection for job descriptions.

Keyword coverage can't see credential gates: a posting can match the
resume term-for-term and still be unattainable ("PhD in Physics…"
under Basic Qualifications for a master's-level candidate). This module
detects required degree levels from the qualifications section and
compares them against the degree level inferable from the resume.

Deliberately conservative — only explicit required-language inside a
qualifications section counts. "PhD preferred", "PhD or equivalent
experience", and bonus-section mentions never gate.
"""

import re

_DEGREE_RANK = {"bachelors": 1, "masters": 2, "phd": 3}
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
# Chars after a degree mention where "preferred"/"or equivalent"
# disqualifies it as a hard requirement.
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

_SOFTENER_RE = re.compile(
    r"preferred|plus\b|or\s+equivalent|equivalent\s+(?:experience|"
    r"substitute)|nice\s+to\s+have|bonus", re.I
)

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


def _mention_level_ok(window: str) -> bool:
    """A degree mention counts as required unless softened nearby."""
    return not _SOFTENER_RE.search(window)


def _required_degree_in_section(section: str) -> int | None:
    "Highest required degree level mentioned in a qualifications window."""
    level = None
    for rank, pattern in (
        (3, _PHD_MENTION_RE),
        (2, _MASTERS_MENTION_RE),
        (1, _BACHELORS_MENTION_RE),
    ):
        for match in pattern.finditer(section):
            guard = section[match.end() : match.end() + _MENTION_GUARD]
            if _mention_level_ok(guard):
                level = rank if level is None else max(level, rank)
                break
    return level


def required_degree(job_text: str | None) -> int | None:
    """Required degree rank (1=bachelors, 2=masters, 3=phd), or None.

    Primary path: qualifications-section window. Fallback: explicit
    "X required" phrasing anywhere in the text.
    """
    if not job_text:
        return None
    for match in _REQ_SECTION_RE.finditer(job_text):
        window = job_text[match.end() : match.end() + _SECTION_WINDOW]
        end = _NEXT_SECTION_RE.search(window)
        if end:
            window = window[: end.start()]
        level = _required_degree_in_section(window)
        if level is not None:
            return level
    for rank, pattern in _EXPLICIT_REQ_RES:
        if pattern.search(job_text):
            return rank
    return None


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


def hard_gaps(job_text: str | None, resume_text: str | None) -> list[str]:
    """Credential gaps that make the posting unattainable as written.

    Returns stable gap labels (e.g. "phd-required") for the match
    breakdown; empty when nothing is clearly required beyond the
    candidate's held degree.
    """
    required = required_degree(job_text)
    if required is None:
        return []
    held = resume_degree_level(resume_text)
    if held >= required:
        return []
    return [f"degree-{_DEGREE_LABEL[required]}-required"]
