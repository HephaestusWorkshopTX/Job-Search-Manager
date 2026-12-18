"""Extract plain text from uploaded resume files.

Supported: .txt/.md (raw), .pdf (pypdf), .docx (zip + word/document.xml).
Returns stripped text; raises ValueError for unsupported types or
unreadable content so the API can return a clean 422.
"""

import hashlib
import io
import re
import zipfile
from html import unescape

_MAX_CHARS = 200_000


def extract_resume_text(filename: str, data: bytes) -> str:
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext in ("txt", "md", "text"):
        text = data.decode("utf-8", errors="replace")
    elif ext == "pdf":
        text = _pdf_text(data)
    elif ext == "docx":
        text = _docx_text(data)
    else:
        raise ValueError(
            f"unsupported file type '.{ext or '?'}' — use .pdf, .docx, .txt, or .md"
        )
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if not text:
        raise ValueError("could not extract any text from the file")
    return text[:_MAX_CHARS]


# Lines that carry zero job-requirement signal when comparing a resume to a
# posting — contact details, portfolio URLs, and boilerplate closers.
_CONTACT_LINE_RE = re.compile(
    r"^\s*(?:"
    r"[\w.+-]+@[\w-]+\.[\w.]+"  # email
    r"|(?:\+?1[\s.-]?)?\(?\d{3}\)?[\s.-]\d{3}[\s.-]\d{4}"  # phone
    r"|(?:https?://|www\.)\S+"  # URLs (linkedin, portfolio, github)
    r"|linkedin\.com/\S*"
    r"|[\w-]+\.(?:com|ee|io|dev|me|co|net|org|so)/\S*"  # bare domains: linktr.ee/x
    r")\s*$",
    re.IGNORECASE,
)
_CLOSER_RE = re.compile(
    r"references?\s+(?:are\s+)?available\s+upon\s+request|"
    r"references?\s*:",
    re.IGNORECASE,
)


_SEGMENT_SPLIT_RE = re.compile(r"\s*[|•·▪◦]\s*")
_BULLET_RE = re.compile(r"^\s*(?:[-*•·▪◦]|\d+[.)])\s")

# Employment/education date ranges — postings never contain the candidate's
# dates, so they're pure noise for similarity.
_MONTH = r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\.?"
_DATE_RANGE_RE = re.compile(
    rf"{_MONTH}\s+\d{{4}}\s*(?:[–—-]|to)\s*"
    rf"(?:{_MONTH}\s+\d{{4}}|present|current)",
    re.IGNORECASE,
)
_YEAR_RANGE_RE = re.compile(
    r"\b(?:19|20)\d{2}\s*[–—-]\s*(?:(?:19|20)\d{2}|present|current)\b",
    re.IGNORECASE,
)
_DATE_ONLY_RE = re.compile(
    rf"^\s*(?:{_MONTH}\s+\d{{4}}|(?:19|20)\d{{2}})\s*$", re.IGNORECASE
)

# "City, ST" location segments and standalone place lines.
_CITY_STATE_RE = re.compile(r"^[A-Z][A-Za-z .''-]{1,50},\s*[A-Z]{2}\s*$")
_PLACE_LINE_RE = re.compile(
    r"^\s*[A-Z][A-Za-z\s-]{2,40}"
    r"(?:Metroplex|Metro(?:politan)?\s+Area|Greater\s+\w+\s+Area|Area)\s*$"
)

# Section headers carry layout, not content.
_HEADER_WORDS = {
    "summary", "objective", "profile", "professional summary",
    "professional experience", "work experience", "experience", "employment",
    "education", "skills", "technical skills", "skills summary",
    "core competencies", "competencies", "expertise", "technical expertise",
    "certifications", "licenses", "awards", "honors", "publications",
    "research", "references", "leadership", "volunteer", "activities",
    "interests", "languages", "training", "projects", "selected projects",
}

# Pure legal/institutional org markers — avoid domain keywords like
# "healthcare", "diagnostics", "laboratory", "biosciences", or bare "tech"
# that carry real signal in candidate summaries, titles, and skills lines.
_ORG_RE = re.compile(
    r"\b(?:university|institute|inc\.?|llc|corp(?:oration)?|"
    r"compan(?:y|ies)|co\.|partners|ventures|"
    r"foundation|association|academy|school|college|"
    r"county|city\s+of|state\s+of|municipal|"
    r"hoa\b|(?-i:\bUT\s+[A-Z])|(?-i:\b[A-Z][a-z]+\s+Tech\b))\b"
    r"|@",
    re.IGNORECASE,
)

# Prose lines (long summaries/paragraphs) should never be segment-stripped
# as employer/date meta lines.
_MAX_ORG_SEGMENT_LEN = 60
_MAX_META_LINE_LEN = 120


def _is_contact_segment(seg: str) -> bool:
    seg = seg.strip(" -–—:;,.|")
    return bool(seg) and bool(_CONTACT_LINE_RE.match(seg))


def _is_header_line(line: str) -> bool:
    stripped = line.strip().rstrip(":").strip()
    if stripped.lower() in _HEADER_WORDS:
        return True
    # Only treat unknown ALL-CAPS lines as section headers when they look
    # like short titles (<= 4 words, no commas/slashes/digits) so skill
    # lists like "PYTHON, SQL, R, AWS" survive.
    if (
        len(stripped) > 40
        or len(stripped.split()) > 4
        or any(ch in stripped for ch in ",/|;0123456789")
    ):
        return False
    letters = [c for c in stripped if c.isalpha()]
    return (
        4 <= len(letters)
        and sum(c.isupper() for c in letters) / len(letters) > 0.8
    )


def _is_org_segment(seg: str) -> bool:
    return (
        len(seg) <= _MAX_ORG_SEGMENT_LEN
        and not seg.endswith(".")
        and bool(_ORG_RE.search(seg))
    )


def _clean_meta_line(line: str) -> str | None:
    """Strip date/location/org segments from short non-bullet meta lines.

    Resume meta lines look like "Org • Role • City, ST • dates". Long prose
    lines (summaries, paragraphs) only have embedded date ranges stripped so
    domain content isn't accidentally deleted.
    """
    line = _DATE_RANGE_RE.sub("", line)
    line = _YEAR_RANGE_RE.sub("", line)
    if len(line.strip()) > _MAX_META_LINE_LEN and not _SEGMENT_SPLIT_RE.search(line):
        return line.strip() or None
    kept = []
    for seg in _SEGMENT_SPLIT_RE.split(line):
        seg = seg.strip(" -–—:;,.•|")
        if (
            not seg
            or _is_contact_segment(seg)
            or _DATE_ONLY_RE.match(seg)
            or _CITY_STATE_RE.match(seg)
            or _is_org_segment(seg)
        ):
            continue
        kept.append(seg)
    if not kept:
        return None
    return " • ".join(kept)


def clean_resume_text(text: str | None) -> str:
    """Strip non-signal text before resume↔job comparison.

    Removes contact details, section headers, employment dates, location
    tags, and employer/institution names — none of which appear in a job
    posting's requirements. Conservative: only *meta* lines (non-bullet)
    get segment-level stripping; bullet content is preserved verbatim
    aside from embedded date ranges.
    """
    if not text:
        return ""
    kept: list[str] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or _CLOSER_RE.search(line):
            continue
        if _BULLET_RE.match(line):
            cleaned = _YEAR_RANGE_RE.sub("", _DATE_RANGE_RE.sub("", line)).strip()
            if cleaned:
                kept.append(cleaned)
            continue
        if _is_header_line(line) or _PLACE_LINE_RE.match(line):
            continue
        cleaned = _clean_meta_line(line)
        if cleaned:
            kept.append(cleaned)
    return "\n".join(kept).strip()


def fingerprint_resume_text(cleaned_text: str) -> str:
    """Short stable hash of already-cleaned resume text.

    Analyses stamp this into their JSON payloads so the UI can flag
    reports generated against an older resume. Empty input → "".
    """
    if not cleaned_text:
        return ""
    return hashlib.sha256(cleaned_text.encode("utf-8")).hexdigest()[:16]


def resume_fingerprint(raw_text: str | None) -> str:
    """Fingerprint of a raw resume — cleans first so the hash reflects
    exactly what the LLM consumes (contact details/dates excluded)."""
    return fingerprint_resume_text(clean_resume_text(raw_text))


def augment_resume_text(
    cleaned_text: str,
    work_authorization: str | None = None,
    confirmed_skills: list | None = None,
    linked_context: str | None = None,
) -> str:
    """Append held-but-not-resume-visible qualifications and verified
    context from resume links (publications, portfolio, GitHub) to the
    resume text used for *matching*.

    Things like work authorization, citizenship, or willingness to
    travel never belong on a resume but DO satisfy JD requirements —
    the scorer and match analyst should see them as evidence. Resume
    *generation* passes linked_context separately so confirmed items
    never leak into tailored resumes as fabricated content.
    """
    if not cleaned_text:
        return cleaned_text
    parts: list[str] = []
    if work_authorization and work_authorization.strip():
        parts.append(f"Work authorization: {work_authorization.strip()}")
    for skill in confirmed_skills or []:
        phrase = " ".join(str(skill).split())
        if phrase:
            parts.append(phrase)
    result = cleaned_text
    if parts:
        block = "\n".join(f"- {p}" for p in parts)
        result = (
            f"{result}\n\n"
            "Confirmed qualifications (held, not necessarily shown on resume):\n"
            f"{block}"
        )
    if linked_context and linked_context.strip():
        result = (
            f"{result}\n\n"
            "Linked profiles & publications (extracted from links on resume):\n"
            f"{linked_context.strip()}"
        )
    return result


def _pdf_text(data: bytes) -> str:
    try:
        from pypdf import PdfReader
    except ImportError as exc:  # pragma: no cover - dep is declared
        raise ValueError("PDF support unavailable (pypdf not installed)") from exc
    reader = PdfReader(io.BytesIO(data))
    return "\n".join(page.extract_text() or "" for page in reader.pages)


_OLE2_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_RTF_MAGIC = b"{\\rtf"
_HTML_MAGIC_RE = re.compile(rb"<\s*(?:!doctype\s+html|html|head|body)[\s>]", re.I)
_BLOCK_TAG_RE = re.compile(
    r"</?(?:p|div|br|li|ul|ol|tr|table|h[1-6]|blockquote|pre|section|article)[^>]*>",
    re.I,
)
_SCRIPT_STYLE_RE = re.compile(
    r"<(script|style)[^>]*>.*?</\1>", re.I | re.S
)


_DOCX_NON_TEXT_RE = re.compile(
    r"<(?:w:drawing|mc:Fallback|w:pict|wp:extent|wp14:sizeRelH)[^>]*>.*?"
    r"</(?:w:drawing|mc:Fallback|w:pict|wp:extent|wp14:sizeRelH)>",
    re.S,
)


def _docx_text(data: bytes) -> str:
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        return _non_zip_text(data)
    with archive:
        try:
            xml = archive.read("word/document.xml").decode("utf-8", errors="replace")
        except KeyError:
            raise ValueError(_office_kind(archive)) from None
    # Strip drawing/shape elements before dropping tags so numeric XML
    # attributes/text (e.g. <wp14:pctWidth>100000</wp14:pctWidth>) do not
    # leak into extracted resume text.
    xml = _DOCX_NON_TEXT_RE.sub("", xml)
    # Paragraph boundaries → newlines, then drop all markup.
    xml = xml.replace("</w:p>", "\n").replace("<w:br/>", "\n")
    return unescape(re.sub(r"<[^>]+>", "", xml))


def _non_zip_text(data: bytes) -> str:
    """Content-sniff files wearing a .docx name — HTML pages, plain text,
    and legacy/foreign formats get an accurate answer instead of a generic
    'could not read'."""
    head = data[:4096].lstrip()
    if data[:8] == _OLE2_MAGIC:
        raise ValueError(
            "not a readable .docx — this is a legacy .doc or encrypted "
            "Office file; re-save it as .docx or .pdf"
        )
    if head.startswith(_RTF_MAGIC):
        raise ValueError(
            "not a readable .docx — this is an RTF file; re-save it as "
            ".docx, .pdf, or .txt"
        )
    if _HTML_MAGIC_RE.search(head):
        html = data.decode("utf-8", errors="replace")
        html = _SCRIPT_STYLE_RE.sub(" ", html)
        html = _BLOCK_TAG_RE.sub("\n", html)
        return unescape(re.sub(r"<[^>]+>", "", html))
    if head.startswith(b"%PDF"):
        return _pdf_text(data)
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        try:
            return data.decode("utf-16")
        except UnicodeDecodeError:
            pass
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        raise ValueError(
            "could not read .docx file — the file is not a valid Office "
            "document; re-save it as .docx or .pdf"
        ) from None


def _office_kind(archive: zipfile.ZipFile) -> str:
    """Name the actual Office type when a zip lacks word/document.xml."""
    names = archive.namelist()
    if any(n.startswith("word/") for n in names):
        return "could not read .docx file — document.xml is missing or the file is corrupt"
    if any(n.startswith("xl/") for n in names):
        return "this is an Excel workbook (.xlsx), not a Word document"
    if any(n.startswith("ppt/") for n in names):
        return "this is a PowerPoint file (.pptx), not a Word document"
    return "could not read .docx file — not a Word document"
