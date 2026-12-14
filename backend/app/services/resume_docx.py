"""Render tailored-resume Markdown into .docx using the uploaded master
resume as a style template.

The master .docx acts as the formatting donor: its paragraph styles
(name/title, section headings, bullets, body) are reused for the
generated content so the tailored output keeps the original fonts,
sizes, weights, and bullet numbering. Requires python-docx and a master
resume uploaded as .docx — see template_path().
"""

from __future__ import annotations

import copy
import io
import os
import re
from pathlib import Path
from typing import TYPE_CHECKING

from docx import Document
from docx.oxml.ns import qn
from docx.shared import Pt, RGBColor

if TYPE_CHECKING:  # pragma: no cover - typing only
    from app.models import UserProfile

_RESUME_DIR = Path(os.environ.get("DATA_DIR", "data")) / "resumes"
_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9._-]+")
DOCX_MIME = (
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
)

_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*\S)\s*$")
_SECTION_RE = re.compile(r"^#{2,6}\s")
_BULLET_RE = re.compile(r"^\s*[-*•]\s+(.*\S)\s*$")
_INLINE_MD_RE = re.compile(r"(\*\*.+?\*\*|\*[^*\n]+?\*)")
# Run-format attr spans emitted by docx_to_markdown: {s=10,f=Overlock,
# c=049093}…{/}. Only properties set AND differing from the dominant
# body format are serialized; colors are always marked.
_ATTR_SPAN_RE = re.compile(r"\{([^{}]+)\}(.*?)\{/}")
_ATTR_RE = re.compile(r"([a-z])=([^,]+)")


def template_path(profile: "UserProfile | None") -> Path | None:
    """Path to the stored master resume when it is a usable .docx
    template, else None (pdf/txt/md uploads can't donate formatting)."""
    filename = (profile.resume_filename if profile else "") or ""
    if not filename.lower().endswith(".docx"):
        return None
    safe = _SAFE_NAME_RE.sub("_", filename)[:120] or "resume"
    path = _RESUME_DIR / safe
    return path if path.is_file() else None


def _style_name(para) -> str:
    return para.style.name if para.style is not None else ""


def _has_numpr(para) -> bool:
    p_pr = para._p.pPr
    return p_pr is not None and p_pr.find(qn("w:numPr")) is not None


def _is_bullet_paragraph(para) -> bool:
    """Bullet donor: explicit numbering OR a list/bullet style — many
    templates put numbering in the style definition, not the paragraph."""
    return _has_numpr(para) or bool(
        re.search(r"list|bullet", _style_name(para), re.I)
    )


def _is_heading_paragraph(para) -> bool:
    """Generous heading detection: style name, outline level, or a
    short bold ALL-CAPS line (the common hand-rolled section header)."""
    name = _style_name(para)
    if re.search(r"heading|title", name, re.I):
        return True
    p_pr = para._p.pPr
    if p_pr is not None and p_pr.find(qn("w:outlineLvl")) is not None:
        return True
    text = para.text.strip()
    if not (0 < len(text) <= 60) or text.upper() != text:
        return False
    runs = [r for r in para.runs if r.text.strip()]
    return bool(runs) and all(r.bold for r in runs)


def _run_props(para):
    """Deepcopy of a representative run's rPr — carries direct
    formatting (bold, italic, color, size, font) that the paragraph
    style alone doesn't define."""
    for run in para.runs:
        if run.text.strip() and run._r.rPr is not None:
            return copy.deepcopy(run._r.rPr)
    return None


def _donor(para) -> tuple:
    if para is None:
        return ("", None)
    return (_style_name(para), _run_props(para))


def _all_bold(para) -> bool:
    runs = [r for r in para.runs if r.text.strip()]
    return bool(runs) and all(r.bold for r in runs)


def _collect_donors(doc: Document) -> dict:
    """Pull style + run-property donors out of the template before its
    body is wiped. Header = everything before the first section heading
    (name, title line, contact block); each header paragraph donates
    positionally to the markdown header lines."""
    paras = doc.paragraphs
    first_heading = next(
        (i for i, p in enumerate(paras) if _is_heading_paragraph(p)),
        len(paras),
    )
    header = paras[:first_heading]
    heading = paras[first_heading] if first_heading < len(paras) else None
    bullet = next((p for p in paras if _is_bullet_paragraph(p)), None)
    numpr_xml = None
    if bullet is not None and bullet._p.pPr is not None:
        numpr = bullet._p.pPr.find(qn("w:numPr"))
        if numpr is not None:
            numpr_xml = copy.deepcopy(numpr)
    # Body donor: a plain (non-bold) paragraph after the first heading —
    # bold ones are usually role/title lines, not body text.
    body_candidates = [
        p
        for p in paras[first_heading + 1 :]
        if p.text.strip()
        and not _is_heading_paragraph(p)
        and not _is_bullet_paragraph(p)
    ]
    plain = [p for p in body_candidates if not _all_bold(p)]
    body = (plain or body_candidates or [None])[0]
    donors = {
        "header_donors": [_donor(p) for p in header],
        "heading_donor": _donor(heading),
        "bullet_donor": _donor(bullet),
        "body_donor": _donor(body),
        "numpr_xml": numpr_xml,
    }
    # Bullet/body emphasis comes from markdown **/* markers, not the
    # donor run — a bold first bullet (e.g. a traits list) would
    # otherwise leak bold into every generated run. Header/heading
    # donors keep their emphasis: it IS their formatting.
    for key in ("bullet_donor", "body_donor"):
        style, rpr = donors[key]
        if rpr is not None:
            for tag in ("w:b", "w:bCs", "w:i", "w:iCs"):
                for el in rpr.findall(qn(tag)):
                    rpr.remove(el)
            donors[key] = (style, rpr)
    return donors


def _md_blocks(md_text: str):
    """Yield (kind, text) — 'title' | 'header' | 'heading' | 'bullet' |
    'body'. Plain lines before the first ## section are the contact
    header block."""
    lines = md_text.splitlines()
    first_section = next(
        (i for i, l in enumerate(lines) if _SECTION_RE.match(l)),
        len(lines),
    )
    for i, raw in enumerate(lines):
        line = raw.strip()
        if not line:
            # Blank lines become empty paragraphs — vertical spacing
            # the user controls explicitly in the editor.
            yield ("body", "")
            continue
        heading = _HEADING_RE.match(line)
        if heading:
            yield ("title" if len(heading.group(1)) == 1 else "heading",
                   heading.group(2))
            continue
        bullet = _BULLET_RE.match(raw)
        if bullet:
            yield ("bullet", bullet.group(1))
        elif i < first_section:
            yield ("header", line)
        else:
            yield ("body", line)


def _parse_attrs(spec: str) -> dict | None:
    """'{s=10,f=Overlock,c=049093}' → {'size':10.0,'name':…,'color':…}.
    Unknown keys invalidate the whole span (markers dropped, text kept)."""
    attrs: dict = {}
    for m in _ATTR_RE.finditer(spec):
        key, value = m.group(1), m.group(2)
        if key == "s":
            try:
                attrs["size"] = float(value)
            except ValueError:
                return None
        elif key == "f":
            attrs["name"] = value
        elif key == "c":
            attrs["color"] = value
        else:
            return None
    return attrs or None


def _add_runs(para, text: str, rpr_xml) -> None:
    """Minimal inline markdown: **bold**, *italic*, and {…}…{/} run-
    format attr spans. Every generated run inherits the donor's direct
    formatting (color, size, font) via a deepcopy of its rPr, inserted
    before any markdown-driven overrides."""

    def styled_run(content: str, bold: bool | None = None,
                   italic: bool | None = None, attrs: dict | None = None):
        run = para.add_run(content)
        if rpr_xml is not None:
            run._r.insert(0, copy.deepcopy(rpr_xml))
        if attrs:
            if attrs.get("size") is not None:
                run.font.size = Pt(attrs["size"])
            if attrs.get("name"):
                run.font.name = attrs["name"]
            if attrs.get("color"):
                try:
                    run.font.color.rgb = RGBColor.from_string(
                        attrs["color"]
                    )
                except (ValueError, AttributeError):
                    pass
        if bold is not None:
            run.bold = bold
        if italic is not None:
            run.italic = italic
        return run

    def emit(segment: str, attrs: dict | None) -> None:
        pos = 0
        for match in _INLINE_MD_RE.finditer(segment):
            if match.start() > pos:
                styled_run(segment[pos:match.start()], attrs=attrs)
            token = match.group(0)
            if token.startswith("**"):
                styled_run(token[2:-2], bold=True, attrs=attrs)
            else:
                styled_run(token[1:-1], italic=True, attrs=attrs)
            pos = match.end()
        if pos < len(segment):
            styled_run(segment[pos:], attrs=attrs)

    pos = 0
    for match in _ATTR_SPAN_RE.finditer(text):
        if match.start() > pos:
            emit(text[pos:match.start()], None)
        emit(match.group(2), _parse_attrs(match.group(1)))
        pos = match.end()
    if pos < len(text):
        emit(text[pos:], None)


def _run_format(run) -> tuple:
    """(size_pt, font_name, color_hex) direct run formatting."""
    font = run.font
    size = font.size.pt if font.size else None
    name = font.name
    try:
        color = font.color.rgb
    except Exception:  # theme colors etc. — treat as unset
        color = None
    return (size, name, str(color) if color else None)


def _style_format(para) -> tuple:
    """(size_pt, font_name, color_hex) declared by the paragraph's
    style — the baseline unmarked runs inherit under neutral donors."""
    font = para.style.font if para.style is not None else None
    if font is None:
        return (None, None, None)
    size = font.size.pt if font.size else None
    name = font.name
    try:
        color = font.color.rgb
    except Exception:
        color = None
    return (size, name, str(color) if color else None)


def _para_markdown(para) -> str:
    """Paragraph text with run formatting wrapped in markdown markers:
    '**' bold, '*' italic, and '{s=…,f=…,c=…}…{/}' attr spans for
    size/font/color that differ from the paragraph style's own format
    (colors are always marked when set — they carry the accent
    styling). Adjacent runs with identical formatting are merged."""
    base_size, base_font, base_color = _style_format(para)
    # Collapse to (text, bold, italic, size, name, color) segments.
    segments: list[list] = []
    for run in para.runs:
        key = [
            bool(run.bold),
            bool(run.italic),
            *_run_format(run),
        ]
        if not segments or segments[-1][1:] != key:
            segments.append([run.text] + key)
        else:
            segments[-1][0] += run.text
    parts: list[str] = []
    for raw, bold, italic, size, name, color in segments:
        if not raw.strip():
            if raw:
                parts.append(raw)
            continue
        lead = raw[: len(raw) - len(raw.lstrip())]
        trail = raw[len(raw.rstrip()):]
        core = raw.strip()
        if bold:
            core = f"**{core}**"
        if italic:
            core = f"*{core}*"
        attrs = []
        if size is not None and size != base_size:
            attrs.append(f"s={size:g}")
        if name is not None and name != base_font:
            attrs.append(f"f={name}")
        if color is not None and color != base_color:
            attrs.append(f"c={color}")
        if attrs:
            core = "{" + ",".join(attrs) + "}" + core + "{/}"
        parts.append(lead + core + trail)
    return "".join(parts).strip()


def docx_to_markdown(path: Path) -> str:
    """Serialize a .docx resume into the markdown dialect
    markdown_to_docx() consumes: '# ' title, '## ' sections, '- '
    bullets, '**'/'*' inline emphasis. Used by the profile-page editor
    so hand edits round-trip back into a formatted .docx."""
    doc = Document(str(path))
    paras = doc.paragraphs
    first_heading = next(
        (i for i, p in enumerate(paras) if _is_heading_paragraph(p)),
        len(paras),
    )
    lines: list[str] = []
    titled = False
    for i, para in enumerate(paras):
        text = _para_markdown(para)
        if not text:
            # Empty paragraphs export as blank lines so manually-added
            # spacing survives the markdown round-trip.
            lines.append("")
            continue
        if i < first_heading:
            # Header block: first line is the name/title, rest are
            # contact/tagline lines — markdown_to_docx maps them
            # positionally onto the template's header donors.
            if not titled:
                lines.append(f"# {text}")
                titled = True
            else:
                lines.append(text)
        elif _is_heading_paragraph(para):
            lines.append(f"## {text}")
        elif _is_bullet_paragraph(para):
            lines.append(f"- {text}")
        else:
            lines.append(text)
    return "\n".join(lines)


def preview_bytes(path: Path) -> bytes:
    """Copy of the docx sanitized for browser preview: mid-document
    sectPr breaks (nextPage/continuous/column sections) and
    pageBreakBefore flags removed so the renderer produces one flowing
    document instead of phantom mostly-empty pages. The stored file is
    untouched — this is a render-only derivative."""
    doc = Document(str(path))
    for para in doc.paragraphs:
        p_pr = para._p.pPr
        if p_pr is None:
            continue
        for tag in ("w:sectPr", "w:pageBreakBefore"):
            for el in p_pr.findall(qn(tag)):
                p_pr.remove(el)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def markdown_to_docx(
    md_text: str, template_path: Path, neutral_donors: bool = False
) -> bytes:
    """Build a .docx from tailored Markdown, styled by the master
    resume template. Falls back to Normal styling for anything the
    template can't donate.

    neutral_donors=True drops every donor's direct run formatting so
    paragraph styles plus markdown markers ('**', '*', '{…}…{/}') are
    the sole source of run appearance — used by the profile resume
    editor where docx_to_markdown emitted full-fidelity markers."""
    tpl = Document(str(template_path))
    donors = _collect_donors(tpl)
    if neutral_donors:
        donors["header_donors"] = [
            (style, None) for style, _rpr in donors["header_donors"]
        ]
        for key in ("heading_donor", "bullet_donor", "body_donor"):
            style, _rpr = donors[key]
            donors[key] = (style, None)

    # Wipe the template body (keep sectPr so page setup survives) and
    # any tables — tailored content is rebuilt from markdown blocks.
    body = tpl.element.body
    for tag in ("w:p", "w:tbl"):
        for el in list(body.findall(qn(tag))):
            body.remove(el)

    header_idx = 0
    for kind, text in _md_blocks(md_text):
        # Title (# line) and header (pre-section plain lines) share the
        # positional header donors — '# Name' consumes donor[0] just
        # like the template's first paragraph.
        if kind in ("title", "header"):
            donors_list = donors["header_donors"]
            style, rpr = (
                donors_list[min(header_idx, len(donors_list) - 1)]
                if donors_list
                else ("Normal", None)
            )
            header_idx += 1
        elif kind == "heading":
            style, rpr = donors["heading_donor"]
        elif kind == "bullet":
            style, rpr = donors["bullet_donor"]
        else:
            style, rpr = donors["body_donor"]

        para = tpl.add_paragraph(style=style or None)
        if kind == "bullet" and donors["numpr_xml"] is not None:
            p_pr = para._p.get_or_add_pPr()
            p_pr.append(copy.deepcopy(donors["numpr_xml"]))
        _add_runs(para, text, rpr)

    buf = io.BytesIO()
    tpl.save(buf)
    return buf.getvalue()
