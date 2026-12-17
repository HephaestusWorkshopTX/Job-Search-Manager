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
import difflib
import io
import itertools
import os
import re
import zipfile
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

from app.db import DATA_DIR

_RESUME_DIR = DATA_DIR / "resumes"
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


def _num_id(para) -> str | None:
    """w:numId of the paragraph's numbering, '0' when numbering is
    explicitly suppressed, else None."""
    p_pr = para._p.pPr
    if p_pr is None:
        return None
    numpr = p_pr.find(qn("w:numPr"))
    if numpr is None:
        return None
    nid = numpr.find(qn("w:numId"))
    return nid.get(qn("w:val")) if nid is not None else None


def _is_bullet_paragraph(para) -> bool:
    """Bullet donor: real numbering (numId 0 = suppressed, not a
    bullet) OR a list/bullet style — many templates put numbering in
    the style definition, not the paragraph."""
    numbered = _num_id(para)
    return (numbered is not None and numbered != "0") or bool(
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
    # Shape-run donor for {hr}: Word wraps each divider in
    # mc:AlternateContent (DrawingML choice + VML fallback). docx-preview
    # renders only the VML, so the whole run must be cloned — a
    # synthesized drawing-only shape is invisible in the preview.
    hr_run_xml = None
    for p in paras:
        for r in p._p.findall(qn("w:r")):
            pict = r.find(f".//{qn('w:pict')}")
            if pict is not None and any(
                el.tag.endswith("}rect") for el in pict.iter()
            ):
                hr_run_xml = copy.deepcopy(r)
                break
        if hr_run_xml is not None:
            break
    donors = {
        "header_donors": [_donor(p) for p in header],
        "heading_donor": _donor(heading),
        "bullet_donor": _donor(bullet),
        "body_donor": _donor(body),
        "numpr_xml": numpr_xml,
        "sect_donors": sect_donors,
        "hr_run_xml": hr_run_xml,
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


_SPACING_RE = re.compile(r"^\{sp((?:\s+[a-z]+=[^\s}]+)+)\}\s*")
_PM_RE = re.compile(r"^\{pm((?:\s+[a-z]+=[^\s}]+)+)\}\s*")
_IND_RE = re.compile(r"^\{ind((?:\s+[a-zA-Z]+=[^\s}]+)+)\}\s*")
_NUM_RE = re.compile(r"^\{num=(\d+)\}\s*")
_SPACING_KEY_MAP = {"b": "before", "a": "after", "l": "line", "lr": "lineRule"}
_PM_KEY_MAP = {"s": "size", "f": "name"}
_IND_KEY_MAP = {
    "s": "start", "e": "end", "h": "hanging", "f": "firstLine",
    "l": "left", "r": "right",
}


def _parse_kv(spec: str, key_map: dict) -> dict:
    return {
        key_map[m.group(1)]: m.group(2)
        for m in re.finditer(r"([a-z]+)=([^\s}]+)", spec)
        if m.group(1) in key_map
    }


def _parse_prefixes(line: str):
    """Strip leading '{sp …}', '{pm …}', '{num=N}' markers from a
    markdown line → (remaining_text, props)."""
    props: dict = {}
    rest = line
    while True:
        m = _SPACING_RE.match(rest)
        if m:
            props["spacing"] = _parse_kv(m.group(1), _SPACING_KEY_MAP)
            rest = rest[m.end():]
            continue
        m = _PM_RE.match(rest)
        if m:
            props["mark"] = _parse_kv(m.group(1), _PM_KEY_MAP)
            rest = rest[m.end():]
            continue
        m = _IND_RE.match(rest)
        if m:
            props["ind"] = _parse_kv(m.group(1), _IND_KEY_MAP)
            rest = rest[m.end():]
            continue
        m = _NUM_RE.match(rest)
        if m:
            props["num"] = m.group(1)
            rest = rest[m.end():]
            continue
        return rest, props


def _md_blocks(md_text: str):
    """Yield (kind, text, props) — 'title' | 'header' | 'heading' |
    'bullet' | 'body' | 'cols_open' | 'cols_close' | 'pagebreak'.
    props carries paragraph markers: 'spacing' ({sp …} line prefix),
    'mark' ({pm …} paragraph-mark size/font), 'num' ({num=N} bullet
    numbering instance). Plain lines before the first ## section are
    the contact header block."""
    lines = md_text.splitlines()

    def content_of(raw_line: str) -> str:
        stripped = raw_line.strip()
        return _parse_prefixes(stripped)[0]

    first_section = next(
        (i for i, l in enumerate(lines) if _SECTION_RE.match(content_of(l))),
        len(lines),
    )
    for i, raw in enumerate(lines):
        line, props = _parse_prefixes(raw.strip())
        if not line:
            # Blank lines become empty paragraphs — vertical spacing
            # the user controls explicitly in the editor.
            yield ("body", "", props)
            continue
        if _COLS_OPEN_RE.match(line):
            yield ("cols_open", line, props)
            continue
        if _COLS_CLOSE_RE.match(line):
            yield ("cols_close", "", props)
            continue
        if _PAGEBREAK_RE.match(line):
            yield ("pagebreak", "", props)
            continue
        heading = _HEADING_RE.match(line)
        if heading:
            yield ("title" if len(heading.group(1)) == 1 else "heading",
                   heading.group(2), props)
            continue
        bullet = _BULLET_RE.match(line)
        if bullet:
            yield ("bullet", bullet.group(1), props)
        elif i < first_section:
            yield ("header", line, props)
        else:
            yield ("body", line, props)


# pPr children that must come AFTER w:spacing in schema order —
# spacing is inserted before the first of these.
_PPR_AFTER_SPACING = {
    "ind", "contextualSpacing", "mirrorIndents", "suppressOverlap",
    "jc", "textDirection", "textAlignment", "textboxTightWrap",
    "outlineLvl", "divId", "cnfStyle", "rPr", "sectPr", "pPrChange",
}


def _set_para_spacing(para, spacing: dict) -> None:
    """Apply a '{sp …}' marker's attrs as direct w:spacing on para,
    inserted at the schema-correct position within pPr."""
    p_pr = para._p.get_or_add_pPr()
    el = p_pr.find(qn("w:spacing"))
    if el is None:
        el = OxmlElement("w:spacing")
        for child in p_pr:
            if child.tag.split("}")[-1] in _PPR_AFTER_SPACING:
                child.addprevious(el)
                break
        else:
            p_pr.append(el)
    for attr, value in spacing.items():
        el.set(qn(f"w:{attr}"), str(value))
    # OOXML defaults lineRule to "auto" when w:line is set, but
    # docx-preview treats a missing lineRule as exact-height — emit it
    # explicitly so regenerated paragraphs keep proportional leading.
    if "line" in spacing and "lineRule" not in spacing:
        el.set(qn("w:lineRule"), "auto")


def _set_numpr(para, num_id: str) -> None:
    """'{num=N}' marker: bind the paragraph to a specific numbering
    instance from the template (preserves per-section bullet indents
    and restart behavior that a single donor can't express)."""
    p_pr = para._p.get_or_add_pPr()
    for old in p_pr.findall(qn("w:numPr")):
        p_pr.remove(old)
    numpr = OxmlElement("w:numPr")
    ilvl = OxmlElement("w:ilvl")
    ilvl.set(qn("w:val"), "0")
    nid = OxmlElement("w:numId")
    nid.set(qn("w:val"), str(num_id))
    numpr.append(ilvl)
    numpr.append(nid)
    # numPr sits early in pPr — before pBdr/spacing/ind.
    for child in p_pr:
        if child.tag.split("}")[-1] in _PPR_AFTER_NUMPR:
            child.addprevious(numpr)
            return
    p_pr.append(numpr)


# pPr children that must come AFTER w:ind — ind is inserted before
# the first of these (and after w:spacing when present).
_PPR_AFTER_IND = {
    "contextualSpacing", "mirrorIndents", "suppressOverlap", "jc",
    "textDirection", "textAlignment", "textboxTightWrap", "outlineLvl",
    "divId", "cnfStyle", "rPr", "sectPr", "pPrChange",
}


def _set_numpr_el(para, numpr_el) -> None:
    """Insert a donated w:numPr element (ruleset path) at the
    schema-correct position — same slot _set_numpr builds into."""
    p_pr = para._p.get_or_add_pPr()
    for old in p_pr.findall(qn("w:numPr")):
        p_pr.remove(old)
    numpr = copy.deepcopy(numpr_el)
    for child in p_pr:
        if child.tag.split("}")[-1] in _PPR_AFTER_NUMPR:
            child.addprevious(numpr)
            return
    p_pr.append(numpr)


def _set_para_ind(para, ind: dict) -> None:
    """Apply a '{ind …}' marker's attrs as direct w:ind on para."""
    p_pr = para._p.get_or_add_pPr()
    el = p_pr.find(qn("w:ind"))
    if el is None:
        el = OxmlElement("w:ind")
        for child in p_pr:
            if child.tag.split("}")[-1] in _PPR_AFTER_IND:
                child.addprevious(el)
                break
        else:
            p_pr.append(el)
    for attr, value in ind.items():
        el.set(qn(f"w:{attr}"), str(value))


_PPR_AFTER_NUMPR = {
    "pBdr", "shd", "tabs", "suppressAutoHyphens", "kinsoku", "wordWrap",
    "overflowPunct", "topLinePunct", "autoSpaceDE", "autoSpaceDN",
    "bidi", "adjustRightInd", "snapToGrid", "spacing", "ind",
    "contextualSpacing", "mirrorIndents", "suppressOverlap", "jc",
    "textDirection", "textAlignment", "textboxTightWrap", "outlineLvl",
    "divId", "cnfStyle", "rPr", "sectPr", "pPrChange",
}


def _set_para_mark(para, mark: dict) -> None:
    """'{pm …}' marker: paragraph-mark run props (w:pPr/w:rPr) — the
    pilcrow's size/font, which sets the line height of otherwise
    empty paragraphs (blank-line spacing in the source doc)."""
    p_pr = para._p.get_or_add_pPr()
    rpr = p_pr.find(qn("w:rPr"))
    if rpr is None:
        rpr = OxmlElement("w:rPr")
        p_pr.append(rpr)  # rPr is last in pPr
    if mark.get("name"):
        # rFonts precedes sz in rPr schema order — insert before the
        # first size element (or at the top after any rStyle).
        fonts = OxmlElement("w:rFonts")
        fonts.set(qn("w:ascii"), mark["name"])
        fonts.set(qn("w:hAnsi"), mark["name"])
        anchor = rpr.find(qn("w:sz"))
        if anchor is not None:
            anchor.addprevious(fonts)
        else:
            rpr.insert(0, fonts)
    if mark.get("size"):
        try:
            val = str(int(round(float(mark["size"]) * 2)))
            for tag in ("w:sz", "w:szCs"):
                el = OxmlElement(tag)
                el.set(qn("w:val"), val)
                rpr.append(el)
        except ValueError:
            pass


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


def _hr_run_element(color: str, run_xml=None):
    """w:r for the {hr,c=…} marker — the resume's thin page-width
    divider rule. When the template donated a shape run (Word's
    mc:AlternateContent with DrawingML + VML fallback), clone it and
    recolor; docx-preview renders only the VML, so the fallback must
    come along. Otherwise synthesize a DrawingML-only shape."""
    shape_id = next(_HR_ID)
    if run_xml is not None:
        run = copy.deepcopy(run_xml)
        for el in run.iter():
            if el.tag.endswith("}srgbClr"):
                el.set("val", color)
            elif el.tag.endswith("}rect"):
                el.set("fillcolor", f"#{color.lower()}")
            elif el.tag.endswith("}docPr"):
                el.set("id", str(shape_id))
                el.set("name", f"Shape{shape_id}")
        return run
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
        "<wps:cNvSpPr/><wps:spPr>"
        '<a:xfrm><a:off x="0" y="0"/><a:ext cx="6858000" cy="19080"/>'
        "</a:xfrm><a:prstGeom prst=\"rect\"><a:avLst/></a:prstGeom>"
        f'<a:solidFill><a:srgbClr val="{color}"/></a:solidFill>'
        '<a:ln w="0"><a:noFill/></a:ln></wps:spPr>'
        "<wps:style><a:lnRef idx=\"0\"/><a:fillRef idx=\"0\"/>"
        "<a:effectRef idx=\"0\"/><a:fontRef idx=\"minor\"/>"
        "</wps:style><wps:bodyPr/>"
        "</wps:wsp></a:graphicData></a:graphic>"
        '<wp14:sizeRelH relativeFrom="page">'
        "<wp14:pctWidth>100000</wp14:pctWidth></wp14:sizeRelH>"
        "</wp:inline></w:drawing></w:r>"
    )


def _add_runs(para, text: str, rpr_xml, hr_run_xml=None, all_caps: bool = False) -> None:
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
        if all_caps:
            run.font.all_caps = True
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
                target.append(
                    _hr_run_element(objects[idx][1], hr_run_xml)
                )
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
        if not raw:
            continue
        attrs = []
        if size is not None and size != base_size:
            attrs.append(f"s={size:g}")
        if name is not None and name != base_font:
            attrs.append(f"f={name}")
        if color is not None and color != base_color:
            attrs.append(f"c={color}")
        if not raw.strip():
            # Whitespace-only: attrs matter (font metrics set the line
            # box), emphasis is invisible — emit attrs, never **/**.
            if attrs:
                parts.append("{" + ",".join(attrs) + "}" + raw + "{/}")
            else:
                parts.append(raw)
            continue
        # Whitespace stays INSIDE the markers — a bare space run would
        # regen unformatted and its font metrics inflate the line box.
        inner = raw
        if bold:
            inner = f"**{inner}**"
        if italic:
            inner = f"*{inner}*"
        if attrs:
            inner = "{" + ",".join(attrs) + "}" + inner + "{/}"
        parts.append(inner)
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


# Paragraph-spacing attrs exported as '{sp b=… a=… l=… lr=…}' line
# prefixes when the paragraph's direct w:spacing deviates from its
# style's — regen reapplies them so hand-tuned gaps (e.g. the heading
# space-before) survive the round-trip.
_SPACING_ATTRS = (
    ("before", "b"),
    ("after", "a"),
    ("line", "l"),
    ("lineRule", "lr"),
)


def _spacing_marker(para) -> str:
    """'{sp …}' prefix for direct spacing that differs from the
    paragraph style's effective spacing, else ''."""
    p_pr = para._p.pPr
    if p_pr is None:
        return ""
    direct = p_pr.find(qn("w:spacing"))
    if direct is None:
        return ""
    style_el = getattr(para.style, "element", None)
    style_ppr = (
        style_el.find(qn("w:pPr")) if style_el is not None else None
    )
    style_sp = (
        style_ppr.find(qn("w:spacing"))
        if style_ppr is not None
        else None
    )
    diffs = []
    for attr, short in _SPACING_ATTRS:
        dv = direct.get(qn(f"w:{attr}"))
        sv = style_sp.get(qn(f"w:{attr}")) if style_sp is not None else None
        if dv is not None and dv != sv:
            diffs.append(f"{short}={dv}")
    return "{sp " + " ".join(diffs) + "} " if diffs else ""


# w:ind attrs exported as '{ind s=… e=… h=… f=…}' when the paragraph's
# direct indent deviates from its style's — hand-tuned margins like
# the contact lines' right indent would otherwise be lost.
_IND_ATTRS = ("start", "end", "hanging", "firstLine", "left", "right")
_IND_SHORT = {
    "start": "s", "end": "e", "hanging": "h", "firstLine": "f",
    "left": "l", "right": "r",
}


def _ind_marker(para) -> str:
    """'{ind …}' prefix for direct indentation that differs from the
    paragraph style's effective indent, else ''."""
    p_pr = para._p.pPr
    if p_pr is None:
        return ""
    direct = p_pr.find(qn("w:ind"))
    if direct is None:
        return ""
    style_el = getattr(para.style, "element", None)
    style_ppr = (
        style_el.find(qn("w:pPr")) if style_el is not None else None
    )
    style_ind = (
        style_ppr.find(qn("w:ind"))
        if style_ppr is not None
        else None
    )
    diffs = []
    for attr in _IND_ATTRS:
        dv = direct.get(qn(f"w:{attr}"))
        sv = style_ind.get(qn(f"w:{attr}")) if style_ind is not None else None
        if dv is not None and dv != sv:
            diffs.append(f"{_IND_SHORT[attr]}={dv}")
    return "{ind " + " ".join(diffs) + "} " if diffs else ""


def _pm_marker(para) -> str:
    """'{pm …}' prefix carrying the paragraph mark's size/font for
    paragraphs with no text runs — the pilcrow alone sets the line
    height of blank lines, so its direct formatting must round-trip
    or empty-paragraph gaps drift."""
    if para._p.findall(f".//{qn('w:t')}"):
        return ""
    p_pr = para._p.pPr
    if p_pr is None:
        return ""
    rpr = p_pr.find(qn("w:rPr"))
    if rpr is None:
        return ""
    parts = []
    sz = rpr.find(qn("w:sz"))
    if sz is not None:
        try:
            parts.append(f"s={int(sz.get(qn('w:val'))) / 2:g}")
        except (TypeError, ValueError):
            pass
    fonts = rpr.find(qn("w:rFonts"))
    if fonts is not None:
        name = fonts.get(qn("w:ascii")) or fonts.get(qn("w:hAnsi"))
        if name:
            parts.append(f"f={name}")
    return "{pm " + " ".join(parts) + "} " if parts else ""


def docx_to_markdown(path: Path) -> str:
    """Serialize a .docx resume into the markdown dialect
    markdown_to_docx() consumes: '# ' title, '## ' sections, '- '
    bullets, '**'/'*' inline emphasis, [text](url) links, {hr}
    rules, :::cols fences for multi-column sections, {pagebreak}
    markers, and '{sp …}' line prefixes for direct paragraph spacing.
    Used by the profile-page editor so hand edits round-trip back
    into a formatted .docx."""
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
            sp = _spacing_marker(para)
            pm = _pm_marker(para)
            ind = _ind_marker(para)
            num = ""
            nid = _num_id(para)
            if _is_bullet_paragraph(para) and nid not in (None, "0"):
                num = f"{{num={nid}}} "
            is_carrier = props is not None and j == len(sect_paras) - 1
            if not text:
                # Carrier paragraphs' spacing is reproduced by the
                # generated sectPr paragraph — skip their blank line.
                if not (is_carrier and structural):
                    sect_lines.append((sp + pm + ind + num).rstrip())
                continue
            if i < first_heading:
                # Header block: first line is the name/title, rest are
                # contact/tagline lines — markdown_to_docx maps them
                # positionally onto the template's header donors.
                if not titled:
                    sect_lines.append(f"{sp}{pm}{ind}# {text}")
                    titled = True
                else:
                    sect_lines.append(f"{sp}{pm}{ind}{text}")
            elif _is_heading_paragraph(para):
                sect_lines.append(f"{sp}{pm}{ind}## {text}")
            elif _is_bullet_paragraph(para):
                sect_lines.append(f"{sp}{pm}{ind}{num}- {text}")
            else:
                sect_lines.append(f"{sp}{pm}{ind}{text}")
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


# Bullet glyphs in w:lvlText often live in the Unicode Private Use
# Area because they belong to the Symbol font (e.g. U+F0B7). Browsers
# have no Symbol font, so docx-preview renders them as tofu — swap
# them for real Unicode in the preview copy only (Word/LibreOffice
# render the originals fine).
_PUA_GLYPHS = {
    "\uf0b7": "\u2022",  # Symbol bullet
    "\uf0a7": "\u00a7",
    "\uf075": "\u2013",
    "\uf0fc": "\u2713",
    "\uf0d8": "\u2013",
}
_LVL_TEXT_RE = re.compile(r'(<w:lvlText w:val=")([^"]*)(")')


def _preview_numbering(data: bytes) -> bytes:
    """Rewrite word/numbering.xml inside the preview docx, mapping
    Private-Use-Area bullet glyphs to Unicode equivalents."""
    try:
        src = zipfile.ZipFile(io.BytesIO(data))
        if "word/numbering.xml" not in src.namelist():
            return data
        numbering = src.read("word/numbering.xml").decode("utf-8")

        def _sub(m: re.Match) -> str:
            val = "".join(
                _PUA_GLYPHS.get(c, "•" if "\uf000" <= c <= "\uf0ff" else c)
                for c in m.group(2)
            )
            return m.group(1) + val + m.group(3)

        fixed = _LVL_TEXT_RE.sub(_sub, numbering)
        if fixed == numbering:
            return data
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst:
            for item in src.infolist():
                content = src.read(item.filename)
                if item.filename == "word/numbering.xml":
                    content = fixed.encode("utf-8")
                dst.writestr(item, content)
        return out.getvalue()
    except Exception:
        return data


def preview_bytes(path: Path) -> bytes:
    """Copy of the docx sanitized for browser preview: pageBreakBefore
    and lastRenderedPageBreak hints removed so stale manual breaks
    don't fragment pagination. Mid-document sectPr carriers are kept —
    docx-preview ignores section break *type* (nextPage/continuous) and
    only splits pages on page-size changes or explicit breaks, so
    column sections still render inline via CSS column-count. The
    stored file is untouched — render-only derivative."""
    doc = Document(str(path))
    for para in doc.paragraphs:
        p_pr = para._p.pPr
        if p_pr is not None:
            for el in p_pr.findall(qn("w:pageBreakBefore")):
                p_pr.remove(el)
            sect = p_pr.find(qn("w:sectPr"))
            if sect is not None:
                # Section-break carrier paragraphs are structurally
                # empty but still occupy a full line height in the
                # browser renderer — collapse them to a hairline so
                # they don't read as dead whitespace around column
                # sections. The sectPr itself stays for layout.
                for el in list(para._p.findall(qn("w:r"))):
                    para._p.remove(el)
                for el in p_pr.findall(qn("w:spacing")):
                    p_pr.remove(el)
                r_pr = p_pr.find(qn("w:rPr"))
                if r_pr is None:
                    r_pr = OxmlElement("w:rPr")
                    p_pr.append(r_pr)
                for tag in ("w:sz", "w:szCs"):
                    for el in r_pr.findall(qn(tag)):
                        r_pr.remove(el)
                    sz = OxmlElement(tag)
                    sz.set(qn("w:val"), "2")
                    r_pr.append(sz)
        for el in para._p.findall(f".//{qn('w:lastRenderedPageBreak')}"):
            el.getparent().remove(el)
        # Empty spacer paragraphs render at the parent's ~16px line
        # height in docx-preview regardless of their paragraph mark's
        # actual font size — Word sizes them by the mark. Inject a
        # zero-width run carrying the mark's size so blank lines keep
        # their real (often much smaller) height.
        if not para.text.strip() and not any(
            para._p.findall(f".//{qn(tag)}")
            for tag in (
                "w:drawing", "w:pict", "w:br", "w:cr", "w:sym",
                "w:tab", "w:noBreakHyphen", "w:softHyphen",
                "w:hyperlink", "w:fldSimple", "w:instrText", "w:sdt",
            )
        ):
            p_pr = para._p.pPr
            mark_rpr = (
                p_pr.find(qn("w:rPr")) if p_pr is not None else None
            )
            sz_el = (
                mark_rpr.find(qn("w:sz"))
                if mark_rpr is not None
                else None
            )
            if sz_el is not None:
                val = sz_el.get(qn("w:val"))
                run = OxmlElement("w:r")
                rpr = OxmlElement("w:rPr")
                # White color doubles as a CSS hook: the preview
                # stylesheet shrinks the paragraph's strut for runs
                # that are only this invisible spacer.
                color = OxmlElement("w:color")
                color.set(qn("w:val"), "FFFFFF")
                rpr.append(color)
                for tag in ("w:sz", "w:szCs"):
                    e = OxmlElement(tag)
                    e.set(qn("w:val"), val)
                    rpr.append(e)
                run.append(rpr)
                t = OxmlElement("w:t")
                t.text = "\u200b"
                t.set(
                    "{http://www.w3.org/XML/1998/namespace}space",
                    "preserve",
                )
                run.append(t)
                para._p.append(run)
    buf = io.BytesIO()
    doc.save(buf)
    return _preview_numbering(buf.getvalue())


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
    """Empty hairline paragraph carrying a sectPr — reproduces the
    template's section-break carrier paragraphs ({pagebreak}, :::cols
    open/close) without injecting a full blank line of dead vertical
    space."""
    style, _rpr = donors["body_donor"]
    para = tpl.add_paragraph(style=style or None)
    _set_para_spacing(
        para, {"before": "0", "after": "0", "line": "20", "lineRule": "exact"}
    )
    _set_para_mark(para, {"size": "1"})
    sect = _sect_for_spec(donors, spec)
    if sect is not None:
        para._p.get_or_add_pPr().append(sect)


# {hr,c=…} shape token inside paragraph text.
_HR_TOKEN_RE = re.compile(r"\{hr(?:,c=([0-9A-Fa-f]{6}))?\}")


def _plain_key(text: str) -> str:
    """Normalize a markdown line's text for format-donor matching —
    strips the docx dialect's markup ({…}…{/} spans, {hr} tokens,
    emphasis, link targets) leaving comparable plain text."""
    return " ".join(_strip_markup(text).split()).lower()


def _strip_markup(text: str) -> str:
    """Remove docx-dialect markup preserving exact characters —
    position-preserving counterpart to _plain_key (no case/space
    normalization) for diff alignment."""
    t = re.sub(r"\{[^{}]*\}(.*?)\{/}", r"\1", text)
    t = re.sub(r"\{hr(?:,c=[0-9A-Fa-f]{6})?\}", "", t)
    t = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", t)
    t = t.replace("**", "")
    t = re.sub(r"\*([^*\n]+?)\*", r"\1", t)
    return t


def _strip_emphasis(text: str) -> str:
    """Drop **/* emphasis markers while keeping link targets and {…}…{/}
    attr spans — applied before wrapping a line in a borrowed dominant
    format so the line's own markers can't nest into literal output."""
    t = text.replace("**", "")
    return re.sub(r"\*([^*\n]+?)\*", r"\1", t)


_MARKUP_TOKEN_RE = re.compile(r"\{[^{}]*\}")
_LINK_RE = re.compile(r"\[([^\]]*)\]\(([^)]*)\)")


def _parse_marked(text: str) -> list:
    """Parse dialect-marked text into a node tree:
    ('text', s) | ('span', open, close, children) | ('atomic', plain, raw).
    Spans nest; links and {hr} shapes are atomic (all-or-nothing in a
    transplanted range)."""
    nodes: list = []
    buf: list = []
    i, n = 0, len(text)

    def flush() -> None:
        if buf:
            nodes.append(("text", "".join(buf)))
            buf.clear()

    while i < n:
        ch = text[i]
        if ch == "{":
            m = _MARKUP_TOKEN_RE.match(text, i)
            if m is None:
                buf.append(ch)
                i += 1
                continue
            tok = m.group(0)
            if tok == "{/}":
                i += len(tok)
                continue
            if tok.startswith("{hr"):
                flush()
                nodes.append(("atomic", "", tok))
                i += len(tok)
                continue
            close = text.find("{/}", m.end())
            if close == -1:
                buf.append(tok)
                i = m.end()
                continue
            flush()
            nodes.append(
                (
                    "span",
                    tok,
                    "{/}",
                    _parse_marked(text[m.end() : close]),
                )
            )
            i = close + 3
            continue
        if ch == "*":
            dbl = text[i : i + 2] == "**"
            mark = "**" if dbl else "*"
            close = text.find(mark, i + len(mark))
            if close == -1:
                buf.append(mark)
                i += len(mark)
                continue
            flush()
            nodes.append(
                (
                    "span",
                    mark,
                    mark,
                    _parse_marked(text[i + len(mark) : close]),
                )
            )
            i = close + len(mark)
            continue
        if ch == "[":
            m = _LINK_RE.match(text, i)
            if m:
                flush()
                # Label may itself contain markers — strip them for
                # the plain-text contribution, keep raw for emit.
                nodes.append(
                    ("atomic", _strip_markup(m.group(1)), m.group(0))
                )
                i = m.end()
                continue
            buf.append(ch)
            i += 1
            continue
        buf.append(ch)
        i += 1
    flush()
    return nodes


def _plain_len(node) -> int:
    kind = node[0]
    if kind == "text":
        return len(node[1])
    if kind == "atomic":
        return len(node[1])
    return sum(_plain_len(c) for c in node[3])


def _emit_node(node, a: int, b: int, base: int) -> str:
    """Emit the marked source for plain-char range [a,b) of this node
    (base = node's plain offset in the whole line)."""
    kind = node[0]
    if kind == "text":
        return node[1][a - base : b - base]
    if kind == "atomic":
        if a <= base and b >= base + len(node[1]):
            return node[2]
        return node[1][a - base : b - base]
    # span: re-open/close around whatever overlap survives
    inner = "".join(
        _emit_node_span_children(node[3], a - base, b - base)
    )
    return node[1] + inner + node[2] if inner else ""


def _emit_node_span_children(children, a: int, b: int) -> list:
    out = []
    pos = 0
    for child in children:
        plen = _plain_len(child)
        s, e = pos, pos + plen
        pos = e
        if e <= a or s >= b:
            continue
        out.append(_emit_node(child, max(a, s), min(b, e), s))
    return out


def _emit_range(nodes, a: int, b: int) -> str:
    return "".join(_emit_node_span_children(nodes, a, b))


def _word_spans(plain: str):
    """(words, start_offsets) — word tokens with char offsets for
    mapping diff blocks back to character ranges."""
    words = plain.split()
    offsets = []
    pos = 0
    for w in words:
        idx = plain.find(w, pos)
        offsets.append(idx)
        pos = idx + len(w)
    return words, offsets


def _merge_marked(ref_nodes, ref_plain: str, out_plain: str) -> str:
    """Re-apply the reference line's markers to an edited version of
    the same line: word-level diff, master's markup survives on equal
    regions, edited regions emit plain text. Every output character is
    emitted exactly once — inter-word spaces ride along with the
    preceding block."""
    ref_words, ref_off = _word_spans(ref_plain)
    out_words, out_off = _word_spans(out_plain)
    if not ref_words or not out_words:
        return out_plain
    n_out = len(out_words)

    def out_end(j: int) -> int:
        # Char offset just past word j's trailing spaces (start of
        # the next word, or end of line).
        return out_off[j] if j < n_out else len(out_plain)

    matcher = difflib.SequenceMatcher(
        None, ref_words, out_words, autojunk=False
    )
    parts = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if j1 >= j2:
            continue  # pure delete — nothing to emit
        block_end = out_end(j2)
        if tag == "equal":
            a = ref_off[i1]
            b = ref_off[i2 - 1] + len(ref_words[i2 - 1])
            parts.append(_emit_range(ref_nodes, a, b))
            # Trailing spaces belong to the output's own text.
            word_end = out_off[j2 - 1] + len(out_words[j2 - 1])
            parts.append(out_plain[word_end:block_end])
        else:
            parts.append(out_plain[out_off[j1] : block_end])
    return "".join(parts)


def _format_reference(md: str):
    """Index a docx_to_markdown serialization so markdown_to_docx can
    borrow each matching line's props and inline markers — tailored
    resumes keep clean markdown while unchanged lines render with the
    master's exact formatting. Returns (entries, hr_after, cols)."""
    from collections import deque

    entries: dict = {}
    fuzzy: dict = {}
    fuzzy_seq: list = []
    hr_after: dict = {}
    cols_regions: list = []
    in_cols = None
    prev_key = prev_kind = None
    for kind, text, props in _md_blocks(md):
        if kind == "cols_open":
            in_cols = {
                "keys": [],
                "keyset": set(),
                "open": text.strip(),
                "pagebreak": prev_kind == "pagebreak",
            }
            prev_key = prev_kind = None
            continue
        if kind == "cols_close":
            if in_cols is not None:
                cols_regions.append(in_cols)
            in_cols = None
            continue
        if kind == "pagebreak":
            prev_key = prev_kind = "pagebreak"
            continue
        if kind == "body" and _HR_TOKEN_RE.fullmatch(text.strip()):
            if prev_kind == "heading":
                hr_after[prev_key] = (props, text.strip())
            prev_key = prev_kind = None
            continue
        key = _plain_key(text)
        entries.setdefault((kind, key), deque()).append((props, text))
        plain = _strip_markup(text)
        entry = {
            "kind": kind,
            "key": key,
            "props": props,
            "text": text,
            "plain": plain,
            "node": _parse_marked(text),
            "words": plain.split(),
            "used": False,
        }
        fuzzy.setdefault(kind, []).append(entry)
        fuzzy_seq.append(entry)
        if in_cols is not None:
            in_cols["keys"].append(key)
            in_cols["keyset"].add(key)
        if text.strip():
            prev_key, prev_kind = key, kind
        else:
            prev_key = prev_kind = None
    return entries, hr_after, cols_regions, fuzzy, fuzzy_seq


def _dominant_marker(nodes) -> tuple[str, str]:
    """(open, close) marker pair for the line's dominant inline
    format — the span signature covering the most text. Used to dress
    a fully rewritten line in the reference's prevailing run format."""
    from collections import Counter

    sigs: Counter = Counter()

    def walk(ns, opens):
        for nd in ns:
            if nd[0] == "text":
                if nd[1].strip():
                    sigs[tuple(opens)] += len(nd[1])
            elif nd[0] == "span":
                walk(nd[3], opens + [(nd[1], nd[2])])

    walk(nodes, [])
    if not sigs:
        return "", ""
    opens = sigs.most_common(1)[0][0]
    return "".join(o for o, _ in opens), "".join(
        c for _, c in reversed(opens)
    )


def _fuzzy_match(fuzzy_list, out_plain: str):
    """Best same-kind reference line for an edited output line —
    word-level similarity with a length prefilter. Returns the entry
    or None."""
    out_words = out_plain.split()
    if not out_words:
        return None
    best, best_ratio = None, 0.0
    for e in fuzzy_list:
        if e["used"]:
            continue
        lp, lo = len(e["plain"]), len(out_plain)
        if abs(lp - lo) > 0.6 * max(lp, lo):
            continue
        ratio = difflib.SequenceMatcher(
            None, e["words"], out_words, autojunk=False
        ).ratio()
        if ratio > best_ratio:
            best, best_ratio = e, ratio
    return best if best_ratio >= 0.5 else None


def _borrow_formats(blocks, ref):
    """Rewrite output blocks adopting the reference's props + marked
    text wherever the plain content matches — exactly, or via
    segment-level marker transplant for edited lines — re-insert {hr}
    shape lines after their headings, page breaks before column
    regions, and :::cols fences around matched column content.

    Lines the LLM rewrote wholesale still sit at the same structural
    position, so unmatched blocks fall back to positional alignment
    against the unused reference lines (copying paragraph props and
    wrapping the new text in the reference's dominant run format),
    then to inheriting the nearest preceding same-kind line's format —
    inserted bullets look identical to their siblings."""
    entries, hr_after, cols_regions, fuzzy, fuzzy_seq = ref
    content_kinds = {"title", "header", "heading", "bullet", "body"}
    out = []
    matched: set[int] = set()
    synthetic: set[int] = set()
    pos_keys: dict[int, str] = {}
    for kind, text, props in blocks:
        if kind in ("cols_open", "cols_close", "pagebreak"):
            out.append((kind, text, props))
            continue
        key = _plain_key(text)
        matched_key = key
        dq = entries.get((kind, key))
        if dq:
            props, text = dq.popleft()
            matched.add(len(out))
            for e in fuzzy.get(kind, ()):
                if not e["used"] and e["props"] is props:
                    e["used"] = True
                    break
        else:
            cand = _fuzzy_match(fuzzy.get(kind, ()), _strip_markup(text))
            if cand is not None:
                cand["used"] = True
                merged = _merge_marked(
                    cand["node"], cand["plain"], _strip_markup(text)
                )
                props, text, matched_key = (
                    cand["props"],
                    merged,
                    cand["key"],
                )
                matched.add(len(out))
        out.append((kind, text, props))
        if kind == "heading" and matched_key in hr_after:
            hprops, htext = hr_after[matched_key]
            synthetic.add(len(out))
            matched.add(len(out))
            out.append(("body", htext, hprops))

    # Positional fallback: align the full block sequences by
    # (kind, plain-key) — exact matches anchor the alignment, so a
    # rewritten line lands in a 'replace' region beside its true
    # structural counterpart. Borrow that counterpart's paragraph
    # props and wrap the new text in its dominant run format.
    out_seq = [
        (i, k, _plain_key(t))
        for i, (k, t, _p) in enumerate(out)
        if k in content_kinds and i not in synthetic
    ]
    if out_seq:
        sm = difflib.SequenceMatcher(
            None,
            [(k, key) for _i, k, key in out_seq],
            [(e["kind"], e["key"]) for e in fuzzy_seq],
            autojunk=False,
        )
        for tag, i1, i2, j1, j2 in sm.get_opcodes():
            if tag == "equal":
                pairs = list(zip(range(i1, i2), range(j1, j2)))
                for a, b in pairs:
                    i, kind, _key = out_seq[a]
                    if i in matched:
                        continue
                    e = fuzzy_seq[b]
                    open_m, close_m = _dominant_marker(e["node"])
                    out[i] = (
                        kind,
                        open_m + _strip_emphasis(out[i][1]) + close_m
                        if open_m
                        else out[i][1],
                        e["props"],
                    )
                    matched.add(i)
                    pos_keys[i] = e["key"]
            elif tag == "replace":
                # Each unmatched output line claims the nearest
                # compatible reference slot at/after the cursor —
                # blank-vs-text and kind mismatches are skipped.
                # A line that finds no compatible slot does NOT
                # consume the cursor, so a later line can still
                # claim it.
                b = j1
                for a in range(i1, i2):
                    i, kind, _key = out_seq[a]
                    if i in matched:
                        continue
                    k = b
                    while k < j2:
                        e = fuzzy_seq[k]
                        if (
                            e["kind"] == kind
                            and bool(out[i][1].strip())
                            == bool(e["plain"].strip())
                        ):
                            break
                        k += 1
                    if k >= j2:
                        continue
                    e = fuzzy_seq[k]
                    open_m, close_m = _dominant_marker(e["node"])
                    out[i] = (
                        kind,
                        open_m + _strip_emphasis(out[i][1]) + close_m
                        if open_m
                        else out[i][1],
                        e["props"],
                    )
                    matched.add(i)
                    pos_keys[i] = e["key"]
                    b = k + 1

    # Inserted lines (no positional counterpart) inherit the format of
    # the nearest preceding same-kind line in the same section —
    # section headings reset the sibling context.
    final: list = []
    last_fmt: dict = {}
    for i, blk in enumerate(out):
        kind, text, props = blk
        if kind in ("title", "heading"):
            last_fmt.clear()
        if (
            kind in content_kinds
            and i not in matched
            and text.strip()
            and kind in last_fmt
        ):
            prev_text, prev_props = last_fmt[kind]
            open_m, close_m = _dominant_marker(_parse_marked(prev_text))
            blk = (
                kind,
                open_m + _strip_emphasis(text) + close_m if open_m else text,
                prev_props,
            )
            matched.add(i)
        final.append(blk)
        if kind in content_kinds and blk[1].strip():
            last_fmt[kind] = (blk[1], blk[2])
    out = final

    # Backward pass: lines inserted at a section's start have no
    # preceding sibling — inherit from the next same-kind line instead.
    next_fmt: dict = {}
    for i in range(len(out) - 1, -1, -1):
        kind, text, props = out[i]
        if kind in ("title", "heading"):
            next_fmt.clear()
        if (
            kind in content_kinds
            and i not in matched
            and text.strip()
            and kind in next_fmt
        ):
            prev_text, prev_props = next_fmt[kind]
            open_m, close_m = _dominant_marker(_parse_marked(prev_text))
            out[i] = (
                kind,
                open_m + _strip_emphasis(text) + close_m if open_m else text,
                prev_props,
            )
            matched.add(i)
        if kind in content_kinds and out[i][1].strip():
            next_fmt[kind] = (out[i][1], out[i][2])

    # {hr} rules after positionally-matched headings.
    if pos_keys:
        with_hr: list = []
        for i, blk in enumerate(out):
            with_hr.append(blk)
            if blk[0] == "heading" and pos_keys.get(i) in hr_after:
                hprops, htext = hr_after[pos_keys[i]]
                with_hr.append(("body", htext, hprops))
        out = with_hr

    used = [False] * len(cols_regions)
    for idx, (kind, text, props) in enumerate(out):
        if kind not in content_kinds or not text.strip():
            continue
        key = _plain_key(text)
        for ri, region in enumerate(cols_regions):
            if used[ri] or key not in region["keyset"]:
                continue
            # Extend the match forward while keys stay in the region.
            j = idx
            while (
                j < len(out)
                and out[j][0] in content_kinds
                and out[j][1].strip()
                and _plain_key(out[j][1]) in region["keyset"]
            ):
                j += 1
            if j - idx >= 3:
                inserts = []
                if region.get("pagebreak"):
                    inserts.append(("pagebreak", "", {}))
                inserts.append(("cols_open", region["open"], {}))
                out[idx:idx] = inserts
                j += len(inserts)
                out[j:j] = [("cols_close", "", {})]
                used[ri] = True
            break
    return out


def _add_table(tpl: Document, rows: list[list[str]], spec=None) -> None:
    """Markdown table → real w:tbl. Header row bold; thin borders;
    equal column widths. `spec` is an optional resume_style.RoleSpec
    donating run formatting to cell text."""
    if not rows:
        return
    ncols = max(len(r) for r in rows)
    tbl = tpl.add_table(rows=len(rows), cols=ncols)
    tbl.autofit = True
    # Borders via tblBorders — templates rarely carry a table style.
    tbl_pr = tbl._tbl.tblPr
    borders = OxmlElement("w:tblBorders")
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        el = OxmlElement(f"w:{edge}")
        el.set(qn("w:val"), "single")
        el.set(qn("w:sz"), "4")
        el.set(qn("w:color"), "auto")
        borders.append(el)
    tbl_pr.append(borders)
    rpr = copy.deepcopy(spec.rpr) if spec is not None and spec.rpr is not None else None
    for ri, row in enumerate(rows):
        for ci in range(ncols):
            cell = tbl.cell(ri, ci)
            cell.text = ""
            para = cell.paragraphs[0]
            text = row[ci] if ci < len(row) else ""
            run = para.add_run(_strip_markup(text) if text else "")
            if rpr is not None:
                run._r.get_or_add_rPr()
                for child in list(rpr):
                    run._r.rPr.append(copy.deepcopy(child))
            if ri == 0:
                run.bold = True


def markdown_to_docx(
    md_text: str,
    template_path: Path,
    neutral_donors: bool = False,
    format_reference: str | None = None,
    ruleset=None,
) -> bytes:
    """Build a .docx from tailored Markdown, styled by the master
    resume template. Falls back to Normal styling for anything the
    template can't donate.

    neutral_donors=True drops every donor's direct run formatting so
    paragraph styles plus markdown markers ('**', '*', '{…}…{/}') are
    the sole source of run appearance — used by the profile resume
    editor where docx_to_markdown emitted full-fidelity markers.

    format_reference (a docx_to_markdown serialization of the same
    template) lets clean markdown borrow each matching line's props
    and inline markers — the legacy per-line transplant path.

    ruleset (a resume_style.Ruleset) maps markdown structure onto
    semantic roles harvested from the template — deterministic, no
    content matching required; preferred for LLM-generated resumes."""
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

    if ruleset is not None:
        from app.services.resume_style import styled_blocks

        blocks = styled_blocks(md_text, ruleset)
    else:
        blocks = list(_md_blocks(md_text))
    if format_reference:
        blocks = _borrow_formats(
            blocks, _format_reference(format_reference)
        )

    def role_spec(props: dict):
        """(style_name, rpr, spacing, ind, numpr_el) for a styled
        block — ruleset path only."""
        role = props.get("role", "body")
        if role == "contact":
            ci = props.get("contact_i", 0)
            pool = ruleset.contact or [ruleset.roles["contact"]]
            spec = pool[min(ci, len(pool) - 1)]
        else:
            spec = ruleset.roles.get(role) or ruleset.roles["body"]
        rpr = (
            copy.deepcopy(spec.rpr) if spec.rpr is not None else None
        )
        return spec.style, rpr, spec.spacing, spec.ind, spec.numpr

    table_spec = ruleset.roles.get("table") if ruleset is not None else None
    header_idx = 0
    pending_cols: dict | None = None
    has_content = False
    last_was_sect_break = False
    saw_cols_close = False
    for kind, text, props in blocks:
        if kind == "table":
            _add_table(tpl, props.get("rows", []), table_spec)
            has_content = True
            last_was_sect_break = False
            continue
        if kind == "cols_open":
            m = _COLS_OPEN_RE.match(text.strip())
            if m:
                # OOXML sectPr terminates the section ending at its
                # carrier paragraph. Close the preceding 1-column
                # section before entering columns so header/summary
                # content is not pulled into the multi-column layout.
                if has_content and not last_was_sect_break:
                    _carrier_para(tpl, donors, {"type": "continuous", "cols": 1})
                    last_was_sect_break = True
                pending_cols = {
                    "cols": int(m.group(1)),
                    "space": m.group(2),
                }
            continue
        if kind == "cols_close":
            if pending_cols is not None:
                _carrier_para(tpl, donors, {"type": "continuous", **pending_cols})
                pending_cols = None
                last_was_sect_break = True
                saw_cols_close = True
            continue
        if kind == "pagebreak":
            _carrier_para(tpl, donors, {"type": "nextPage"})
            last_was_sect_break = True
            continue
        # Title (# line) and header (pre-section plain lines) share the
        # positional header donors — '# Name' consumes donor[0] just
        # like the template's first paragraph.
        spec_spacing = spec_ind = spec_numpr = None
        if ruleset is not None and props.get("role"):
            style, rpr, spec_spacing, spec_ind, spec_numpr = role_spec(
                props
            )
        elif kind in ("title", "header"):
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
        if kind == "bullet":
            if props.get("num"):
                _set_numpr(para, props["num"])
            elif spec_numpr is not None:
                _set_numpr_el(para, spec_numpr)
            elif donors["numpr_xml"] is not None:
                p_pr = para._p.get_or_add_pPr()
                p_pr.append(copy.deepcopy(donors["numpr_xml"]))
        spacing = props.get("spacing") or spec_spacing
        ind = props.get("ind") or spec_ind
        if spacing:
            _set_para_spacing(para, spacing)
        if ind:
            _set_para_ind(para, ind)
        if props.get("mark"):
            _set_para_mark(para, props["mark"])
        if props.get("keep_next"):
            para.paragraph_format.keep_with_next = True
        _add_runs(
            para,
            text,
            rpr,
            donors.get("hr_run_xml"),
            all_caps=bool(props.get("all_caps")),
        )
        has_content = True
        last_was_sect_break = False

    if pending_cols is not None:
        # Unclosed :::cols fence — close it so the section break still
        # lands rather than silently dropping the column request.
        _carrier_para(
            tpl, donors, {"type": "continuous", **pending_cols}
        )
        saw_cols_close = True

    if saw_cols_close:
        # Ensure the trailing document section resumes continuously in
        # 1 column on the same page after a multi-column region.
        body_sect = body.find(qn("w:sectPr"))
        if body_sect is not None:
            _set_sect_type(body_sect, "continuous")
            _set_sect_cols(body_sect, 1, None)

    buf = io.BytesIO()
    tpl.save(buf)
    return buf.getvalue()


# Gentle, proportional compaction levels used when a tailored DOCX
# slightly overflows its target page count (e.g. 1-6 lines onto page 3).
# Never shrinks font sizes or alters column layout; only tightens
# vertical gaps and top/bottom page margins within readable bounds.
_COMPACT_LEVELS = (
    # (gap_scale, line_scale, min_margin_twips, margin_scale)
    (0.75, 0.96, 648, 0.90),  # level 1: gentle vertical gap + 0.45" min margin
    (0.55, 0.92, 576, 0.80),  # level 2: firmer vertical gap + 0.40" min margin
)


def compact_docx_vertical(docx_bytes: bytes, level: int = 1) -> bytes:
    """Return a copy of docx_bytes with gently tightened vertical spacing
    and top/bottom margins to pull minor page-count overflows back within
    the target page limit without altering font sizes or columns."""
    idx = max(0, min(level - 1, len(_COMPACT_LEVELS) - 1))
    gap_scale, line_scale, min_margin, margin_scale = _COMPACT_LEVELS[idx]

    doc = Document(io.BytesIO(docx_bytes))
    for para in doc.paragraphs:
        p_pr = para._p.pPr
        if p_pr is None:
            continue
        sp = p_pr.find(qn("w:spacing"))
        if sp is None:
            continue
        for attr in ("before", "after"):
            raw = sp.get(qn(f"w:{attr}"))
            if raw is None:
                continue
            try:
                val = int(raw)
                if val > 0:
                    sp.set(qn(f"w:{attr}"), str(max(0, int(round(val * gap_scale)))))
            except ValueError:
                pass
        line_raw = sp.get(qn("w:line"))
        rule = sp.get(qn("w:lineRule")) or "auto"
        if line_raw is not None and rule == "auto":
            try:
                lv = int(line_raw)
                if lv > 200:
                    sp.set(qn("w:line"), str(max(200, int(round(lv * line_scale)))))
            except ValueError:
                pass

    # Tighten top/bottom margins gently across all sectPr elements
    # (paragraph carriers + body sectPr) so pagination stays consistent.
    for sect in doc.element.body.iter(qn("w:sectPr")):
        pg_mar = sect.find(qn("w:pgMar"))
        if pg_mar is None:
            continue
        for edge in ("top", "bottom"):
            raw = pg_mar.get(qn(f"w:{edge}"))
            if raw is None:
                continue
            try:
                val = int(raw)
                if val > min_margin:
                    pg_mar.set(
                        qn(f"w:{edge}"),
                        str(max(min_margin, int(round(val * margin_scale)))),
                    )
            except ValueError:
                pass

    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()
