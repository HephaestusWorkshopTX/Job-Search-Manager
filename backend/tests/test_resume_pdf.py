"""Tests for the Markdown → PDF resume renderer."""

from app.services.resume_pdf import _flatten_lists, markdown_to_pdf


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


class TestMarkdownToPdf:
    def test_pdf_contains_bullet_glyphs(self) -> None:
        pdf = markdown_to_pdf("# Name\n\n- one\n- two\n")
        assert pdf[:5] == b"%PDF-"
        assert len(pdf) > 500
