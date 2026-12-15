"""Ruleset-based resume rendering: role extraction from a master
docx, markdown→role classification, and docx/pdf export paths."""

from pathlib import Path

import pytest
from docx import Document
from docx.shared import Pt, RGBColor

from app.services import resume_docx, resume_pdf
from app.services.resume_style import (
    extract_ruleset,
    ruleset_for,
    styled_blocks,
)


def _master(path: Path) -> None:
    """Synthetic master exercising every role: header, section+hr,
    job title + meta, subheads, bullets, skills label/value, cols."""
    doc = Document()
    doc.add_paragraph("Jane Doe")
    doc.add_paragraph("jane@x.com | 555-0000")
    doc.add_paragraph("Austin, TX")
    doc.add_paragraph("SUMMARY", style="Heading 1")
    doc.add_paragraph("Engineer with ten years of experience.")
    # hr shape para (empty text + drawing rect)
    hr = doc.add_paragraph()
    hr._p.append(
        __import__("docx.oxml", fromlist=["parse_xml"]).parse_xml(
            '<w:r xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
            ' xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"'
            ' xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"'
            ' xmlns:wps="http://schemas.microsoft.com/office/word/2010/wordprocessingShape">'
            "<w:drawing><wp:inline><a:graphic><a:graphicData>"
            '<wps:wsp><wps:spPr><a:prstGeom prst="rect"/>'
            '<a:solidFill><a:srgbClr val="3C7A7B"/></a:solidFill>'
            "</wps:spPr></wps:wsp></a:graphicData></a:graphic>"
            "</wp:inline></w:drawing></w:r>"
        )
    )
    doc.add_paragraph("EXPERIENCE", style="Heading 1")
    jt = doc.add_paragraph("Senior Engineer")
    jt.runs[0].bold = True
    jt.runs[0].font.size = Pt(14)
    meta = doc.add_paragraph("Acme Corp • Austin, TX • 2020 – Present")
    meta.runs[0].font.color.rgb = RGBColor(0x04, 0x90, 0x93)
    doc.add_paragraph("Built pipelines", style="List Bullet")
    doc.add_paragraph("Shipped features", style="List Bullet")
    sub = doc.add_paragraph("Leadership")
    sub.runs[0].bold = True
    sub.runs[0].font.color.rgb = RGBColor(0x04, 0x90, 0x93)
    doc.add_paragraph("Led team of 5", style="List Bullet")
    doc.add_paragraph("SKILLS", style="Heading 1")
    lbl = doc.add_paragraph("Clinical Research")
    lbl.runs[0].bold = True
    val = doc.add_paragraph("REDCap, Clinical Trials, Telehealth")
    val.paragraph_format.left_indent = Pt(18)
    val.runs[0].font.color.rgb = RGBColor(0x04, 0x90, 0x93)
    doc.save(path)


@pytest.fixture()
def ruleset(tmp_path):
    p = tmp_path / "master.docx"
    _master(p)
    return extract_ruleset(p)


_MD = """# Jane Doe
jane@x.com | 555-0000

Systems engineer with a decade of experience.

### Experience

**Senior Engineer**
*Acme Corp • Austin, TX*
- Built pipelines
- Shipped features

*Leadership*
- Led team of 5

### Skills

* **Clinical Research:** REDCap, Clinical Trials, Telehealth

---

| Skill | Level |
| --- | --- |
| Python | Expert |
"""


class TestExtractRuleset:
    def test_roles_populated(self, ruleset) -> None:
        for role in (
            "name", "section", "job_title", "meta", "subhead",
            "body", "bullet", "skills_label", "skills_value", "hr",
        ):
            assert role in ruleset.roles
        assert ruleset.roles["job_title"].size == 14
        assert ruleset.roles["section"].bold

    def test_hr_color_and_rule(self, ruleset) -> None:
        assert ruleset.hr_color == "3C7A7B"
        assert ruleset.section_rule is True

    def test_contact_positional(self, ruleset) -> None:
        # name + 2 contact lines in the fixture header
        assert len(ruleset.contact) == 2

    def test_ruleset_for_caches(self, tmp_path) -> None:
        p = tmp_path / "m.docx"
        _master(p)
        a = ruleset_for(p)
        assert ruleset_for(p) is a  # same mtime → cached instance


class TestStyledBlocks:
    def test_role_assignment(self, ruleset) -> None:
        blocks = styled_blocks(_MD, ruleset)
        roles = [p.get("role") for _k, _t, p in blocks]
        assert "name" in roles
        assert "section" in roles
        assert "job_title" in roles
        assert "meta" in roles
        assert "skills_label" in roles
        assert "skills_value" in roles
        assert "table" in roles

    def test_skills_bullet_splits_label_value(self, ruleset) -> None:
        blocks = styled_blocks(_MD, ruleset)
        texts = [t for _k, t, _p in blocks]
        assert any("Clinical Research" in t for t in texts)
        assert any(t.startswith("REDCap") for t in texts)

    def test_hr_before_heading_deduped(self, ruleset) -> None:
        blocks = styled_blocks(_MD, ruleset)
        # '---' before '### Skills' region boundary must not double
        # with the section's own rule — count hr blocks around skills.
        hr_positions = [
            i for i, (_k, _t, p) in enumerate(blocks)
            if p.get("role") == "hr"
        ]
        # Fixture has no '---' before a heading except the table tail;
        # at minimum no two hr blocks may be adjacent.
        for a, b in zip(hr_positions, hr_positions[1:]):
            assert b - a > 1

    def test_markdown_table_parsed(self, ruleset) -> None:
        blocks = styled_blocks(_MD, ruleset)
        table = next(b for b in blocks if b[0] == "table")
        assert table[2]["rows"][0] == ["Skill", "Level"]
        assert table[2]["rows"][1] == ["Python", "Expert"]


class TestRulesetDocx:
    def test_roles_apply_formatting(self, tmp_path, ruleset) -> None:
        p = tmp_path / "master.docx"
        _master(p)
        data = resume_docx.markdown_to_docx(_MD, p, ruleset=ruleset)
        doc = Document(__import__("io").BytesIO(data))
        by_text = {para.text.strip(): para for para in doc.paragraphs}
        jt = by_text.get("Senior Engineer")
        assert jt is not None
        size = jt.runs[0].font.size
        assert size is not None and abs(size.pt - 14) < 0.5
        assert jt.runs[0].bold
        # Table rendered as real w:tbl
        assert len(doc.tables) == 1
        assert doc.tables[0].rows[0].cells[0].text == "Skill"

    def test_hr_rule_present(self, tmp_path, ruleset) -> None:
        p = tmp_path / "master.docx"
        _master(p)
        data = resume_docx.markdown_to_docx(_MD, p, ruleset=ruleset)
        xml = __import__("zipfile").ZipFile(__import__("io").BytesIO(data))
        doc_xml = xml.read("word/document.xml").decode()
        assert "3C7A7B" in doc_xml.upper()


class TestRulesetPdf:
    def test_pdf_renders_with_ruleset(self, ruleset) -> None:
        pdf = resume_pdf.markdown_to_pdf(_MD, ruleset)
        assert pdf[:5] == b"%PDF-"
        assert len(pdf) > 1000

    def test_pdf_table_and_cols(self, tmp_path, ruleset) -> None:
        p = tmp_path / "master.docx"
        _master(p)
        md = _MD + "\nA | B | C\nD | E | F\n"
        pdf = resume_pdf.markdown_to_pdf(md, ruleset)
        assert pdf[:5] == b"%PDF-"
