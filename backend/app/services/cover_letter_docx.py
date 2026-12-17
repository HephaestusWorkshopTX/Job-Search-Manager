"""Render a tailored cover letter to .docx (and LibreOffice-converted .pdf)
styled with a matching letterhead harvested from the master resume .docx.
"""

from __future__ import annotations

import copy
import hashlib
import io
import logging
import re
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

from docx import Document
from docx.oxml.ns import qn

from app.services import resume_docx, resume_pdf, resume_style
from app.services.ai.tailor import _contact_block, _header_lines
from app.services.resume_integrity import extract_header_elements

log = logging.getLogger(__name__)

_DATE_LINE_RE = re.compile(
    r"^(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
    r"Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|"
    r"Dec(?:ember)?)\s+\d{1,2},\s+\d{4}$",
    re.IGNORECASE,
)
_CLOSING_RE = re.compile(
    r"^(?:sincerely|all the best|best regards|warm regards|respectfully|"
    r"kind regards|thank you|best)[,.!]?$",
    re.IGNORECASE,
)
_RULE_LINE_RE = re.compile(r"^[\s_\-=*]{4,}$")
_SALUTATION_RE = re.compile(
    r"^(?:dear\b|to whom it may concern\b|hello\b)", re.IGNORECASE
)


_PHONE_RE = re.compile(r"\(\d{3}\)|\d{3}[-. ]\d{3}[-. ]\d{4}")
_LINK_HINT_RE = re.compile(r"(?:linkedin\.com|github\.com|https?://|@)", re.IGNORECASE)


def _is_self_letterhead_line(
    line: str, candidate_name: str, source_header_set: set[str]
) -> bool:
    """True when a leading line before the date/salutation repeats the
    candidate's own resume letterhead (name, contact info, links, tagline)."""
    low = line.strip().lower()
    if not low or len(low) >= 200:
        return False
    if low in source_header_set:
        return True
    name_low = candidate_name.strip().lower()
    if name_low and name_low in low:
        return True
    if _LINK_HINT_RE.search(low) or _PHONE_RE.search(low):
        return True
    if "|" in low and len(low) < 160:
        return True
    return False


def _strip_duplicate_letterhead(
    letter_text: str,
    candidate_name: str,
    source_header_lines: list[str] | None = None,
) -> list[str]:
    """Return non-empty cover-letter lines (one paragraph per non-empty line),
    dropping decorative rules and any leading candidate letterhead lines that
    would duplicate the generated letterhead."""
    lines = [
        s
        for raw in letter_text.splitlines()
        if (s := raw.strip()) and not _RULE_LINE_RE.match(s)
    ]
    if not lines:
        return []

    header_set = {h.strip().lower() for h in (source_header_lines or []) if h.strip()}
    cleaned: list[str] = []
    dropping_top = True
    for line in lines:
        if dropping_top:
            if _SALUTATION_RE.match(line) or _DATE_LINE_RE.match(line):
                dropping_top = False
                cleaned.append(line)
                continue
            if _is_self_letterhead_line(line, candidate_name, header_set):
                continue
            dropping_top = False
        cleaned.append(line)
    return cleaned


def _letter_body_spec(ruleset: resume_style.Ruleset):
    """Pick the cleanest readable body spec (preferring bullet/body's
    non-bold font) for cover-letter prose."""
    bullet = ruleset.roles.get("bullet")
    body = ruleset.roles.get("body")
    chosen = bullet if (bullet and bullet.rpr is not None) else body
    style = (chosen.style if chosen else None) or "Normal"
    rpr = copy.deepcopy(chosen.rpr) if (chosen and chosen.rpr is not None) else None
    if rpr is not None:
        for tag in ("w:b", "w:bCs", "w:i", "w:iCs"):
            for el in rpr.findall(qn(tag)):
                rpr.remove(el)
    return style, rpr


def _letterhead_contact_spec(ruleset: resume_style.Ruleset):
    """Pick the master's non-bold contact spec (10pt accent contact line)
    for the cover letter's contact strip."""
    pool = ruleset.contact or []
    non_bold = [sp for sp in pool if not sp.bold]
    spec = (non_bold[0] if non_bold else (pool[0] if pool else ruleset.roles.get("contact")))
    style = (spec.style if spec else None) or "Normal"
    rpr = copy.deepcopy(spec.rpr) if (spec and spec.rpr is not None) else None
    return style, rpr


def cover_letter_to_docx(
    letter_text: str,
    template_path: Path,
    source_resume_text: str = "",
    date_str: str | None = None,
) -> bytes:
    """Build a .docx cover letter styled with the master resume's
    letterhead (name, contact info, divider rule) and body typography."""
    tpl = Document(str(template_path))
    donors = resume_docx._collect_donors(tpl)
    ruleset = resume_style.ruleset_for(template_path)

    body = tpl.element.body
    for tag in ("w:p", "w:tbl"):
        for el in list(body.findall(qn(tag))):
            body.remove(el)

    # Ensure trailing body sectPr is single-column with comfortable margins.
    body_sect = body.find(qn("w:sectPr"))
    if body_sect is not None:
        resume_docx._set_sect_type(body_sect, None)
        resume_docx._set_sect_cols(body_sect, 1, None)

    hdr = extract_header_elements(source_resume_text) if source_resume_text else None
    src_header_lines = _header_lines(source_resume_text) if source_resume_text else []
    candidate_name = (hdr.name if hdr and hdr.name else "") or (
        src_header_lines[0] if src_header_lines else ""
    )
    contact_lines = _contact_block(source_resume_text) if source_resume_text else []

    # 1. Matching resume letterhead
    if candidate_name:
        name_spec = ruleset.roles.get("name")
        p_name = tpl.add_paragraph(style=(name_spec.style if name_spec else None) or None)
        resume_docx._set_para_spacing(
            p_name, {"before": "0", "after": "40", "line": "240", "lineRule": "auto"}
        )
        resume_docx._set_para_ind(p_name, {"start": "0", "hanging": "0"})
        resume_docx._add_runs(
            p_name,
            candidate_name,
            copy.deepcopy(name_spec.rpr) if (name_spec and name_spec.rpr is not None) else None,
        )

    c_style, c_rpr = _letterhead_contact_spec(ruleset)
    for cl in contact_lines:
        p_c = tpl.add_paragraph(style=c_style or None)
        resume_docx._set_para_spacing(
            p_c, {"before": "0", "after": "0", "line": "240", "lineRule": "auto"}
        )
        resume_docx._set_para_ind(p_c, {"start": "0", "hanging": "0"})
        resume_docx._add_runs(p_c, cl, copy.deepcopy(c_rpr) if c_rpr is not None else None)

    if candidate_name or contact_lines:
        p_hr = tpl.add_paragraph(style=c_style or None)
        resume_docx._set_para_spacing(
            p_hr, {"before": "60", "after": "180", "line": "140", "lineRule": "exact"}
        )
        resume_docx._set_para_mark(p_hr, {"size": "6"})
        resume_docx._add_runs(
            p_hr,
            f"{{hr,c={ruleset.hr_color}}}",
            None,
            donors.get("hr_run_xml"),
        )

    # 2. Date + letter paragraphs
    body_style, body_rpr = _letter_body_spec(ruleset)
    paragraphs = _strip_duplicate_letterhead(
        letter_text, candidate_name, source_header_lines=src_header_lines
    )
    has_date = bool(paragraphs and _DATE_LINE_RE.match(paragraphs[0]))
    if not has_date:
        today = date_str or datetime.now(timezone.utc).strftime("%B %d, %Y").replace(" 0", " ")
        p_date = tpl.add_paragraph(style=body_style or None)
        resume_docx._set_para_spacing(
            p_date, {"before": "0", "after": "180", "line": "264", "lineRule": "auto"}
        )
        resume_docx._set_para_ind(p_date, {"start": "0", "hanging": "0"})
        resume_docx._add_runs(
            p_date, today, copy.deepcopy(c_rpr if c_rpr is not None else body_rpr)
        )

    salutation_idx = next(
        (i for i, line in enumerate(paragraphs) if _SALUTATION_RE.match(line)),
        -1,
    )

    for idx, line in enumerate(paragraphs):
        is_last = idx == len(paragraphs) - 1
        is_date = idx == 0 and has_date
        is_closing = bool(_CLOSING_RE.match(line))
        is_recipient_addr = (
            salutation_idx > 0
            and idx < salutation_idx
            and not is_date
            and len(line) <= 75
        )
        next_is_recipient_addr = (
            is_recipient_addr and (idx + 1) < salutation_idx
        )

        if is_date:
            spacing = {"before": "0", "after": "180", "line": "264", "lineRule": "auto"}
            rpr = c_rpr if c_rpr is not None else body_rpr
        elif is_closing:
            spacing = {
                "before": "60",
                "after": "0" if is_last else "20",
                "line": "264",
                "lineRule": "auto",
            }
            rpr = body_rpr
        elif is_recipient_addr:
            spacing = {
                "before": "0",
                "after": "20" if next_is_recipient_addr else "160",
                "line": "252",
                "lineRule": "auto",
            }
            rpr = body_rpr
        else:
            spacing = {
                "before": "0",
                "after": "0" if is_last else "140",
                "line": "276",
                "lineRule": "auto",
            }
            rpr = body_rpr

        p = tpl.add_paragraph(style=body_style or None)
        resume_docx._set_para_spacing(p, spacing)
        resume_docx._set_para_ind(p, {"start": "0", "hanging": "0"})
        resume_docx._add_runs(p, line, copy.deepcopy(rpr) if rpr is not None else None)

    buf = io.BytesIO()
    tpl.save(buf)
    return buf.getvalue()


@lru_cache(maxsize=16)
def _render_cover_bundle_cached(
    letter_hash: str,
    letter_text: str,
    src_hash: str,
    source_resume_text: str,
    template_str: str,
    mtime_ns: int,
    target_pages: int | None,
) -> tuple[bytes, bytes | None]:
    template_path = Path(template_str)
    docx_bytes = cover_letter_to_docx(
        letter_text, template_path, source_resume_text=source_resume_text
    )
    if not resume_pdf.libreoffice_available():
        return docx_bytes, None
    pdf_bytes = resume_pdf.docx_to_pdf(docx_bytes)
    if target_pages is not None:
        pages = resume_pdf.pdf_page_count(pdf_bytes)
        if pages > target_pages:
            best_docx, best_pdf, best_pages = docx_bytes, pdf_bytes, pages
            for level in (1, 2):
                cand_docx = resume_docx.compact_docx_vertical(docx_bytes, level=level)
                cand_pdf = resume_pdf.docx_to_pdf(cand_docx)
                cand_pages = resume_pdf.pdf_page_count(cand_pdf)
                if cand_pages < best_pages:
                    best_docx, best_pdf, best_pages = cand_docx, cand_pdf, cand_pages
                if cand_pages <= target_pages:
                    break
            docx_bytes, pdf_bytes = best_docx, best_pdf
    return docx_bytes, pdf_bytes


def render_cover_letter_bundle(
    letter_text: str,
    template_path: Path,
    source_resume_text: str = "",
    target_pages: int | None = 1,
) -> tuple[bytes, bytes | None]:
    """Cached (docx_bytes, pdf_bytes | None) pair for a listing's cover
    letter styled with the master resume's letterhead."""
    st = template_path.stat()
    letter_hash = hashlib.sha256(letter_text.encode("utf-8")).hexdigest()
    src_hash = hashlib.sha256(source_resume_text.encode("utf-8")).hexdigest()
    return _render_cover_bundle_cached(
        letter_hash,
        letter_text,
        src_hash,
        source_resume_text,
        str(template_path),
        st.st_mtime_ns,
        target_pages,
    )
