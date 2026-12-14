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
import itertools
import os
import re
from pathlib import Path
from typing import TYPE_CHECKING

from docx import Document
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import nsdecls, qn
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.shared import Pt, RGBColor
from docx.text.hyperlink import Hyperlink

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
# Inline objects serialized by docx_to_markdown: markdown links
# [text](url) and horizontal-rule shapes {hr[,c=RRGGBB]}. Each is
# replaced by a \x00N\x00 placeholder before attr-span splitting so
# markers inside link text still parse.
_INLINE_OBJ_RE = re.compile(
    r"\[([^\]\n]*)\]\(([^()\s]+)\)|(\{hr(?:,c=[0-9A-Fa-f]{6})?\})"
)
_HR_TOKEN_RE = re.compile(r"\{hr(?:,c=([0-9A-Fa-f]{6}))?\}")
_PLACEHOLDER_RE = re.compile(r"(\x00\d+\x00)")
_COLS_OPEN_RE = re.compile(r"^:::\s*cols\s+(\d+)(?:\s+space=(\d+))?\s*$")
_COLS_CLOSE_RE = re.compile(r"^:::\s*$")
_PAGEBREAK_RE = re.compile(r"^\{pagebreak\}$")
# Only absolute URLs round-trip as real hyperlinks; 'about:blank' and
# relative/anchor targets degrade to their visible text.
_LINK_ADDR_RE = re.compile(r"^(?:https?|mailto|ftp|tel):", re.I)
_HR_MAX_THICKNESS_EMU = 60000  # ~0.065" — rules are ~0.02" tall
_HR_ID = itertools.count(100)
# Namespaces absent from docx.oxml.ns.nsmap — literal Clark names.
_WPS = "{http://schemas.microsoft.com/office/word/2010/wordprocessingShape}"
_WP14 = "{http://schemas.microsoft.com/office/word/2010/wordprocessingDrawing}"
_A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"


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
    # Section-break donors: mid-document sectPr carriers (column
    # sections, page breaks) plus the body sectPr, so regenerated
    # {pagebreak}/:::cols markers reuse the template's exact page
    # setup instead of synthesizing bare properties.
    sect_donors = []
    for p in paras:
        p_pr = p._p.pPr
        if p_pr is not None:
            sect = p_pr.find(qn("w:sectPr"))
            if sect is not None:
                sect_donors.append(copy.deepcopy(sect))
    body_sect = doc.element.body.find(qn("w:sectPr"))
    donors = {
        "header_donors": [_donor(p) for p in header],
        "heading_donor": _donor(heading),
        "bullet_donor": _donor(bullet),
        "body_donor": _donor(body),
        "numpr_xml": numpr_xml,
        "sect_donors": sect_donors,
        "body_sect": (
            copy.deepcopy(body_sect) if body_sect is not None else None
        ),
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
    'body' | 'cols_open' | 'cols_close' | 'pagebreak'. Plain lines
    before the first ## section are the contact header block."""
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
        if _COLS_OPEN_RE.match(line):
            yield ("cols_open", line)
            continue
        if _COLS_CLOSE_RE.match(line):
            yield ("cols_close", "")
            continue
        if _PAGEBREAK_RE.match(line):
            yield ("pagebreak", "")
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


def _hr_run_element(color: str):
    """w:r containing the inline vector shape docx_to_markdown
    serializes as {hr,c=…}: a thin page-width rectangle (the resume's
    section divider lines)."""
    shape_id = next(_HR_ID)
    return parse_xml(
        '<w:r xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
        ' xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"'
        ' xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"'
        ' xmlns:wps="http://schemas.microsoft.com/office/word/2010/wordprocessingShape"'
        ' xmlns:wp14="http://schemas.microsoft.com/office/word/2010/wordprocessingDrawing">'
        "<w:drawing><wp:inline distT=\"0\" distB=\"0\" distL=\"0\" "
        'distR="0"><wp:extent cx="6858000" cy="19050"/>'
        '<wp:effectExtent l="0" t="0" r="0" b="0"/>'
        f'<wp:docPr id="{shape_id}" name="Shape{shape_id}"/>'
        '<a:graphic><a:graphicData uri="http://schemas.microsoft.com/'
        'office/word/2010/wordprocessingShape"><wps:wsp>'
        "<wps:cNvSpPr/><wps:nvSpPr>"
        f'<wps:cNvPr id="{shape_id + 1}" name="Shape{shape_id}"/>'
        "<wps:cNvSpPr/></wps:nvSpPr><wps:spPr>"
        '<a:xfrm><a:off x="0" y="0"/><a:ext cx="6858000" cy="19080"/>'
        "</a:xfrm><a:prstGeom prst=\"rect\"><a:avLst/></a:prstGeom>"
        f'<a:solidFill><a:srgbClr val="{color}"/></a:solidFill>'
        '<a:ln w="0"><a:noFill/></a:ln></wps:spPr><wps:bodyPr/>'
        "</wps:wsp></a:graphicData></a:graphic>"
        '<wp14:sizeRelH relativeFrom="page">'
        "<wp14:pctWidth>100000</wp14:pctWidth></wp14:sizeRelH>"
        "</wp:inline></w:drawing></w:r>"
    )


def _add_runs(para, text: str, rpr_xml) -> None:
    """Emit marked-up text as runs under para: **bold**, *italic*,
    {…}…{/} run-format attr spans, [text](url) hyperlinks, and {hr}
    rule shapes. Every generated run inherits the donor's direct
    formatting via a deepcopy of its rPr, inserted before overrides.
    Markers nest — e.g. [{s=10}label{/}](url) or **[text](url)**."""

    def plain_run(content: str, bold: bool | None, italic: bool | None,
                  attrs: dict | None, parent) -> None:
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
        if parent is not para._p:
            parent.append(run._r)

    def emit_marked(parent, segment: str, ctx: dict | None = None) -> None:
        ctx = ctx or {}
        objects: list[tuple] = []

        def sub(match) -> str:
            if match.group(3) is not None:
                hm = _HR_TOKEN_RE.match(match.group(3))
                objects.append(("hr", (hm.group(1) or "000000").upper()))
            else:
                objects.append(("link", match.group(1), match.group(2)))
            return f"\x00{len(objects) - 1}\x00"

        def emit_object(idx: int, bold, italic, attrs) -> None:
            kind = objects[idx][0]
            target = para._p if parent is None else parent
            if kind == "hr":
                target.append(_hr_run_element(objects[idx][1]))
                return
            _inner, url = objects[idx][1], objects[idx][2]
            rid = para.part.relate_to(
                url, RT.HYPERLINK, is_external=True
            )
            hl = parse_xml(
                f'<w:hyperlink {nsdecls("w", "r")} r:id="{rid}"/>'
            )
            target.append(hl)
            emit_marked(
                hl,
                _inner,
                {"bold": bold, "italic": italic, "attrs": attrs},
            )

        def styled_run(content: str, bold=None, italic=None,
                       attrs=None) -> None:
            for piece in _PLACEHOLDER_RE.split(content):
                if _PLACEHOLDER_RE.fullmatch(piece):
                    emit_object(
                        int(piece[1:-1]), bold, italic, attrs
                    )
                elif piece:
                    plain_run(piece, bold, italic, attrs, parent)

        def emit(part_text: str, attrs: dict | None) -> None:
            merged = {
                **(ctx.get("attrs") or {}), **(attrs or {})
            } or None
            base_bold = ctx.get("bold")
            base_italic = ctx.get("italic")
            pos = 0
            for match in _INLINE_MD_RE.finditer(part_text):
                if match.start() > pos:
                    styled_run(
                        part_text[pos:match.start()], base_bold,
                        base_italic, merged,
                    )
                token = match.group(0)
                if token.startswith("**"):
                    styled_run(
                        token[2:-2], True, base_italic, merged
                    )
                else:
                    styled_run(
                        token[1:-1], base_bold, True, merged
                    )
                pos = match.end()
            if pos < len(part_text):
                styled_run(
                    part_text[pos:], base_bold, base_italic, merged
                )

        body = _INLINE_OBJ_RE.sub(sub, segment)
        pos = 0
        for match in _ATTR_SPAN_RE.finditer(body):
            if match.start() > pos:
                emit(body[pos:match.start()], None)
            emit(match.group(2), _parse_attrs(match.group(1)))
            pos = match.end()
        if pos < len(body):
            emit(body[pos:], None)

    emit_marked(para._p, text)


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


def _hr_color(run) -> str | None:
    """Fill color when the run draws a thin full-width rule shape
    (the resume's section divider lines), else None."""
    for drawing in run._r.iter(qn("w:drawing")):
        for wsp in drawing.iter(f"{_WPS}wsp"):
            geom = wsp.find(f".//{_A}prstGeom")
            if geom is None or geom.get("prst") != "rect":
                continue
            extent = drawing.find(f".//{qn('wp:extent')}")
            cy = int(extent.get("cy")) if extent is not None else 0
            if cy > _HR_MAX_THICKNESS_EMU:
                continue
            clr = wsp.find(f".//{_A}srgbClr")
            return clr.get("val") if clr is not None else "000000"
    return None


def _runs_markdown(runs, base_size, base_font, base_color) -> str:
    """Marked-up text for a run sequence: '**'/'*' emphasis plus
    {s=…,f=…,c=…}…{/} attr spans where a run's size/font/color differ
    from the paragraph style's own format (colors always marked).
    Adjacent runs with identical formatting are merged."""
    segments: list[list] = []
    for run in runs:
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
    return "".join(parts)


def _para_markdown(para) -> str:
    """Paragraph text serialized for the markdown dialect:
    '**'/'*' emphasis, {…}…{/} attr spans, [text](url) hyperlinks,
    and {hr,c=…} rule shapes — in document order via
    iter_inner_content (para.runs would skip hyperlink runs)."""
    base_size, base_font, base_color = _style_format(para)
    parts: list[str] = []
    run_buf: list = []

    def flush() -> None:
        if run_buf:
            parts.append(
                _runs_markdown(run_buf, base_size, base_font, base_color)
            )
            run_buf.clear()

    for item in para.iter_inner_content():
        if isinstance(item, Hyperlink):
            flush()
            inner = _runs_markdown(
                item.runs, base_size, base_font, base_color
            )
            addr = item.address or ""
            if _LINK_ADDR_RE.match(addr):
                parts.append(f"[{inner}]({addr})")
            else:
                parts.append(inner)
            continue
        color = _hr_color(item)
        if color is not None:
            flush()
            parts.append(f"{{hr,c={color}}}")
            if item.text:
                run_buf.append(item)
            continue
        run_buf.append(item)
    flush()
    return "".join(parts).strip()


def _sect_props_el(sect) -> dict:
    """(type, cols, space) declared by a w:sectPr element."""
    typ = sect.find(qn("w:type"))
    cols = sect.find(qn("w:cols"))
    num = cols.get(qn("w:num")) if cols is not None else None
    try:
        cols_n = int(num) if num else 1
    except ValueError:
        cols_n = 1
    return {
        "type": typ.get(qn("w:val")) if typ is not None else None,
        "cols": cols_n,
        "space": cols.get(qn("w:space")) if cols is not None else None,
    }


def _sect_carrier_props(para) -> dict | None:
    """Section properties when the paragraph carries a sectPr break
    (the last paragraph of a section), else None."""
    p_pr = para._p.pPr
    if p_pr is None:
        return None
    sect = p_pr.find(qn("w:sectPr"))
    return _sect_props_el(sect) if sect is not None else None


def docx_to_markdown(path: Path) -> str:
    """Serialize a .docx resume into the markdown dialect
    markdown_to_docx() consumes: '# ' title, '## ' sections, '- '
    bullets, '**'/'*' inline emphasis, [text](url) links, {hr}
    rules, :::cols fences for multi-column sections, and {pagebreak}
    markers. Used by the profile-page editor so hand edits round-trip
    back into a formatted .docx."""
    doc = Document(str(path))
    paras = doc.paragraphs
    first_heading = next(
        (i for i, p in enumerate(paras) if _is_heading_paragraph(p)),
        len(paras),
    )
    # Segment paragraphs into sections at sectPr carriers — a carrier
    # paragraph terminates the section it sits in.
    sections: list[tuple[list, dict | None]] = []
    current: list = []
    for para in paras:
        current.append(para)
        props = _sect_carrier_props(para)
        if props is not None:
            sections.append((current, props))
            current = []
    if current:
        sections.append((current, None))

    lines: list[str] = []
    titled = False
    gi = 0
    for sect_paras, props in sections:
        cols = (props or {}).get("cols") or 1
        structural = cols > 1 or (props or {}).get("type") == "nextPage"
        sect_lines: list[str] = []
        for j, para in enumerate(sect_paras):
            i = gi
            gi += 1
            text = _para_markdown(para)
            is_carrier = props is not None and j == len(sect_paras) - 1
            if not text:
                # Carrier paragraphs' spacing is reproduced by the
                # generated sectPr paragraph — skip their blank line.
                if not (is_carrier and structural):
                    sect_lines.append("")
                continue
            if i < first_heading:
                # Header block: first line is the name/title, rest are
                # contact/tagline lines — markdown_to_docx maps them
                # positionally onto the template's header donors.
                if not titled:
                    sect_lines.append(f"# {text}")
                    titled = True
                else:
                    sect_lines.append(text)
            elif _is_heading_paragraph(para):
                sect_lines.append(f"## {text}")
            elif _is_bullet_paragraph(para):
                sect_lines.append(f"- {text}")
            else:
                sect_lines.append(text)
        if cols > 1:
            space = (props or {}).get("space")
            directive = f":::cols {cols}"
            if space:
                directive += f" space={space}"
            lines.append(directive)
            lines.extend(sect_lines)
            lines.append(":::")
        else:
            lines.extend(sect_lines)
        if props and props.get("type") == "nextPage":
            lines.append("{pagebreak}")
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


_SECT_EARLY_TAGS = {
    "headerReference", "footerReference", "footnotePr", "endnotePr",
}
_SECT_COLS_BEFORE = {
    "formProt", "textDirection", "docGrid", "bgPict", "titlePg",
}


def _set_sect_type(sect, val: str | None) -> None:
    """Set w:type on a sectPr clone, preserving schema child order
    (type precedes pgSz/pgMar/cols)."""
    for el in sect.findall(qn("w:type")):
        sect.remove(el)
    if not val:
        return
    typ = OxmlElement("w:type")
    typ.set(qn("w:val"), val)
    children = list(sect)
    idx = next(
        (
            i
            for i, c in enumerate(children)
            if c.tag.split("}")[-1] not in _SECT_EARLY_TAGS
        ),
        len(children),
    )
    sect.insert(idx, typ)


def _set_sect_cols(sect, num: int | None, space: str | None) -> None:
    """Set w:cols on a sectPr clone (cols follows pgNumType, precedes
    formProt/textDirection/docGrid)."""
    for el in sect.findall(qn("w:cols")):
        sect.remove(el)
    if not num:
        return
    cols = OxmlElement("w:cols")
    cols.set(qn("w:num"), str(num))
    cols.set(qn("w:equalWidth"), "1")
    if space:
        cols.set(qn("w:space"), str(space))
    children = list(sect)
    idx = next(
        (
            i
            for i, c in enumerate(children)
            if c.tag.split("}")[-1] in _SECT_COLS_BEFORE
        ),
        len(children),
    )
    sect.insert(idx, cols)


def _sect_for_spec(donors: dict, spec: dict):
    """sectPr for a {pagebreak}/:::cols marker: exact donor match from
    the template when available, else a clone of the body sectPr with
    the requested type/columns patched in."""
    want_cols = spec.get("cols") or 1
    want_type = spec.get("type") or (
        "continuous" if spec.get("cols") else None
    )
    for sect in donors.get("sect_donors", []):
        props = _sect_props_el(sect)
        if props["cols"] == want_cols and props["type"] == want_type:
            return copy.deepcopy(sect)
    base = donors.get("body_sect")
    if base is None:
        base = next(iter(donors.get("sect_donors", [])), None)
    if base is None:
        return None
    sect = copy.deepcopy(base)
    _set_sect_type(sect, want_type)
    _set_sect_cols(
        sect, spec.get("cols"), spec.get("space")
    )
    return sect


def _carrier_para(tpl: Document, donors: dict, spec: dict) -> None:
    """Empty paragraph carrying a sectPr — reproduces the template's
    section-break carrier paragraphs ({pagebreak}, :::cols close)."""
    style, _rpr = donors["body_donor"]
    para = tpl.add_paragraph(style=style or None)
    sect = _sect_for_spec(donors, spec)
    if sect is not None:
        para._p.get_or_add_pPr().append(sect)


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
    pending_cols: dict | None = None
    for kind, text in _md_blocks(md_text):
        if kind == "cols_open":
            m = _COLS_OPEN_RE.match(text.strip())
            if m:
                pending_cols = {
                    "cols": int(m.group(1)),
                    "space": m.group(2),
                }
            continue
        if kind == "cols_close":
            if pending_cols is not None:
                _carrier_para(tpl, donors, {"type": "continuous", **pending_cols})
                pending_cols = None
            continue
        if kind == "pagebreak":
            _carrier_para(tpl, donors, {"type": "nextPage"})
            continue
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

    if pending_cols is not None:
        # Unclosed :::cols fence — close it so the section break still
        # lands rather than silently dropping the column request.
        _carrier_para(
            tpl, donors, {"type": "continuous", **pending_cols}
        )

    buf = io.BytesIO()
    tpl.save(buf)
    return buf.getvalue()
