"""Markdown resume → PDF bytes.

LLM output is Markdown; fpdf2's write_html covers the resume subset
(headings, paragraphs, bold/italic, lists). DejaVu Sans is bundled for
full Unicode coverage — core fonts are latin-1 only and choke on the
em-dashes/arrows/bullets resumes are full of.
"""

from pathlib import Path

import markdown
from fpdf import FPDF

_ASSETS = Path(__file__).resolve().parent.parent / "assets"


def markdown_to_pdf(md_text: str) -> bytes:
    """Render a Markdown resume to PDF bytes (letter size, 0.6" margins)."""
    html = markdown.markdown(md_text)
    pdf = FPDF(format="letter")
    pdf.add_font("dejavu", "", str(_ASSETS / "DejaVuSans.ttf"))
    pdf.add_font("dejavu", "B", str(_ASSETS / "DejaVuSans-Bold.ttf"))
    pdf.set_font("dejavu", size=10)
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.add_page()
    pdf.write_html(html)
    return bytes(pdf.output())
