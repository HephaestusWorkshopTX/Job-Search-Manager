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


class TestLayoutRegressionClasses:
    """Structural regression tests for multi-column isolation, blank-line
    bloat, un-prefixed names, Heading-1 skills lines, and all-caps heads."""

    def test_cols_isolates_preceding_header_and_summary(self, tmp_path) -> None:
        from docx.oxml.ns import qn

        p = tmp_path / "master.docx"
        _master(p)
        rs = extract_ruleset(p)
        md = (
            "Jane Doe\n"
            "jane@example.com | 555-0100\n\n"
            "Systems engineer summary paragraph.\n\n"
            "Trait A | Trait B | Trait C | Trait D\n\n"
            "### Experience\n\n"
            "**Senior Engineer**\n"
            "*Acme Corp • 2020 – Present*\n"
            "- Delivered systems\n"
        )
        data = resume_docx.markdown_to_docx(md, p, ruleset=rs)
        out = Document(__import__("io").BytesIO(data))
        sects = []
        for idx, para in enumerate(out.paragraphs):
            p_pr = para._p.pPr
            sect = p_pr.find(qn("w:sectPr")) if p_pr is not None else None
            if sect is not None:
                sects.append((idx, resume_docx._sect_props_el(sect)))
        # Must close the 1-col header+summary section BEFORE the N-col section
        assert len(sects) >= 2
        assert sects[0][1]["cols"] == 1
        assert sects[1][1]["cols"] >= 2
        assert sects[1][1]["type"] == "continuous"
        # First column section break sits AFTER summary and BEFORE first trait
        texts = [para.text.strip() for para in out.paragraphs]
        summary_i = next(i for i, t in enumerate(texts) if "summary paragraph" in t)
        trait_i = next(i for i, t in enumerate(texts) if t == "Trait A")
        assert summary_i < sects[0][0] < trait_i < sects[1][0]
        # Trailing body sectPr resumes continuously in 1 column
        body_sect = out.element.body.find(qn("w:sectPr"))
        body_props = resume_docx._sect_props_el(body_sect)
        assert body_props["type"] == "continuous"
        assert body_props["cols"] == 1

    def test_unprefixed_first_line_gets_name_role(self, ruleset) -> None:
        md = "Alex Rivera\nEngineer | Builder\nalex@example.com\n\n### Experience\n"
        blocks = styled_blocks(md, ruleset)
        assert blocks[0][2]["role"] == "name"
        assert blocks[0][1] == "Alex Rivera"
        assert blocks[1][2]["role"] == "contact"
        assert blocks[1][2]["contact_i"] == 0

    def test_bare_markdown_blank_lines_do_not_bloat_blocks(self, ruleset) -> None:
        md = (
            "# Alex Rivera\n\n\n"
            "### Skills\n\n"
            "**Category A**\nValue A\n\n"
            "**Category B**\nValue B\n"
        )
        blocks = styled_blocks(md, ruleset)
        empty_body = [
            b for b in blocks
            if b[0] == "body" and not b[1].strip() and b[2].get("role") != "hr"
        ]
        assert empty_body == []

    def test_skills_heading1_lines_do_not_pollute_subhead(self, tmp_path) -> None:
        from docx.shared import Twips

        doc = Document()
        doc.add_paragraph("Alex Rivera")
        doc.add_paragraph("alex@example.com")
        doc.add_paragraph("EXPERIENCE", style="Heading 1")
        jt = doc.add_paragraph("Lead Engineer")
        jt.runs[0].font.size = Pt(14)
        meta = doc.add_paragraph("Acme Corp • 2020 – Present")
        meta.runs[0].font.color.rgb = RGBColor(0x04, 0x90, 0x93)
        sub = doc.add_paragraph("Leadership")
        sub.runs[0].bold = True
        sub.runs[0].font.color.rgb = RGBColor(0x04, 0x90, 0x93)
        doc.add_paragraph("Led team", style="List Bullet")
        doc.add_paragraph("SKILLS", style="Heading 1")
        # Skills lines styled as Heading 1 with hanging indent — must stay in skills
        for label, vals in [
            ("Domain A", "Skill 1, Skill 2, Skill 3, Skill 4"),
            ("Domain B", "Skill 5, Skill 6, Skill 7, Skill 8"),
            ("Domain C", "Skill 9, Skill 10, Skill 11, Skill 12"),
        ]:
            lp = doc.add_paragraph(label, style="Heading 1")
            lp.runs[0].bold = True
            vp = doc.add_paragraph(vals, style="Heading 1")
            vp.paragraph_format.left_indent = Twips(360)
            vp.paragraph_format.first_line_indent = Twips(-360)
            vp.runs[0].font.color.rgb = RGBColor(0x04, 0x90, 0x93)
        p = tmp_path / "skills_h1.docx"
        doc.save(p)

        rs = extract_ruleset(p)
        assert rs.section_all_caps is True
        # Subhead must not inherit the 360-twip skills_value indent
        assert (rs.roles["subhead"].ind or {}).get("start") != "360"
        # skills_value normalizes hanging == start to hanging=0
        assert (rs.roles["skills_value"].ind or {}).get("hanging") == "0"
        # Non-bold job_title in master stays non-bold (no default bold override)
        assert rs.roles["job_title"].bold is False

    def test_section_all_caps_propagates_to_docx(self, tmp_path, ruleset) -> None:
        from docx.oxml.ns import qn

        p = tmp_path / "master.docx"
        _master(p)
        data = resume_docx.markdown_to_docx(_MD, p, ruleset=ruleset)
        out = Document(__import__("io").BytesIO(data))
        exp = next(para for para in out.paragraphs if para.text.strip() == "Experience")
        assert exp.runs[0]._r.rPr is not None
        assert exp.runs[0]._r.rPr.find(qn("w:caps")) is not None

    def test_pipe_contact_and_link_lines_never_become_columns(self, ruleset) -> None:
        md = (
            "# Alex Rivera\n"
            "Biomedical Engineer | Data Scientist | Software Engineer\n"
            "(555) 014-8920 | alex@example.com | Denver Metro Area\n"
            "linkedin.com/in/alexrivera | portfolio.example/alex | github.com/ExampleOrg\n\n"
            "### Professional Summary\n"
            "Experienced systems engineer.\n\n"
            "---\n\n"
            "Trait A | Trait B | Trait C | Trait D\n"
        )
        blocks = styled_blocks(md, ruleset)
        # Contact/link/tagline lines must NOT be wrapped in cols_open/cols_close
        cols_opens = [i for i, b in enumerate(blocks) if b[0] == "cols_open"]
        assert len(cols_opens) == 1
        assert blocks[cols_opens[0] + 1][1] == "Trait A"
        # Header lines stay intact as name + contact roles
        header_texts = [t for _k, t, p in blocks if p.get("role") in ("name", "contact", "body")][:4]
        assert any("alex@example.com" in t for t in header_texts)
        assert any("github.com/ExampleOrg" in t for t in header_texts)
        # Stray decorative '---' between summary and traits is dropped
        hr_blocks = [i for i, b in enumerate(blocks) if b[2].get("role") == "hr"]
        assert len(hr_blocks) == 1  # only the heading's automatic rule

    def test_plain_meta_and_full_entry_subheads_with_dates_and_locations(
        self, ruleset
    ) -> None:
        md = (
            "# Alex Rivera\n"
            "alex@example.com\n\n"
            "### Experience\n\n"
            "**Principal Systems Engineer**\n"
            "Acme Medical Labs • Aug 2020 – May 2025 • Austin, TX\n"
            "- Built validation pipelines\n\n"
            "**Graduate Research Assistant** • Example University • Chicago, IL • Aug 2017 – May 2018\n"
            "- Built imaging tools\n\n"
            "### Education\n\n"
            "**PhD Systems Engineering** • Example University • Austin, TX • Aug 2018 – May 2025\n"
            "**BS Biomedical Engineering** • Example Tech • Chicago, IL • Aug 2013 – May 2018\n"
        )
        blocks = styled_blocks(md, ruleset)
        by_substr = {
            sub: next(p for _k, t, p in blocks if sub in t)
            for sub in (
                "Principal Systems Engineer",
                "Acme Medical Labs",
                "Graduate Research Assistant",
                "PhD Systems Engineering",
            )
        }
        assert by_substr["Principal Systems Engineer"]["role"] == "job_title"
        assert by_substr["Acme Medical Labs"]["role"] == "meta"
        assert by_substr["Graduate Research Assistant"]["role"] == "subhead"
        assert by_substr["Graduate Research Assistant"].get("keep_next") is True
        assert by_substr["PhD Systems Engineering"]["role"] == "subhead"
        # Education entry not followed by a bullet does not chain keep_next
        assert by_substr["PhD Systems Engineering"].get("keep_next") is None

    def test_plain_text_headings_titles_and_skills_without_markdown_markers(
        self, ruleset
    ) -> None:
        md = (
            "Alex Rivera\n"
            "Biomedical Engineer | Software Engineer\n"
            "(555) 014-8920 | alex@example.com | Denver Metro Area\n"
            "PROFESSIONAL SUMMARY\n"
            "Systems engineer with ten years of applied experience.\n\n"
            "PROFESSIONAL EXPERIENCE\n"
            "Principal Engineer\n"
            "Acme Medical Labs • Aug 2020 – May 2025 • Austin, TX\n"
            "Leadership\n"
            "- Led cross-functional project plans\n\n"
            "EDUCATION\n"
            "MS Computer Science • Example Tech • Chicago, IL • Aug 2015 – May 2018\n\n"
            "SKILLS\n"
            "Technical Writing, Project Management & Regulatory\n"
            "Requirements Specifications, Risk Registers, Validation Readiness\n"
            "Publications\n"
            "3 peer-reviewed publications -> portfolio.example/alex\n"
        )
        blocks = styled_blocks(md, ruleset)
        by_substr = {
            sub: next(p for _k, t, p in blocks if sub in t)
            for sub in (
                "Alex Rivera",
                "PROFESSIONAL SUMMARY",
                "PROFESSIONAL EXPERIENCE",
                "Principal Engineer",
                "Acme Medical Labs",
                "Leadership",
                "MS Computer Science",
                "Technical Writing, Project Management",
                "Requirements Specifications",
                "Publications",
                "3 peer-reviewed publications",
            )
        }
        assert by_substr["Alex Rivera"]["role"] == "name"
        assert by_substr["PROFESSIONAL SUMMARY"]["role"] == "section"
        assert by_substr["PROFESSIONAL EXPERIENCE"]["role"] == "section"
        assert by_substr["Principal Engineer"]["role"] == "job_title"
        assert by_substr["Acme Medical Labs"]["role"] == "meta"
        assert by_substr["Leadership"]["role"] == "subhead"
        assert by_substr["MS Computer Science"]["role"] == "subhead"
        assert by_substr["Technical Writing, Project Management"]["role"] == "skills_label"
        assert by_substr["Requirements Specifications"]["role"] == "skills_value"
        assert by_substr["Publications"]["role"] == "skills_label"
        assert by_substr["3 peer-reviewed publications"]["role"] == "skills_value"

    def test_bold_all_caps_section_headings_recognized(self, ruleset) -> None:
        md = (
            "# Alex Rivera\n"
            "alex@example.com\n\n"
            "**COMMUNITY & PUBLIC SERVICE**\n"
            "- Organized events\n\n"
            "**EDUCATION**\n"
            "- BS Computer Science\n\n"
            "**SKILLS**\n"
            "* **Clinical Research:** REDCap, Trials\n"
        )
        blocks = styled_blocks(md, ruleset)
        sections = [t for k, t, p in blocks if k == "heading" and p.get("role") == "section"]
        assert sections == ["COMMUNITY & PUBLIC SERVICE", "EDUCATION", "SKILLS"]

    def test_label_prefixed_and_bullet_separated_traits_become_columns(
        self, ruleset
    ) -> None:
        md = (
            "# Alex Rivera\n"
            "alex@example.com\n\n"
            "**PROFESSIONAL SUMMARY**\n"
            "Systems engineer.\n\n"
            "*Core Competencies:* Adaptive Innovation | Servant Leadership | "
            "Systems Mindset | Regulatory Compliance | Technical Mentorship\n\n"
            "**PROFESSIONAL EXPERIENCE**\n"
            "- Delivered projects\n"
        )
        blocks = styled_blocks(md, ruleset)
        cols_opens = [i for i, b in enumerate(blocks) if b[0] == "cols_open"]
        assert len(cols_opens) == 1
        col_items = [
            t for _k, t, p in blocks if p.get("role") == "col_item"
        ]
        assert col_items[0] == "Adaptive Innovation"
        assert len(col_items) == 5
