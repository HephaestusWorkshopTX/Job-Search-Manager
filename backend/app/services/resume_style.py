"""Semantic formatting ruleset for resume rendering.

Instead of transplanting the master docx's formatting line-by-line
(resume_docx._borrow_formats), this module extracts a *ruleset*: one
style spec per semantic role (name, contact, section head, job title,
meta line, subhead, body, bullet, skills label/value, table, columns,
rules). The markdown's own structure — heading levels, bold-only
lines, italic meta lines, bullets, tables, :::cols fences — maps onto
those roles deterministically, so output looks like the master without
requiring any content to match it.

The same resolved block list drives both the .docx renderer
(resume_docx.markdown_to_docx with ruleset=…) and the .pdf renderer
(resume_pdf.markdown_to_pdf), so both exports share one notion of
"what a job title looks like".
"""

from __future__ import annotations

import copy
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from docx import Document
from docx.oxml.ns import qn

from app.services.resume_docx import (
    _HR_TOKEN_RE,
    _all_bold,
    _is_bullet_paragraph,
    _is_heading_paragraph,
    _md_blocks,
    _strip_markup,
)

# ─── Ruleset model ────────────────────────────────────────────────


@dataclass
class RoleSpec:
    """One semantic role's harvested formatting.

    docx side: paragraph style name + representative run rPr (deepcopy
    at use) + spacing/ind attr dicts in the {sp}/{ind} marker vocab.
    pdf side: normalized size (pt), hex color, bold/italic — derived
    from the same sources so both exports agree.
    """

    role: str
    style: str | None = None
    rpr: object | None = None  # lxml rPr element — deepcopy before use
    spacing: dict | None = None
    ind: dict | None = None
    numpr: object | None = None  # numbering XML for bullet-ish roles
    size: float | None = None  # pt
    color: str | None = None  # RRGGBB
    bold: bool = False
    italic: bool = False
    font: str | None = None


@dataclass
class Ruleset:
    roles: dict[str, RoleSpec] = field(default_factory=dict)
    # Contact block lines keep per-position formats (name/title/links
    # differ) — positional specs like the old header_donors.
    contact: list[RoleSpec] = field(default_factory=list)
    hr_color: str = "000000"
    section_rule: bool = True  # emit {hr} after section headings
    section_all_caps: bool = False  # master section heads are ALL-CAPS
    hr_mark_sz: str | None = None  # half-pt mark height of {hr} paras
    job_before_twips: int = 160  # vertical gap before consecutive jobs
    cols: dict | None = None  # {"num": int, "space": str}
    cols_numpr: object | None = None  # numbering used inside col regions


_ROLE_DEFAULTS = {
    # role: (size pt, color, bold, italic) — fallbacks when the master
    # doesn't donate a value for a role.
    "name": (20.0, None, True, False),
    "contact": (10.0, None, False, False),
    "section": (12.0, None, True, False),
    "job_title": (13.0, None, True, False),
    "meta": (10.0, None, False, False),
    "subhead": (10.0, None, True, False),
    "body": (10.0, None, False, False),
    "bullet": (10.0, None, False, False),
    "skills_label": (10.0, None, True, False),
    "skills_value": (10.0, None, False, False),
    "hr": (10.0, None, False, False),
    "table": (10.0, None, False, False),
    "col_item": (10.0, None, False, False),
}


# ─── Feature extraction ───────────────────────────────────────────


def _para_colors(para) -> set[str]:
    out = set()
    for r in para.runs:
        c = r.font.color
        if c is not None and c.rgb is not None:
            out.add(str(c.rgb))
    return out


def _para_sizes(para) -> set[float]:
    return {
        r.font.size.pt for r in para.runs if r.font.size is not None
    }


def _spacing_props(para) -> dict | None:
    p_pr = para._p.pPr
    if p_pr is None:
        return None
    el = p_pr.find(qn("w:spacing"))
    if el is None:
        return None
    props = {}
    for attr in ("before", "after", "line", "lineRule"):
        v = el.get(qn(f"w:{attr}"))
        if v is not None:
            props[attr] = v
    return props or None


def _ind_props(para) -> dict | None:
    p_pr = para._p.pPr
    if p_pr is None:
        return None
    el = p_pr.find(qn("w:ind"))
    if el is None:
        return None
    props = {}
    for attr in ("start", "end", "hanging", "firstLine", "left", "right"):
        v = el.get(qn(f"w:{attr}"))
        if v is not None:
            props[attr] = v
    return props or None


def _numpr_xml(para):
    p_pr = para._p.pPr
    if p_pr is None:
        return None
    numpr = p_pr.find(qn("w:numPr"))
    return copy.deepcopy(numpr) if numpr is not None else None


def _sect_cols(para):
    """(num, space) when the paragraph carries a sectPr with >1 col."""
    p_pr = para._p.pPr
    if p_pr is None:
        return None
    sect = p_pr.find(qn("w:sectPr"))
    if sect is None:
        return None
    cols = sect.find(qn("w:cols"))
    if cols is None:
        return None
    num = cols.get(qn("w:num"))
    if not num or int(num) <= 1:
        return None
    return int(num), cols.get(qn("w:space")) or ""


def _has_sect_pr(para) -> bool:
    p_pr = para._p.pPr
    return p_pr is not None and p_pr.find(qn("w:sectPr")) is not None


def _is_hr_only(para) -> bool:
    """Paragraph whose only visible content is a horizontal-rule
    shape (DrawingML rect or VML fallback)."""
    if para.text.strip():
        return False
    for el in para._p.iter():
        if el.tag.endswith("}prstGeom") and el.get("prst") == "rect":
            return True
        if el.tag.endswith("}rect"):
            return True
    return False


def _hr_color(para) -> str | None:
    for el in para._p.iter():
        if el.tag.endswith("}srgbClr") and el.get("val"):
            return el.get("val").upper()
        if el.tag.endswith("}rect") and el.get("fillcolor"):
            return el.get("fillcolor").lstrip("#").upper()
    return None


def _style_font(doc: Document, style_name: str | None):
    if not style_name:
        return None
    try:
        return doc.styles[style_name].font
    except (KeyError, AttributeError):
        return None


def _rpr_pdf(rpr, style_font):
    """Normalize an rPr element (+ optional style font) into
    (size_pt, color_hex, bold, italic, font_name) for the PDF path."""
    size = color = font = None
    bold = italic = False
    if style_font is not None:
        if style_font.size is not None:
            size = style_font.size.pt
        if style_font.color is not None and style_font.color.rgb is not None:
            color = str(style_font.color.rgb)
        bold = bool(style_font.bold)
        italic = bool(style_font.italic)
        font = style_font.name
    if rpr is not None:
        sz = rpr.find(qn("w:sz"))
        if sz is not None and sz.get(qn("w:val")):
            try:
                size = int(sz.get(qn("w:val"))) / 2
            except ValueError:
                pass
        col = rpr.find(qn("w:color"))
        if col is not None and col.get(qn("w:val")) not in (None, "auto"):
            color = col.get(qn("w:val")).upper()
        bold = bold or rpr.find(qn("w:b")) is not None
        italic = italic or rpr.find(qn("w:i")) is not None
        rf = rpr.find(qn("w:rFonts"))
        if rf is not None:
            font = rf.get(qn("w:ascii")) or font
    return size, color, bold, italic, font


def _signature(para) -> tuple:
    """Coarse format signature for mode-clustering candidates."""
    fonts = tuple(
        sorted({r.font.name for r in para.runs if r.text.strip() and r.font.name})
    )
    return (
        _all_bold(para),
        any(r.italic for r in para.runs if r.text.strip()),
        tuple(sorted(_para_colors(para))),
        tuple(sorted(_para_sizes(para))),
        fonts,
    )


def _pick_representative(cands: list, prefer_neutral: bool = False):
    """Most common format signature wins; ties → first occurrence.
    prefer_neutral restricts to paragraphs with no accent coloring —
    body/contact text should stay neutral even when accent-colored
    lines outnumber it in the bucket."""
    if not cands:
        return None
    pool = cands
    if prefer_neutral:
        neutral = [p for p in cands if not _para_colors(p)]
        if neutral:
            pool = neutral
    counts: dict = {}
    order: list = []
    for p in pool:
        sig = _signature(p)
        if sig not in counts:
            counts[sig] = [0, p]
            order.append(sig)
        counts[sig][0] += 1
    best = max(order, key=lambda s: counts[s][0])
    return counts[best][1]


def _spec_from_para(role: str, para, doc: Document) -> RoleSpec:
    d_size, d_color, d_bold, d_italic = _ROLE_DEFAULTS[role][:4]
    if para is None:
        return RoleSpec(
            role=role, size=d_size, color=d_color,
            bold=d_bold, italic=d_italic,
        )
    style_name = para.style.name if para.style is not None else None
    # Base format = dominant NON-emphasized run when one exists —
    # emphasis in the master is inline (markers), not the paragraph's
    # base style, so otherwise every bullet would inherit the italic
    # description run. Roles that are bold throughout (job titles,
    # section heads) have no plain runs and fall back to the mode.
    def run_key(rp) -> tuple:
        color_el = rp.find(qn("w:color"))
        sz_el = rp.find(qn("w:sz"))
        return (
            rp.find(qn("w:b")) is not None,
            rp.find(qn("w:i")) is not None,
            (
                (color_el.get(qn("w:val")) if color_el is not None else None),
                (sz_el.get(qn("w:val")) if sz_el is not None else None),
            ),
            str(rp.xml) if len(rp.xml) < 4000 else id(rp),
        )

    runs = [
        (r, r._r.rPr)
        for r in para.runs
        if r.text.strip() and r._r.rPr is not None
    ]
    plain = [
        (r, rp) for r, rp in runs
        if rp.find(qn("w:b")) is None and rp.find(qn("w:i")) is None
    ]
    pool = plain or runs
    sigs: dict = {}
    order: list = []
    for r, rp in pool:
        key = run_key(rp)
        if key not in sigs:
            sigs[key] = [0, copy.deepcopy(rp)]
            order.append(key)
        sigs[key][0] += len(r.text.strip())
    rpr = sigs[max(order, key=lambda k: sigs[k][0])][1] if order else None
    size, color, bold, italic, font = _rpr_pdf(
        rpr, _style_font(doc, style_name)
    )
    ind = _ind_props(para)
    # Master skills_value lines sometimes use a leading tab with
    # hanging == start to create a block indent; markdown lines have no
    # leading tab, so normalize hanging to 0 to keep clean block indent.
    if role == "skills_value" and ind:
        start_val = ind.get("start") or ind.get("left")
        if start_val and ind.get("hanging") == start_val:
            ind = {**ind, "hanging": "0"}
    return RoleSpec(
        role=role,
        style=style_name,
        rpr=rpr,
        spacing=_spacing_props(para),
        ind=ind,
        numpr=_numpr_xml(para),
        size=size if size is not None else d_size,
        color=color if color is not None else d_color,
        bold=bold,
        italic=italic,
        font=font,
    )


# ─── Role classification (template side) ──────────────────────────


def _next_content(paras, i: int):
    for j in range(i + 1, len(paras)):
        if paras[j].text.strip():
            return paras[j]
    return None


def _looks_meta(para) -> bool:
    """Company/date line: colored, not bold-dominant, short-ish."""
    if _all_bold(para) or _is_bullet_paragraph(para):
        return False
    return bool(_para_colors(para)) and len(para.text.strip()) <= 120


def _ind_start_twips(para) -> int:
    ind = _ind_props(para)
    if not ind:
        return 0
    for key in ("start", "left"):
        v = ind.get(key)
        if v is not None:
            try:
                return int(v)
            except ValueError:
                return 0
    return 0


def _classify_paras(doc: Document) -> tuple[dict[str, list], str | None]:
    """Bucket every body paragraph into a semantic role.

    Returns (buckets, last_section_name) — section name tracks which
    '##'-level heading we're under so skills-style roles can be
    section-aware."""
    paras = list(doc.paragraphs)
    buckets: dict[str, list] = {}

    # Column regions: a sectPr with cols>1 TERMINATES the section it
    # describes — the col items are the paragraphs since the previous
    # sectPr boundary, not the ones after the carrier.
    sect_idx = [i for i, p in enumerate(paras) if _has_sect_pr(p)]
    col_para_idx: set[int] = set()
    prev_boundary = -1
    for si in sect_idx:
        cols = _sect_cols(paras[si])
        if cols is not None:
            col_para_idx.update(range(prev_boundary + 1, si))
        prev_boundary = si

    first_section = next(
        (i for i, p in enumerate(paras) if _is_heading_paragraph(p)),
        len(paras),
    )
    in_skills = False
    section_name = ""
    prev_role = None
    name_seen = False

    for i, para in enumerate(paras):
        # Rule-shape and sectPr paragraphs are often EMPTY — classify
        # them before the blank-line skip or they never register.
        if _is_hr_only(para):
            buckets.setdefault("hr", []).append(para)
            prev_role = "hr"
            continue
        text = para.text.strip()
        if not text:
            continue
        role = None
        if i in col_para_idx and _is_bullet_paragraph(para):
            role = "col_item"
        elif _is_hr_only(para):
            role = "hr"
        elif i < first_section:
            if not name_seen:
                role = "name"
                name_seen = True
            else:
                role = "contact"
        elif _is_heading_paragraph(para) and (
            not in_skills or (
                bool([c for c in text if c.isalpha()])
                and all(c.upper() == c for c in text if c.isalpha())
            )
        ):
            # Master's job titles are heading-styled paragraphs too —
            # real section heads are ALL-CAPS (and usually followed by
            # an {hr} rule); title-case headings are job/entry titles.
            # Inside a Skills section, only an ALL-CAPS section heading
            # exits skills — skill value lines styled with Heading 1
            # must fall through to the in_skills branch below.
            letters = [c for c in text if c.isalpha()]
            is_caps = bool(letters) and all(
                c.upper() == c for c in letters
            )
            if is_caps:
                role = "section"
                section_name = text.upper()
                in_skills = "SKILL" in section_name
            else:
                nxt = _next_content(paras, i)
                role = (
                    "job_title"
                    if nxt is not None and _looks_meta(nxt)
                    else "subhead"
                )
        elif _is_bullet_paragraph(para):
            role = "bullet"
        elif in_skills:
            ind = _ind_start_twips(para)
            if ind > 200 or len(text) > 50:
                role = "skills_value"
            elif _all_bold(para) or len(text) <= 48:
                role = "skills_label"
            else:
                role = "skills_value"
        else:
            nxt = _next_content(paras, i)
            first_bold = any(
                r.bold for r in para.runs if r.text.strip()
            ) and next((bool(r.bold) for r in para.runs if r.text.strip()), False)
            if (_all_bold(para) or max(_para_sizes(para), default=0) >= 13) and nxt is not None:
                if _looks_meta(nxt):
                    role = "job_title"
                elif _all_bold(para):
                    role = "subhead"
                else:
                    role = "body"
            elif _looks_meta(para) and prev_role == "job_title":
                role = "meta"
            elif (
                nxt is not None
                and _is_bullet_paragraph(nxt)
                and len(text) <= 120
                and (first_bold or bool(_para_colors(para)))
            ):
                role = "subhead"
            elif _all_bold(para) and len(text) <= 48:
                role = "subhead"
            else:
                role = "body"
        buckets.setdefault(role, []).append(para)
        prev_role = role
    return buckets, section_name


def _harvest_job_gap(doc: Document, job_paras: list) -> int:
    """Infer inter-job vertical gap (twips) from spacer paragraphs or
    direct space-before on job_title paragraphs in the master."""
    if not job_paras:
        return 160
    paras = list(doc.paragraphs)
    idx_by_el = {p._p: i for i, p in enumerate(paras)}
    gaps: list[int] = []
    for jp in job_paras:
        sp = _spacing_props(jp)
        if sp and sp.get("before"):
            try:
                v = int(sp["before"])
                if v > 0:
                    gaps.append(v)
                    continue
            except ValueError:
                pass
        idx = idx_by_el.get(jp._p)
        if idx is not None and idx > 0:
            prev = paras[idx - 1]
            if not prev.text.strip() and not _is_hr_only(prev) and not _has_sect_pr(prev):
                p_pr = prev._p.pPr
                rpr = p_pr.find(qn("w:rPr")) if p_pr is not None else None
                sz = rpr.find(qn("w:sz")) if rpr is not None else None
                if sz is not None and sz.get(qn("w:val")):
                    try:
                        # Half-points → twips (1 pt = 20 twips → half-pt * 10)
                        gaps.append(int(sz.get(qn("w:val"))) * 10)
                        continue
                    except ValueError:
                        pass
                gaps.append(180)
    if not gaps:
        return 160
    return max(80, min(240, min(gaps)))


def extract_ruleset(template_path: Path, doc: Document | None = None) -> Ruleset:
    """Harvest role styles from a master .docx. `doc` may be passed to
    avoid re-parsing (callers that already hold the Document)."""
    own = doc is None
    doc = doc or Document(str(template_path))
    buckets, _section = _classify_paras(doc)

    roles: dict[str, RoleSpec] = {}
    neutral_roles = {"body", "contact", "table", "hr"}
    for role in _ROLE_DEFAULTS:
        rep = _pick_representative(
            buckets.get(role, []), prefer_neutral=role in neutral_roles
        )
        roles[role] = _spec_from_para(role, rep, doc)

    contact = [
        _spec_from_para("contact", p, doc)
        for p in buckets.get("contact", [])
    ]

    hr_color = "000000"
    hr_mark_sz = None
    for p in buckets.get("hr", []):
        if hr_color == "000000":
            c = _hr_color(p)
            if c:
                hr_color = c
        p_pr = p._p.pPr
        rpr = p_pr.find(qn("w:rPr")) if p_pr is not None else None
        sz = rpr.find(qn("w:sz")) if rpr is not None else None
        if sz is not None and sz.get(qn("w:val")):
            val = sz.get(qn("w:val"))
            if hr_mark_sz is None or int(val) < int(hr_mark_sz):
                hr_mark_sz = val
    section_rule = bool(buckets.get("hr"))
    sec_paras = buckets.get("section", [])
    section_all_caps = bool(sec_paras) and all(
        p.text.strip().upper() == p.text.strip() for p in sec_paras
    )
    job_before_twips = _harvest_job_gap(doc, buckets.get("job_title", []))

    cols = None
    cols_numpr = None
    for para in doc.paragraphs:
        c = _sect_cols(para)
        if c is not None:
            cols = {"num": c[0], "space": c[1]}
            break
    for p in buckets.get("col_item", []):
        n = _numpr_xml(p)
        if n is not None:
            cols_numpr = n
            break

    # skills_value borrows the most-indented body-ish spec available;
    # col_item inherits bullet's spec when the master gives it none.
    if not buckets.get("skills_value"):
        indented = [
            p for p in buckets.get("body", [])
            if _ind_start_twips(p) > 200
        ]
        if indented:
            roles["skills_value"] = _spec_from_para(
                "skills_value", _pick_representative(indented), doc
            )
    if not buckets.get("col_item"):
        roles["col_item"] = copy.copy(roles["bullet"])
        roles["col_item"].role = "col_item"
        roles["col_item"].numpr = cols_numpr or roles["bullet"].numpr

    return Ruleset(
        roles=roles,
        contact=contact,
        hr_color=hr_color,
        section_rule=section_rule,
        section_all_caps=section_all_caps,
        hr_mark_sz=hr_mark_sz,
        job_before_twips=job_before_twips,
        cols=cols,
        cols_numpr=cols_numpr,
    )


# ─── Markdown → resolved blocks ───────────────────────────────────

_TABLE_SEP_RE = re.compile(r"^\s*\|?[\s:|-]+\|?\s*$")
_MD_HR_RE = re.compile(r"^ {0,3}([-*_])(\s*\1){2,}\s*$")
_COLS_BARGE_RE = re.compile(r"^[^|]{1,50}(\|[^|]{1,50}){2,}$")
_INLINE_LABEL_PREFIX_RE = re.compile(
    r"^(?:\*{1,2}[^*\n]{2,35}:?\*{1,2}:?|[A-Za-z][A-Za-z &/-]{2,30}:)\s+"
)
_BULLET_LINE_START_RE = re.compile(r"^[-*•]\s+")
_CONTACT_LIKE_RE = re.compile(
    r"@|\(\d{3}\)|\d{3}[-. ]\d{3}[-. ]\d{4}|https?://|linkedin\.com|github\.com|"
    r"[\w-]+\.(?:com|ee|io|dev|me|org)/\S+",
    re.I,
)
_ALL_CAPS_SECTION_RE = re.compile(r"^[A-Z][A-Z0-9 &/'-]{2,47}$")
_DATE_YEAR_RE = re.compile(r"\b(?:19|20)\d{2}\b")


def _is_plain_section_heading(line: str) -> bool:
    """Short ALL-CAPS standalone section heading without '#' prefix,
    e.g. 'PROFESSIONAL EXPERIENCE', 'EDUCATION', 'SKILLS'."""
    s = line.strip()
    if not s or len(s) > 48 or len(s.split()) > 6:
        return False
    if any(ch in s for ch in (",", "|", "•", ".", ":", ";")):
        return False
    letters = [c for c in s if c.isalpha()]
    return len(letters) >= 4 and bool(_ALL_CAPS_SECTION_RE.match(s))


def _is_table_sep(line: str) -> bool:
    return bool(_TABLE_SEP_RE.match(line)) and "-" in line


def _table_rows(lines: list[str]) -> list[list[str]]:
    rows = []
    for line in lines:
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        rows.append(cells)
    return rows


def _md_blocks_with_extras(md_text: str):
    """Yield _md_blocks tuples, splicing in table/hr/cols-inline
    constructs that the line parser can't see."""
    lines = md_text.splitlines()
    i = 0
    pending: list[str] = []
    seen_section = False
    seen_header_content = False
    past_header = False

    def flush():
        nonlocal pending
        if pending:
            yield from _md_blocks("\n".join(pending) + "\n")
            pending = []

    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if not stripped:
            if seen_header_content:
                past_header = True
        else:
            seen_header_content = True
        if re.match(r"^#{2,6}\s", stripped):
            seen_section = True
            past_header = True
        elif not stripped.startswith(("#", "-", "•", "|", ":::")):
            # Normalize bare or bold-wrapped ALL-CAPS section headings
            # ('SKILLS', '**EDUCATION**', 'PROFESSIONAL EXPERIENCE') so
            # _md_blocks recognizes the header boundary and yields 'heading'.
            unbold = (
                stripped[2:-2].strip()
                if stripped.startswith("**") and stripped.endswith("**") and stripped.count("**") == 2
                else stripped
            )
            if not unbold.startswith("*") and _is_plain_section_heading(unbold):
                seen_section = True
                past_header = True
                pending.append(f"## {unbold}")
                i += 1
                continue
        # Markdown table: header row, separator, body rows.
        if (
            stripped.startswith("|")
            and i + 1 < len(lines)
            and _is_table_sep(lines[i + 1])
        ):
            yield from flush()
            rows = [stripped]
            i += 2
            while i < len(lines) and lines[i].strip().startswith("|"):
                rows.append(lines[i].strip())
                i += 1
            yield ("table", "", {"rows": _table_rows(rows)})
            continue
        # '---'/'***'/'___' horizontal rules → marked as md_hr so the
        # ruleset path can drop decorative LLM dividers when the master
        # already supplies section-heading rules automatically.
        if _MD_HR_RE.match(line) and not stripped.startswith(("- ", "* ")):
            yield from flush()
            yield ("body", "{hr}", {"md_hr": True})
            i += 1
            continue
        # Pipe- or bullet-separated short segments → traits-style column
        # region. Accepts optional leading label like '*Core Competencies:*'
        # while ignoring real list bullets ('* item'), contact/URL lines,
        # dated entries, and 3-role header taglines.
        if (
            ("|" in stripped or "•" in stripped)
            and not stripped.startswith(("#", "|", ":::"))
            and not _BULLET_LINE_START_RE.match(stripped)
            and not _CONTACT_LIKE_RE.search(stripped)
            and not _DATE_YEAR_RE.search(stripped)
        ):
            sep = "|" if "|" in stripped else "•"
            body_part = _INLINE_LABEL_PREFIX_RE.sub("", stripped)
            segs = [s.strip(" *") for s in body_part.split(sep) if s.strip(" *")]
            min_segs = (3 if sep == "|" else 4) if (seen_section or past_header) else 4
            if (
                len(segs) >= min_segs
                and all(len(s) <= 50 for s in segs)
                and (sep != "|" or _COLS_BARGE_RE.match(body_part))
            ):
                yield from flush()
                yield ("cols_open", ":::cols", {})
                for seg in segs:
                    yield ("bullet", seg, {})
                yield ("cols_close", "", {})
                i += 1
                continue
        pending.append(line)
        i += 1
    yield from flush()


# ─── Output classification (markdown side) ────────────────────────

_BOLD_LINE_RE = re.compile(r"^\*\*.+\*\*\s*$")
_ITALIC_LINE_RE = re.compile(r"^\*[^*\n]+\*\s*$")
_SKILLS_ITEM_RE = re.compile(r"^\*\*(.+?):\*\*\s*(.*)$", re.S)


def _is_bold_only(text: str) -> bool:
    """Whole line is one **…** span (allow trailing spaces)."""
    t = text.strip()
    return bool(_BOLD_LINE_RE.match(t)) and t.count("**") == 2


def _is_italic_only(text: str) -> bool:
    t = text.strip()
    return bool(_ITALIC_LINE_RE.match(t))


def _strip_outer_bold(text: str) -> str:
    t = text.strip()
    return t[2:-2].strip() if _is_bold_only(t) else text


def _strip_outer_italic(text: str) -> str:
    t = text.strip()
    return t[1:-1].strip() if _is_italic_only(t) else text


def _looks_md_meta(text: str) -> bool:
    """Line following a job title that looks like 'Org • Dates • City'
    (italicized, plain, or with bold org prefix)."""
    t = text.strip()
    if not t or _is_bold_only(t):
        return False
    if _is_italic_only(t):
        return True
    plain = _strip_markup(t)
    return len(plain) <= 130 and ("•" in plain or "|" in plain)


def _looks_md_entry_subhead(text: str) -> bool:
    """Single-line role/community/education entry carrying bold title +
    meta separators, e.g. '**Role** • Org • City, ST • 2020 – 2024'."""
    t = text.strip()
    plain = _strip_markup(t)
    if not plain or len(plain) > 150:
        return False
    if t.startswith("**") and ("•" in plain or "|" in plain):
        return True
    return _all_bold_marker(t) and len(plain) <= 48


def _with_spacing(spec: RoleSpec | None, **overrides: str) -> dict:
    base = dict((spec.spacing if spec is not None else None) or {})
    base.update(overrides)
    return base


def _hr_props(ruleset: Ruleset) -> dict:
    mark_pt = "6"
    if ruleset.hr_mark_sz:
        try:
            # Cap the rule paragraph's vertical footprint so the thin
            # divider sits cleanly under its heading without leaving a
            # full blank line of whitespace.
            mark_pt = f"{min(8.0, int(ruleset.hr_mark_sz) / 2):g}"
        except ValueError:
            pass
    return {
        "role": "hr",
        "keep_next": True,
        "mark": {"size": mark_pt},
        "spacing": {"before": "0", "after": "40", "line": "140", "lineRule": "exact"},
    }


def styled_blocks(md_text: str, ruleset: Ruleset) -> list[tuple]:
    """Parse markdown and assign each block a semantic role.

    Returns (kind, text, props) where props["role"] names the
    RoleSpec to style with; kind stays within the renderer's
    vocabulary (title/header/heading/bullet/body/table/cols_*/
    pagebreak)."""
    blocks = list(_md_blocks_with_extras(md_text))
    out: list[tuple] = []
    name_seen = False
    contact_idx = 0
    in_skills = False
    prev_role: str | None = None

    content_idx = [
        i for i, b in enumerate(blocks)
        if b[0] not in ("cols_open", "cols_close", "pagebreak")
        and (b[1].strip() or b[0] == "table")
    ]
    pos_of = {bi: n for n, bi in enumerate(content_idx)}

    for idx, (kind, text, props) in enumerate(blocks):
        # In standard LLM Markdown, bare blank lines are structural
        # separators — turning them into empty paragraphs bloats vertical
        # spacing and breaks 2-page fit. Preserve only explicitly marked
        # spacers (e.g. {pm}/{sp}).
        if kind == "body" and not text.strip() and not props:
            continue

        role = None
        emit_text = text
        emit_kind = kind
        emit_props = dict(props)

        if kind == "title":
            role = "name"
            name_seen = True
        elif kind == "header":
            plain = _strip_markup(text)
            if (
                not name_seen
                and len(plain) <= 80
                and not _CONTACT_LIKE_RE.search(plain)
            ):
                role = "name"
                name_seen = True
            elif contact_idx < len(ruleset.contact) and len(plain) <= 120:
                # If a header omitted its tagline and jumped straight to
                # phone/email/links, advance past slot 0 (typically the
                # bold tagline spec) so contact lines get contact styling.
                if (
                    contact_idx == 0
                    and len(ruleset.contact) >= 2
                    and _CONTACT_LIKE_RE.search(plain)
                    and ruleset.contact[0].bold
                    and not ruleset.contact[1].bold
                ):
                    contact_idx = 1
                role = "contact"
                emit_props["contact_i"] = contact_idx
                contact_idx += 1
            else:
                role = "body"
                if prev_role in ("name", "contact") and "spacing" not in emit_props:
                    emit_props["spacing"] = _with_spacing(
                        ruleset.roles.get("body"), before="120"
                    )
        elif kind == "heading":
            # LLM dialect: ### = sections; job titles arrive as **bold**
            # lines. Any heading → section role.
            plain = _strip_markup(text)
            if "SKILL" in plain.upper():
                in_skills = True
            elif plain:
                in_skills = False
            role = "section"
            if ruleset.section_all_caps:
                emit_props["all_caps"] = True
        elif kind == "table":
            role = "table"
        elif kind == "cols_open":
            m = re.match(r"^:::\s*cols(?:\s+(\d+))?(?:\s+space=(\d+))?", text.strip())
            num = int(m.group(1)) if m and m.group(1) else (
                ruleset.cols["num"] if ruleset.cols else 3
            )
            space = m.group(2) if m and m.group(2) else (
                ruleset.cols["space"] if ruleset.cols else ""
            )
            emit_text = f":::cols {num}" + (f" space={space}" if space else "")
            role = "cols"
            # Add gentle breathing room between a preceding prose block
            # (e.g. summary) and the multi-column traits strip.
            if out and out[-1][2].get("role") == "body":
                p_kind, p_text, p_props = out[-1]
                p_props = dict(p_props)
                p_props["spacing"] = {
                    **(_with_spacing(ruleset.roles.get("body"))),
                    **(p_props.get("spacing") or {}),
                    "after": "100",
                }
                out[-1] = (p_kind, p_text, p_props)
        elif kind == "cols_close":
            role = "cols"
        elif kind == "pagebreak":
            pass
        elif kind == "bullet":
            # Skills lists arrive as '* **Label:** values' bullets —
            # split into the master's label-line + value-line pair.
            m = _SKILLS_ITEM_RE.match(text.strip()) if in_skills else None
            if m:
                label, values = m.group(1).strip(), m.group(2).strip()
                out.append(("body", f"{label}:", {"role": "skills_label"}))
                if values:
                    out.append(("body", values, {"role": "skills_value"}))
                    prev_role = "skills_value"
                else:
                    prev_role = "skills_label"
                continue
            role = "col_item" if _in_cols(blocks, idx) else "bullet"
        else:
            # body
            nxt_blk = None
            if _HR_TOKEN_RE.match(text.strip()) or text.strip() == "{hr}":
                # When the master template already places rules under
                # section headings automatically, skip decorative
                # Markdown '---' dividers emitted by LLMs between
                # non-heading blocks (e.g. summary and trait columns).
                if props.get("md_hr") and ruleset.section_rule:
                    continue
                role = "hr"
                color = ruleset.hr_color
                emit_text = "{hr" + (f",c={color}" if color else "") + "}"
                emit_props.update(_hr_props(ruleset))
            elif in_skills:
                plain = _strip_markup(text)
                if _is_bold_only(text):
                    role = "skills_label"
                    emit_text = _strip_outer_bold(text)
                elif prev_role == "skills_label":
                    role = "skills_value"
                elif (
                    len(plain) <= 60
                    and plain.count(",") <= 1
                    and not _is_italic_only(text)
                ):
                    role = "skills_label"
                else:
                    role = "skills_value"
            else:
                npos = pos_of.get(idx)
                nxt_blk = (
                    blocks[content_idx[npos + 1]]
                    if npos is not None and npos + 1 < len(content_idx)
                    else None
                )
                plain = _strip_markup(text)
                next_is_meta = (
                    nxt_blk is not None
                    and nxt_blk[0] == "body"
                    and _looks_md_meta(nxt_blk[1])
                )
                next_is_bullet = nxt_blk is not None and nxt_blk[0] == "bullet"
                if _is_bold_only(text):
                    role = "job_title" if next_is_meta else "subhead"
                    emit_text = _strip_outer_bold(text)
                elif _is_italic_only(text):
                    role = "meta" if prev_role == "job_title" else "subhead"
                    emit_text = _strip_outer_italic(text)
                elif prev_role == "job_title" and _looks_md_meta(text):
                    role = "meta"
                elif (
                    next_is_meta
                    and len(plain) <= 95
                    and "•" not in plain
                    and "|" not in plain
                    and not plain.endswith(".")
                ):
                    role = "job_title"
                elif _looks_md_entry_subhead(text):
                    role = "subhead"
                elif (
                    next_is_bullet
                    and len(plain) <= 140
                    and not plain.endswith(".")
                ):
                    role = "subhead"
                elif (
                    len(plain) <= 140
                    and ("•" in plain or "|" in plain)
                    and _DATE_YEAR_RE.search(plain)
                ):
                    role = "subhead"
                else:
                    role = "body"

        # Apply inter-block vertical spacing derived from the master
        # template instead of relying on empty blank paragraphs.
        if role == "job_title" and prev_role not in (None, "section", "hr"):
            if "spacing" not in emit_props:
                emit_props["spacing"] = _with_spacing(
                    ruleset.roles.get("job_title"),
                    before=str(ruleset.job_before_twips),
                )
        elif role == "subhead" and prev_role == "bullet":
            sub_spec = ruleset.roles.get("subhead")
            has_before = bool((sub_spec.spacing or {}).get("before")) if sub_spec else False
            if "spacing" not in emit_props and not has_before:
                emit_props["spacing"] = _with_spacing(sub_spec, before="40")

        if role in ("section", "job_title", "skills_label", "hr"):
            emit_props["keep_next"] = True
        elif role == "subhead":
            npos_k = pos_of.get(idx)
            nxt_k = (
                blocks[content_idx[npos_k + 1]]
                if npos_k is not None and npos_k + 1 < len(content_idx)
                else None
            )
            if nxt_k is not None and nxt_k[0] == "bullet":
                emit_props["keep_next"] = True

        if role is not None:
            emit_props["role"] = role
        out.append((emit_kind, emit_text, emit_props))
        if kind == "heading" and ruleset.section_rule:
            # Master's section heads carry an {hr} rule underneath.
            out.append(
                (
                    "body",
                    "{hr"
                    + (f",c={ruleset.hr_color}" if ruleset.hr_color else "")
                    + "}",
                    _hr_props(ruleset),
                )
            )
        if role:
            prev_role = role
        elif kind == "pagebreak":
            prev_role = None

    # Drop LLM '---' rules that directly precede a section heading —
    # the section's own rule already covers the boundary, and two
    # rules around one heading look wrong.
    deduped = []
    for n, blk in enumerate(out):
        if (
            blk[0] == "body"
            and blk[2].get("role") == "hr"
            and n + 1 < len(out)
            and out[n + 1][0] == "heading"
        ):
            continue
        deduped.append(blk)
    return deduped


def _all_bold_marker(text: str) -> bool:
    """Contains a **…** span (not necessarily whole-line)."""
    return "**" in text


def _in_cols(blocks: list[tuple], idx: int) -> bool:
    depth = 0
    for k, _t, _p in blocks[: idx + 1]:
        if k == "cols_open":
            depth += 1
        elif k == "cols_close":
            depth -= 1
    return depth > 0


@lru_cache(maxsize=8)
def _ruleset_cached(path_str: str, mtime_ns: int) -> Ruleset:
    return extract_ruleset(Path(path_str))


def ruleset_for(template_path: Path) -> Ruleset:
    """Cached ruleset extraction — the master docx is re-parsed only
    when its mtime changes (uploads/regenerates invalidate naturally)."""
    st = template_path.stat()
    return _ruleset_cached(str(template_path), st.st_mtime_ns)
