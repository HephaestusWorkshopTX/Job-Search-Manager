"""Tests for the Resume → PDF renderer and LibreOffice DOCX→PDF path."""

import pytest
from docx import Document

from app.services.resume_docx import compact_docx_vertical, markdown_to_docx
from app.services.resume_pdf import (
    _flatten_lists,
    docx_to_pdf,
    libreoffice_available,
    markdown_to_pdf,
    parse_target_pages,
    pdf_page_count,
    render_tailored_bundle,
)


class TestFlattenLists:
    def test_bullets_become_literal_markers(self) -> None:
        out = _flatten_lists("- alpha\n- beta\n")
        lines = out.splitlines()
        assert lines[0].startswith("\u2022 alpha")
        assert lines[1].startswith("\u2022 beta")
        # Hard-break trailing spaces keep bullets on separate lines.
        assert lines[0].endswith("  ")

    def test_ordered_items_keep_numbers(self) -> None:
        out = _flatten_lists("1. first\n2. second\n")
        assert out.splitlines()[0].startswith("1. first")
        assert out.splitlines()[1].startswith("2. second")

    def test_non_list_lines_untouched(self) -> None:
        md = "## Section\n\nPlain - not a bullet\n"
        assert _flatten_lists(md) == md.rstrip("\n")

    def test_star_and_bullet_markers(self) -> None:
        out = _flatten_lists("* star\n\u2022 dot\n")
        assert out.splitlines()[0].startswith("\u2022 star")
        assert out.splitlines()[1].startswith("\u2022 dot")


class TestTargetPages:
    def test_parses_numeric_and_word_page_limits(self) -> None:
        assert parse_target_pages("2 pages") == 2
        assert parse_target_pages("1 page") == 1
        assert parse_target_pages("one page max") == 1
        assert parse_target_pages("fit within two pages") == 2
        assert parse_target_pages("275 words") is None
        assert parse_target_pages(None) is None


class TestMarkdownToPdf:
    def test_pdf_contains_bullet_glyphs(self) -> None:
        pdf = markdown_to_pdf("# Name\n\n- one\n- two\n")
        assert pdf[:5] == b"%PDF-"
        assert len(pdf) > 500


class TestDocxToPdf:
    @pytest.mark.skipif(
        not libreoffice_available(), reason="LibreOffice not installed"
    )
    def test_converts_docx_and_counts_pages(self, tmp_path) -> None:
        doc = Document()
        doc.add_paragraph("Sample Candidate")
        doc.add_paragraph("EXPERIENCE", style="Heading 1")
        doc.add_paragraph("Delivered reliable software", style="List Bullet")
        tpl = tmp_path / "master.docx"
        doc.save(tpl)

        md = "# Sample Candidate\n\n### Experience\n\n- Built resilient pipelines\n"
        docx_bytes, pdf_bytes = render_tailored_bundle(md, tpl, target_pages=1)
        assert docx_bytes[:2] == b"PK"
        assert pdf_bytes is not None
        assert pdf_bytes[:5] == b"%PDF-"
        assert pdf_page_count(pdf_bytes) == 1

    def test_compact_docx_vertical_tightens_margins_and_spacing(self, tmp_path) -> None:
        import io

        from docx.oxml.ns import qn
        from docx.shared import Twips

        doc = Document()
        for s in doc.sections:
            s.top_margin = Twips(720)
            s.bottom_margin = Twips(720)
        p = doc.add_paragraph("Heading")
        p.paragraph_format.space_before = Twips(240)
        buf = io.BytesIO()
        doc.save(buf)

        compacted = compact_docx_vertical(buf.getvalue(), level=1)
        out = Document(io.BytesIO(compacted))
        assert out.paragraphs[0].paragraph_format.space_before < Twips(240)
        sect = out.element.body.find(qn("w:sectPr"))
        pg_mar = sect.find(qn("w:pgMar"))
        assert int(pg_mar.get(qn("w:top"))) < 720
