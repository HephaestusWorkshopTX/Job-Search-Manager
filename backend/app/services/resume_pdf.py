"""Resume → PDF bytes.

Preferred path (when a .docx master template and LibreOffice are
available): render the tailored .docx via resume_docx + resume_style,
then convert THAT exact .docx to PDF via headless LibreOffice so the
PDF matches the DOCX's fonts, spacing, colors, rules, and multi-column
layout 1:1.

Fallback paths (when no .docx master or no LibreOffice binary exists):
- ruleset fpdf2 renderer (uses resume_style.styled_blocks)
- legacy markdown → HTML → fpdf2.write_html
"""

from __future__ import annotations

import hashlib
import io
import logging
import math
import os
import re
import shutil
import subprocess
import tempfile
from functools import lru_cache
from pathlib import Path
from xml.sax.saxutils import escape as xml_escape

import markdown
from fpdf import FPDF

from app.services.resume_docx import (
    _LINK_RE,
    _MARKUP_TOKEN_RE,
    _HR_TOKEN_RE,
    _parse_attrs,
    _parse_marked,
)

log = logging.getLogger(__name__)

_ASSETS = Path(__file__).resolve().parent.parent / "assets"

_BULLET_RE = re.compile(r"^\s*[-*•]\s+(.*\S)\s*$")
_ORDERED_RE = re.compile(r"^\s*(\d+)[.)]\s+(.*\S)\s*$")

_MARGIN = 12.7  # mm = 0.5"
_LINE_PT = 1.15  # leading multiplier
_PT_TO_MM = 25.4 / 72.0

_WORD_NUMBERS = {
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
}
_TARGET_PAGES_RE = re.compile(
    r"\b(\d+|one|two|three|four)\s+pages?\b", re.IGNORECASE
)


def parse_target_pages(length_limit: str | None) -> int | None:
    """Extract a numeric page budget from a length directive like
    '2 pages' or 'one page', or None when unspecified / word-based."""
    if not length_limit:
        return None
    m = _TARGET_PAGES_RE.search(length_limit)
    if not m:
        return None
    tok = m.group(1).lower()
    if tok in _WORD_NUMBERS:
        return _WORD_NUMBERS[tok]
    try:
        n = int(tok)
        return n if 1 <= n <= 10 else None
    except ValueError:
        return None


def _soffice_binary() -> str | None:
    return shutil.which("soffice") or shutil.which("libreoffice")


def libreoffice_available() -> bool:
    return _soffice_binary() is not None


def pdf_page_count(pdf_bytes: bytes) -> int:
    """Count pages in a PDF byte buffer using pypdf."""
    from pypdf import PdfReader

    return len(PdfReader(io.BytesIO(pdf_bytes)).pages)


def docx_to_pdf(docx_bytes: bytes, timeout: float = 30.0) -> bytes:
    """Convert .docx bytes to .pdf bytes using headless LibreOffice.

    Uses an isolated temporary user profile and fontconfig pointing at
    the bundled app/assets fonts so concurrent requests and read-only
    $HOME containers succeed reliably with matching typography.
    """
    binary = _soffice_binary()
    if not binary:
        raise FileNotFoundError(
            "LibreOffice (soffice) is not installed on this host"
        )
    with tempfile.TemporaryDirectory(prefix="resume-pdf-") as tmp:
        tmp_path = Path(tmp)
        docx_path = tmp_path / "resume.docx"
        docx_path.write_bytes(docx_bytes)
        profile_uri = (tmp_path / "lo_profile").as_uri()
        fc_cache = tmp_path / "fc_cache"
        fc_cache.mkdir()
        fonts_conf = tmp_path / "fonts.conf"
        fonts_conf.write_text(
            '<?xml version="1.0"?>\n'
            '<!DOCTYPE fontconfig SYSTEM "urn:fontconfig:fonts.dtd">\n'
            "<fontconfig>\n"
            '  <include ignore_missing="yes">/etc/fonts/fonts.conf</include>\n'
            f"  <dir>{xml_escape(str(_ASSETS))}</dir>\n"
            f"  <cachedir>{xml_escape(str(fc_cache))}</cachedir>\n"
            "</fontconfig>\n",
            encoding="utf-8",
        )
        env = {
            **os.environ,
            "HOME": str(tmp_path),
            "FONTCONFIG_FILE": str(fonts_conf),
        }
        cmd = [
            binary,
            f"-env:UserInstallation={profile_uri}",
            "--headless",
            "--norestore",
            "--nofirststartwizard",
            "--convert-to",
            "pdf",
            "--outdir",
            str(tmp_path),
            str(docx_path),
        ]
        res = subprocess.run(
            cmd,
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        pdf_path = tmp_path / "resume.pdf"
        if res.returncode != 0 or not pdf_path.is_file():
            raise RuntimeError(
                f"LibreOffice PDF conversion failed (rc={res.returncode}): "
                f"{(res.stderr or res.stdout or 'no output').strip()}"
            )
        pdf_bytes = pdf_path.read_bytes()
        if not pdf_bytes.startswith(b"%PDF-"):
            raise RuntimeError(
                "LibreOffice produced invalid PDF output (missing %PDF header)"
            )
        return pdf_bytes


@lru_cache(maxsize=16)
def _render_bundle_cached(
    md_hash: str,
    md_text: str,
    template_str: str,
    mtime_ns: int,
    target_pages: int | None,
) -> tuple[bytes, bytes | None]:
    """Build tailored .docx and (when LibreOffice is available) its
    exact converted .pdf, applying up to 2 gentle vertical-spacing
    compaction passes when the document slightly overflows target_pages."""
    from app.services import resume_docx, resume_style

    template_path = Path(template_str)
    ruleset = resume_style.ruleset_for(template_path)
    docx_bytes = resume_docx.markdown_to_docx(
        md_text, template_path, ruleset=ruleset
    )
    if not libreoffice_available():
        return docx_bytes, None

    pdf_bytes = docx_to_pdf(docx_bytes)
    if target_pages is not None:
        pages = pdf_page_count(pdf_bytes)
        if pages > target_pages:
            log.info(
                "Tailored resume rendered to %d pages (target %d); "
                "applying gentle vertical compaction",
                pages,
                target_pages,
            )
            best_docx, best_pdf, best_pages = docx_bytes, pdf_bytes, pages
            for level in (1, 2):
                cand_docx = resume_docx.compact_docx_vertical(docx_bytes, level=level)
                cand_pdf = docx_to_pdf(cand_docx)
                cand_pages = pdf_page_count(cand_pdf)
                if cand_pages < best_pages:
                    best_docx, best_pdf, best_pages = cand_docx, cand_pdf, cand_pages
                if cand_pages <= target_pages:
                    log.info(
                        "Tailored resume compacted to %d page(s) at level %d",
                        cand_pages,
                        level,
                    )
                    break
            docx_bytes, pdf_bytes = best_docx, best_pdf
    return docx_bytes, pdf_bytes


def render_tailored_bundle(
    md_text: str,
    template_path: Path,
    target_pages: int | None = None,
) -> tuple[bytes, bytes | None]:
    """Cached (docx_bytes, pdf_bytes | None) pair so /resume.docx and
    /resume.pdf serve the exact same fitted DOCX and its converted PDF."""
    st = template_path.stat()
    md_hash = hashlib.sha256(md_text.encode("utf-8")).hexdigest()
    return _render_bundle_cached(
        md_hash, md_text, str(template_path), st.st_mtime_ns, target_pages
    )


def _flatten_lists(md_text: str) -> str:
    """fpdf2's write_html doesn't render <ul>/<ol>/<li>, so list
    markers would vanish from the PDF. Emit literal bullet/number
    prefixes as plain paragraph text instead."""
    out = []
    for line in md_text.splitlines():
        m = _BULLET_RE.match(line)
        if m:
            # Two trailing spaces = Markdown hard break, so consecutive
            # flattened bullets stay on separate lines in one paragraph.
            out.append(f"\u2022 {m.group(1)}  ")
            continue
        m = _ORDERED_RE.match(line)
        if m:
            out.append(f"{m.group(1)}. {m.group(2)}  ")
            continue
        out.append(line)
    return "\n".join(out)


def markdown_to_pdf(md_text: str, ruleset=None) -> bytes:
    """Render a Markdown resume to PDF bytes (letter size)."""
    if ruleset is not None:
        return _styled_pdf(md_text, ruleset)
    html = markdown.markdown(_flatten_lists(md_text))
    pdf = _new_pdf()
    pdf.set_font("dejavu", size=10)
    pdf.add_page()
    pdf.write_html(html)
    return bytes(pdf.output())


def _new_pdf() -> FPDF:
    pdf = FPDF(format="letter")
    pdf.add_font("dejavu", "", str(_ASSETS / "DejaVuSans.ttf"))
    pdf.add_font("dejavu", "B", str(_ASSETS / "DejaVuSans-Bold.ttf"))
    pdf.add_font("dejavu", "I", str(_ASSETS / "DejaVuSans-Oblique.ttf"))
    pdf.add_font("dejavu", "BI", str(_ASSETS / "DejaVuSans-BoldOblique.ttf"))
    pdf.add_font("overlock", "", str(_ASSETS / "Overlock-Regular.ttf"))
    pdf.add_font("overlock", "B", str(_ASSETS / "Overlock-Bold.ttf"))
    pdf.add_font("overlock", "I", str(_ASSETS / "Overlock-Italic.ttf"))
    pdf.add_font("overlock", "BI", str(_ASSETS / "Overlock-BoldItalic.ttf"))
    # "Overlock Black" is a distinct weight — closest fpdf mapping is
    # the bold cut of the same family.
    pdf.add_font("overlockblack", "", str(_ASSETS / "Overlock-Black.ttf"))
    pdf.set_auto_page_break(auto=True, margin=_MARGIN)
    return pdf


# ─── Ruleset path ─────────────────────────────────────────────────


def _font_key(spec) -> tuple[str, str]:
    """(family, style) for fpdf — font name → bundled family; Aharoni
    (Microsoft font, not redistributable) approximates to DejaVu."""
    name = (spec.font or "").lower()
    style = ""
    if spec.bold and spec.italic:
        style = "BI"
    elif spec.bold:
        style = "B"
    elif spec.italic:
        style = "I"
    if "overlock black" in name:
        return "overlockblack", ""
    if "overlock" in name:
        return "overlock", style
    return "dejavu", style


def _hex_rgb(color: str | None) -> tuple[int, int, int]:
    if not color:
        return (0, 0, 0)
    c = color.lstrip("#")
    if len(c) != 6:
        return (0, 0, 0)
    return (int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16))


def _twips_to_mm(v: str | None) -> float:
    try:
        return int(v) / 1440 * 25.4 if v else 0.0
    except (TypeError, ValueError):
        return 0.0


def _spec_for(ruleset, props: dict):
    role = props.get("role", "body")
    if role == "contact":
        ci = props.get("contact_i", 0)
        pool = ruleset.contact or [ruleset.roles["contact"]]
        return pool[min(ci, len(pool) - 1)]
    return ruleset.roles.get(role) or ruleset.roles["body"]


def _segments(text: str):
    """Marked text → [(plain, bold, italic, color_hex)] leaf segments.
    Understands **, *, {s=,f=,c=}…{/} spans, [label](url) and {hr}."""
    out: list[tuple[str, bool, bool, str | None]] = []

    def walk(nodes, bold, italic, color):
        for node in nodes:
            kind = node[0]
            if kind == "text":
                if node[1]:
                    out.append((node[1], bold, italic, color))
            elif kind == "atomic":
                plain, raw = node[1], node[2]
                if raw.startswith("{hr"):
                    m = _HR_TOKEN_RE.search(raw)
                    hr_c = m.group(1) if m else None
                    out.append(("\x00HR\x00" + (hr_c or ""), bold, italic, None))
                elif plain:
                    out.append((plain, bold, italic, color))
            else:  # span
                open_tok = node[1]
                b, i, c = bold, italic, color
                if open_tok == "**":
                    b = True
                elif open_tok == "*":
                    i = True
                elif open_tok.startswith("{"):
                    attrs = _parse_attrs(open_tok[1:-1]) or {}
                    if "color" in attrs:
                        c = attrs["color"]
                walk(node[3], b, i, c)

    walk(_parse_marked(text), False, False, None)
    return out


def _char_width_factor(pdf: FPDF) -> float:
    """Average glyph advance as a fraction of font size — used only
    for row-height estimation, so a rough constant suffices."""
    return 0.42


def _est_row_lines(pdf: FPDF, text: str, col_w_mm: float, size_pt: float) -> int:
    plain = re.sub(r"[*{}\[\]()]", "", text)
    if not plain:
        return 1
    pdf.set_font("dejavu", size=size_pt)
    w_mm = pdf.get_string_width(plain) * 25.4 / 72
    return max(1, math.ceil(w_mm / max(col_w_mm - 1.5, 8.0)))


def _line_height_mm(base) -> float:
    size = base.size or 10
    return max(3.5, size * _LINE_PT * _PT_TO_MM)


def _render_inline(pdf: FPDF, text: str, base) -> None:
    """Write marked text with per-segment font/color; {hr} tokens
    become drawn rules on their own line."""
    line_h = _line_height_mm(base)
    for seg_text, bold, italic, color in _segments(text):
        if seg_text.startswith("\x00HR\x00"):
            hr_color = seg_text[5:] or None
            pdf.ln(1.0)
            y = pdf.get_y()
            pdf.set_draw_color(*_hex_rgb(hr_color))
            pdf.set_line_width(0.3)
            pdf.line(pdf.l_margin, y, pdf.w - pdf.r_margin, y)
            pdf.ln(1.5)
            continue
        fam, style = _font_key(base)
        eff_style = style
        if bold and "B" not in eff_style:
            eff_style = "BI" if eff_style == "I" else "B"
        if italic and "I" not in eff_style:
            eff_style = "BI" if eff_style == "B" else "I"
        try:
            pdf.set_font(fam, eff_style, base.size or 10)
        except Exception:
            pdf.set_font("dejavu", eff_style or "", base.size or 10)
        pdf.set_text_color(*_hex_rgb(color) if color else _hex_rgb(base.color))
        pdf.write(line_h, seg_text)


def _block_gap(base) -> float:
    """Line advance after pdf.write(): at least one full line height
    so consecutive paragraphs never collide vertically."""
    return _line_height_mm(base) + 0.6


def _render_table(pdf: FPDF, rows: list[list[str]], spec) -> None:
    if not rows:
        return
    ncols = max(len(r) for r in rows)
    col_w = (pdf.w - pdf.l_margin - pdf.r_margin) / ncols
    size = spec.size or 10
    line_h = size * _LINE_PT * 0.3528  # pt → mm
    for ri, row in enumerate(rows):
        cells = [(row[ci] if ci < len(row) else "") for ci in range(ncols)]
        row_h = max(
            (_est_row_lines(pdf, c, col_w, size) for c in cells),
            default=1,
        ) * line_h + 1.2
        y0 = pdf.get_y()
        for ci, cell in enumerate(cells):
            pdf.set_xy(pdf.l_margin + ci * col_w, y0)
            pdf.set_font("dejavu", "B" if ri == 0 else "", size)
            pdf.set_text_color(*_hex_rgb(spec.color))
            pdf.multi_cell(
                col_w - 1.5, line_h,
                re.sub(r"\*\*|\*", "", cell),
                border=0, new_x="RIGHT", new_y="TOP",
            )
        pdf.set_y(y0 + row_h)
        pdf.ln(0.8)


def _render_cols(pdf: FPDF, items: list[str], num_cols: int, spec) -> None:
    """Traits-style column region → simple grid approximation."""
    usable = pdf.w - pdf.l_margin - pdf.r_margin
    col_w = usable / max(1, num_cols)
    size = spec.size or 10
    line_h = size * _LINE_PT * 0.3528
    per_row = max(1, num_cols)
    for start in range(0, len(items), per_row):
        row_items = items[start : start + per_row]
        y0 = pdf.get_y()
        row_h = max(
            (_est_row_lines(pdf, it, col_w, size) for it in row_items),
            default=1,
        ) * line_h
        for j, item in enumerate(row_items):
            pdf.set_xy(pdf.l_margin + j * col_w, y0)
            fam, style = _font_key(spec)
            pdf.set_font(fam, style, size)
            pdf.set_text_color(*_hex_rgb(spec.color))
            pdf.multi_cell(
                col_w - 1.5, line_h,
                "\u2022 " + re.sub(r"\*\*|\*", "", item),
                border=0, new_x="RIGHT", new_y="TOP",
            )
        pdf.set_y(y0 + row_h)


def _styled_pdf(md_text: str, ruleset) -> bytes:
    from app.services.resume_style import styled_blocks

    blocks = styled_blocks(md_text, ruleset)
    pdf = _new_pdf()
    pdf.add_page()
    pdf.set_margins(_MARGIN, _MARGIN, _MARGIN)
    pdf.set_xy(pdf.l_margin, _MARGIN)

    i = 0
    while i < len(blocks):
        kind, text, props = blocks[i]
        role = props.get("role", "body")
        spec = _spec_for(ruleset, props)

        if kind == "pagebreak":
            pdf.add_page()
            pdf.set_xy(pdf.l_margin, _MARGIN)
            i += 1
            continue
        if kind == "cols_open":
            # Collect col_item bullets until cols_close → grid.
            items = []
            j = i + 1
            num_cols = 2
            m = re.search(r"cols\s+(\d+)", text)
            if m:
                num_cols = int(m.group(1))
            while j < len(blocks) and blocks[j][0] != "cols_close":
                if blocks[j][1].strip():
                    items.append(blocks[j][1])
                j += 1
            _render_cols(pdf, items, num_cols, ruleset.roles.get("col_item") or spec)
            pdf.ln(1.0)
            i = j + 1
            continue
        if kind == "table":
            _render_table(pdf, props.get("rows", []), spec)
            i += 1
            continue

        plain = re.sub(r"[*{}\[\]()]", "", text).strip()
        if not plain and "{hr" not in text:
            # Blank spacer — small gap, matching master's empty
            # paragraphs that carry mark-size spacing.
            pdf.ln(1.6)
            i += 1
            continue

        ind_mm = _twips_to_mm((spec.ind or {}).get("start"))
        pdf.set_x(pdf.l_margin + ind_mm)
        fam, style = _font_key(spec)
        size = spec.size or 10
        try:
            pdf.set_font(fam, style, size)
        except Exception:
            pdf.set_font("dejavu", style, size)
        pdf.set_text_color(*_hex_rgb(spec.color))

        if role == "hr":
            pdf.ln(0.8)
            y = pdf.get_y()
            pdf.set_draw_color(*_hex_rgb(ruleset.hr_color))
            pdf.set_line_width(0.3)
            pdf.line(pdf.l_margin, y, pdf.w - pdf.r_margin, y)
            pdf.ln(1.6)
        else:
            prefix = "\u2022 " if kind == "bullet" else ""
            out_text = text.upper() if props.get("all_caps") else text
            _render_inline(pdf, prefix + out_text, spec)
            pdf.ln(_block_gap(spec))
        i += 1
    return bytes(pdf.output())
