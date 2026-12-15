"""Resume format check + normalize: deterministic docx inconsistency
detection and paragraph/run-level fix application."""

from pathlib import Path

import pytest
from docx import Document
from docx.shared import Pt, RGBColor
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from app.models import UserProfile
from app.services import resume_docx, resume_format


def _inconsistent_docx(path: Path) -> None:
    """Template with deliberate formatting drift in every role."""
    doc = Document()
    doc.add_paragraph("Alex Rivera").runs[0].bold = True
    doc.add_paragraph("alex@example.com")
    doc.add_paragraph("EXPERIENCE", style="Heading 1")
    doc.add_paragraph("Role One").runs[0].bold = True
    doc.add_paragraph("Built things", style="List Bullet")
    doc.add_paragraph("SKILLS")  # all-caps but NOT bold -> body, not heading
    doc.add_paragraph("• manual bullet typed by hand")
    doc.add_paragraph("Body line one")
    drifted = doc.add_paragraph("Drifted body line")
    drifted.runs[0].font.size = Pt(14)
    drifted.runs[0].font.color.rgb = RGBColor(0xFF, 0x00, 0x00)
    doc.save(path)


@pytest.fixture()
def resume_dir(tmp_path, monkeypatch):
    d = tmp_path / "resumes"
    d.mkdir()
    _inconsistent_docx(d / "cv.docx")
    monkeypatch.setattr(resume_docx, "_RESUME_DIR", d)
    monkeypatch.setattr("app.api.profile._RESUME_DIR", d)
    monkeypatch.setattr(
        "app.services.gmail.tokens.account_email", lambda: "me@x.com"
    )
    return d


class TestAnalyzeDocx:
    def test_finds_heading_bullet_and_body_drift(
        self, resume_dir
    ) -> None:
        findings = resume_format.analyze_docx(resume_dir / "cv.docx")
        ids = {f["id"] for f in findings}
        # 'SKILLS' is all-caps non-bold -> body role, not heading, so
        # headings are consistent -> no heading-style finding.
        assert "manual-bullets" in ids
        assert "body-format" in ids
        for f in findings:
            assert f["title"] and f["suggestion"] and f["fix"]["paragraphs"]

    def test_mixed_heading_styles_flagged(self, tmp_path) -> None:
        doc = Document()
        doc.add_paragraph("Name")
        doc.add_paragraph("EXPERIENCE", style="Heading 1")
        h2 = doc.add_paragraph("SKILLS", style="Heading 2")
        h2.runs[0].bold = True
        doc.save(tmp_path / "cv.docx")
        findings = resume_format.analyze_docx(tmp_path / "cv.docx")
        heading = [f for f in findings if f["id"] == "heading-style"]
        assert heading, findings
        assert heading[0]["fix"]["type"] == "set_style"

    def test_clean_docx_has_no_findings(self, tmp_path) -> None:
        doc = Document()
        doc.add_paragraph("Name")
        doc.add_paragraph("EXPERIENCE", style="Heading 1")
        doc.add_paragraph("Did a thing", style="List Bullet")
        doc.add_paragraph("EXPERIENCE", style="Heading 1")
        doc.add_paragraph("Did another", style="List Bullet")
        doc.save(tmp_path / "cv.docx")
        assert resume_format.analyze_docx(tmp_path / "cv.docx") == []


class TestApplyFixes:
    def test_normalize_applies_selected_fixes(self, resume_dir) -> None:
        path = resume_dir / "cv.docx"
        findings = resume_format.analyze_docx(path)
        data, applied = resume_format.apply_fixes(
            path, [f["id"] for f in findings]
        )
        assert applied == len(findings)
        out = Document(__import__("io").BytesIO(data))
        texts = [p.text for p in out.paragraphs]
        # Manual bullet converted: prefix stripped, no "•" remains.
        assert not any(t.strip().startswith("•") for t in texts)
        # Drifted run lost its explicit 14pt/red overrides.
        drifted = next(p for p in out.paragraphs if "Drifted" in p.text)
        assert drifted.runs[0].font.size is None
        assert drifted.runs[0].font.color.rgb is None

    def test_bold_only_differences_are_not_drift(self, tmp_path) -> None:
        """Regression: bold is structural emphasis, not text-format
        drift. Lines differing only by explicit bold/non-bold must not
        produce a body-format finding — neither fix type can reconcile
        a bold-only difference, so flagging it never converges."""
        doc = Document()
        doc.add_paragraph("Name")
        doc.add_paragraph("EXPERIENCE", style="Heading 1")
        for _ in range(3):
            p = doc.add_paragraph()
            p.add_run("Job title").bold = True
            p.add_run(" • Org • Date")
        p = doc.add_paragraph()
        p.add_run("Plain body line").font.bold = False
        p.add_run(" continues here")
        path = tmp_path / "cv.docx"
        doc.save(path)

        findings = resume_format.analyze_docx(path)
        assert not [f for f in findings if f["id"] == "body-format"]

    def test_repeated_signature_is_variant_not_drift(
        self, tmp_path
    ) -> None:
        """Regression: a run format shared by several paragraphs is a
        deliberate sub-style (accent colors, section emphasis), not
        drift. Normalizing it away destroyed intentional design —
        e.g. teal job headers and skills values across a resume."""
        doc = Document()
        doc.add_paragraph("Name")
        doc.add_paragraph("EXPERIENCE", style="Heading 1")
        for _ in range(4):
            p = doc.add_paragraph("Job header line")
            for r in p.runs:
                r.font.size = Pt(10)
                r.font.color.rgb = RGBColor(0x04, 0x90, 0x93)
        for _ in range(4):
            doc.add_paragraph("Plain body line")
        path = tmp_path / "cv.docx"
        doc.save(path)

        findings = resume_format.analyze_docx(path)
        assert not [f for f in findings if f["id"] == "body-format"]

    def test_single_deviant_still_flagged_alongside_variant(
        self, tmp_path
    ) -> None:
        """Variant protection must not shield genuine one-off drift."""
        doc = Document()
        doc.add_paragraph("Name")
        doc.add_paragraph("EXPERIENCE", style="Heading 1")
        for _ in range(4):
            p = doc.add_paragraph("Accent line")
            for r in p.runs:
                r.font.size = Pt(10)
                r.font.color.rgb = RGBColor(0x04, 0x90, 0x93)
        for _ in range(4):
            doc.add_paragraph("Plain body line")
        stray = doc.add_paragraph("One-off drifted line")
        stray.runs[0].font.size = Pt(14)
        path = tmp_path / "cv.docx"
        doc.save(path)

        findings = resume_format.analyze_docx(path)
        body = [f for f in findings if f["id"] == "body-format"]
        assert body, findings
        assert len(body[0]["fix"]["paragraphs"]) == 1

    def test_unknown_fix_ids_apply_nothing(self, resume_dir) -> None:
        data, applied = resume_format.apply_fixes(
            resume_dir / "cv.docx", ["bogus"]
        )
        assert applied == 0


class TestFormatEndpoints:
    def _profile(self, session: Session, filename: str) -> None:
        session.add(UserProfile(email="me@x.com", resume_filename=filename))
        session.commit()

    def test_format_report_409_for_non_docx(
        self, client: TestClient, session: Session, resume_dir
    ) -> None:
        self._profile(session, "cv.pdf")
        resp = client.get("/api/profile/resume/format-report")
        assert resp.status_code == 409

    def test_format_report_returns_findings(
        self, client: TestClient, session: Session, resume_dir
    ) -> None:
        self._profile(session, "cv.docx")
        resp = client.get("/api/profile/resume/format-report")
        assert resp.status_code == 200
        ids = {f["id"] for f in resp.json()["findings"]}
        assert "manual-bullets" in ids

    def test_normalize_endpoint_rewrites_and_reports(
        self, client: TestClient, session: Session, resume_dir
    ) -> None:
        self._profile(session, "cv.docx")
        report = client.get("/api/profile/resume/format-report").json()
        fix_ids = [f["id"] for f in report["findings"]]
        resp = client.post(
            "/api/profile/resume/normalize", json={"fix_ids": fix_ids}
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["applied"] == len(fix_ids)
        # File on disk was rewritten — re-analysis is clean.
        assert body["findings"] == []

    def test_normalize_422_for_unknown_ids(
        self, client: TestClient, session: Session, resume_dir
    ) -> None:
        self._profile(session, "cv.docx")
        resp = client.post(
            "/api/profile/resume/normalize", json={"fix_ids": ["nope"]}
        )
        assert resp.status_code == 422


class TestResumeMarkdown:
    def test_docx_to_markdown_preserves_structure(
        self, resume_dir
    ) -> None:
        md = resume_docx.docx_to_markdown(resume_dir / "cv.docx")
        assert md.startswith("# **Alex Rivera**")
        assert "## EXPERIENCE" in md
        assert "- Built things" in md
        assert "**Role One**" in md
        assert "Drifted body line" in md

    def test_markdown_round_trip_regenerates_docx(
        self, tmp_path
    ) -> None:
        template = tmp_path / "tpl.docx"
        _inconsistent_docx(template)
        md = resume_docx.docx_to_markdown(template)
        edited = md.replace("Built things", "Shipped a pipeline")
        data = resume_docx.markdown_to_docx(edited, template)
        out = tmp_path / "out.docx"
        out.write_bytes(data)
        md2 = resume_docx.docx_to_markdown(out)
        assert "Shipped a pipeline" in md2
        assert "## EXPERIENCE" in md2

    def test_attr_spans_preserve_run_format(
        self, tmp_path
    ) -> None:
        """{s=,f=,c=}…{/} markers round-trip run color/size/font through
        neutral-donor regeneration — the skills-section case where a
        paragraph style's own format differs from the runs'."""
        doc = Document()
        doc.add_paragraph("Name")
        doc.add_paragraph("EXPERIENCE", style="Heading 1")
        p = doc.add_paragraph("Teal label line", style="Heading 1")
        run = p.runs[0]
        run.font.size = Pt(10)
        run.font.color.rgb = RGBColor(0x04, 0x90, 0x93)
        src = tmp_path / "cv.docx"
        doc.save(src)

        md = resume_docx.docx_to_markdown(src)
        assert "{s=10,c=049093}" in md or "c=049093" in md
        data = resume_docx.markdown_to_docx(
            md, src, neutral_donors=True
        )
        out = Document(__import__("io").BytesIO(data))
        para = next(
            p for p in out.paragraphs if "Teal label" in p.text
        )
        run = para.runs[0]
        assert run.font.size is not None and run.font.size.pt == 10
        assert str(run.font.color.rgb) == "049093"

    def test_hyperlink_round_trip(self, tmp_path) -> None:
        """w:hyperlink runs export as [text](url) and regenerate as
        real hyperlinks — para.runs alone would drop them entirely."""
        import io

        from docx.opc.constants import RELATIONSHIP_TYPE as RT
        from docx.oxml import parse_xml
        from docx.oxml.ns import nsdecls, qn

        doc = Document()
        doc.add_paragraph("Name")
        p = doc.add_paragraph("Site: ")
        rid = doc.part.relate_to(
            "https://example.com", RT.HYPERLINK, is_external=True
        )
        hl = parse_xml(
            f'<w:hyperlink {nsdecls("w", "r")} r:id="{rid}"/>'
        )
        hl.append(
            parse_xml(
                f'<w:r {nsdecls("w")}><w:t>example.com</w:t></w:r>'
            )
        )
        p._p.append(hl)
        src = tmp_path / "cv.docx"
        doc.save(src)

        md = resume_docx.docx_to_markdown(src)
        assert "[example.com](https://example.com)" in md

        data = resume_docx.markdown_to_docx(
            md, src, neutral_donors=True
        )
        out = Document(io.BytesIO(data))
        links = [
            el
            for para in out.paragraphs
            for el in para._p.findall(f".//{qn('w:hyperlink')}")
        ]
        assert len(links) == 1
        rel = out.part.rels[links[0].get(qn("r:id"))]
        assert rel.target_ref == "https://example.com"

    def test_section_markers_round_trip(self, tmp_path) -> None:
        """sectPr carriers export as {pagebreak}/:::cols fences and
        regenerate with matching section properties."""
        import io

        from docx.oxml import parse_xml
        from docx.oxml.ns import nsdecls, qn

        doc = Document()
        doc.add_paragraph("Name")
        doc.add_paragraph("SUMMARY", style="Heading 1")
        doc.add_paragraph("Summary text")
        # nextPage carrier, then a 2-col continuous section, then body.
        carrier = doc.add_paragraph()
        carrier._p.get_or_add_pPr().append(
            parse_xml(
                f'<w:sectPr {nsdecls("w")}>'
                '<w:type w:val="nextPage"/>'
                '<w:pgSz w:w="12240" w:h="15840"/>'
                '<w:pgMar w:left="720" w:right="720" w:top="720" '
                'w:bottom="720"/>'
                "</w:sectPr>"
            )
        )
        doc.add_paragraph("WordA", style="List Bullet")
        doc.add_paragraph("WordB", style="List Bullet")
        carrier2 = doc.add_paragraph()
        carrier2._p.get_or_add_pPr().append(
            parse_xml(
                f'<w:sectPr {nsdecls("w")}>'
                '<w:type w:val="continuous"/>'
                '<w:pgSz w:w="12240" w:h="15840"/>'
                '<w:pgMar w:left="720" w:right="720" w:top="720" '
                'w:bottom="720"/>'
                '<w:cols w:num="2" w:space="288" w:equalWidth="1"/>'
                "</w:sectPr>"
            )
        )
        doc.add_paragraph("NEXT", style="Heading 1")
        src = tmp_path / "cv.docx"
        doc.save(src)

        md = resume_docx.docx_to_markdown(src)
        assert "{pagebreak}" in md
        assert ":::cols 2" in md
        assert md.rstrip().endswith("## NEXT") or "## NEXT" in md

        data = resume_docx.markdown_to_docx(
            md, src, neutral_donors=True
        )
        out = Document(io.BytesIO(data))
        props = []
        for para in out.paragraphs:
            p_pr = para._p.pPr
            if p_pr is None:
                continue
            sect = p_pr.find(qn("w:sectPr"))
            if sect is not None:
                props.append(resume_docx._sect_props_el(sect))
        types = {(p["type"], p["cols"]) for p in props}
        assert ("nextPage", 1) in types
        assert ("continuous", 2) in types

    def test_hr_shape_round_trip(self, tmp_path) -> None:
        """{hr,c=…} markers regenerate the thin rule shape."""
        import io

        from docx.oxml.ns import qn

        doc = Document()
        doc.add_paragraph("Name")
        doc.add_paragraph("SECTION", style="Heading 1")
        p = doc.add_paragraph()
        p._p.append(resume_docx._hr_run_element("A0A0A0"))
        doc.add_paragraph("Body text")
        src = tmp_path / "cv.docx"
        doc.save(src)

        md = resume_docx.docx_to_markdown(src)
        assert "{hr,c=A0A0A0}" in md

        data = resume_docx.markdown_to_docx(
            md, src, neutral_donors=True
        )
        out = Document(io.BytesIO(data))
        drawings = [
            el
            for para in out.paragraphs
            for el in para._p.findall(f".//{qn('w:drawing')}")
        ]
        assert len(drawings) == 1
        wsp = drawings[0].find(
            ".//{http://schemas.microsoft.com/office/word/2010/"
            "wordprocessingShape}wsp"
        )
        # Word's own shape order — a stray nvSpPr made Word drop the
        # shape entirely (invisible divider lines).
        assert wsp.find(
            "{http://schemas.microsoft.com/office/word/2010/"
            "wordprocessingShape}nvSpPr"
        ) is None
        assert wsp.find(
            "{http://schemas.microsoft.com/office/word/2010/"
            "wordprocessingShape}style"
        ) is not None

    def test_spacing_marker_round_trip(self, tmp_path) -> None:
        """'{sp …}' line prefixes preserve direct paragraph spacing
        (e.g. heading space-before) that paragraph styles don't carry."""
        import io

        from docx.oxml import OxmlElement
        from docx.oxml.ns import qn

        doc = Document()
        doc.add_paragraph("Name")
        head = doc.add_paragraph("SECTION", style="Heading 1")
        p_pr = head._p.get_or_add_pPr()
        sp = OxmlElement("w:spacing")
        sp.set(qn("w:before"), "240")
        sp.set(qn("w:after"), "0")
        p_pr.append(sp)
        doc.add_paragraph("Body")
        src = tmp_path / "cv.docx"
        doc.save(src)

        md = resume_docx.docx_to_markdown(src)
        assert "{sp" in md and "b=240" in md

        data = resume_docx.markdown_to_docx(
            md, src, neutral_donors=True
        )
        out = Document(io.BytesIO(data))
        regen_head = next(
            p for p in out.paragraphs if p.text == "SECTION"
        )
        r_sp = regen_head._p.pPr.find(qn("w:spacing"))
        assert r_sp is not None
        assert r_sp.get(qn("w:before")) == "240"
        # after=0 matched the style's own value, so no marker attr —
        # the style supplies the same effective spacing.
        assert r_sp.get(qn("w:after")) in (None, "0")

    def test_markers_survive_donor_formatting(self, tmp_path) -> None:
        """Tailored path (neutral_donors=False) parses the same
        markers — links and section breaks carry over to generated
        resumes, not just profile regen."""
        import io

        from docx.oxml.ns import qn

        doc = Document()
        doc.add_paragraph("Name")
        doc.add_paragraph("SECTION", style="Heading 1")
        src = tmp_path / "cv.docx"
        doc.save(src)

        md = (
            "# Name\ncontact@x.com\n"
            "## SECTION\n"
            "See [our site](https://example.com) now\n"
            "{pagebreak}\n"
            ":::cols 2\n"
            "- trait one\n- trait two\n"
            ":::\n"
            "## NEXT\nbody\n"
        )
        data = resume_docx.markdown_to_docx(md, src)
        out = Document(io.BytesIO(data))
        assert any(
            el is not None
            for para in out.paragraphs
            for el in para._p.findall(f".//{qn('w:hyperlink')}")
        )
        sects = [
            p._p.pPr.find(qn("w:sectPr"))
            for p in out.paragraphs
            if p._p.pPr is not None
        ]
        assert any(s is not None for s in sects)

    def test_format_reference_borrows_line_formatting(
        self, tmp_path
    ) -> None:
        """Tailored resumes store clean markdown; markdown_to_docx
        borrows each matching line's markers/props from the master's
        serialization so unchanged content keeps full fidelity."""
        import io

        from docx.oxml.ns import qn

        from docx.shared import Pt

        doc = Document()
        doc.add_paragraph("Name")
        doc.add_paragraph("SECTION", style="Heading 1")
        spaced = doc.add_paragraph("Body line")
        spaced.paragraph_format.space_before = Pt(12)
        src = tmp_path / "cv.docx"
        doc.save(src)

        ref_md = resume_docx.docx_to_markdown(src)
        # Simulate LLM output: same structure, markers stripped, one
        # line reworded (no format match) and one line removed.
        clean_md = (
            "# Name\n"
            "contact@x.com\n"
            "## SECTION\n"
            "Body line\n"
            "Reworded line\n"
        )
        data = resume_docx.markdown_to_docx(
            clean_md,
            src,
            neutral_donors=True,
            format_reference=ref_md,
        )
        out = Document(io.BytesIO(data))
        paras = out.paragraphs
        kept = next(p for p in paras if p.text == "Body line")
        spacing = (
            kept._p.pPr.find(qn("w:spacing"))
            if kept._p.pPr is not None
            else None
        )
        # The reference line's direct spacing marker is borrowed back.
        assert spacing is not None
        assert spacing.get(qn("w:before")) == "240"
        # Unmatched lines still render (default body path).
        assert any(p.text == "Reworded line" for p in paras)

    def test_format_reference_merges_edited_lines(self, tmp_path) -> None:
        """A line the LLM rewords keeps the master's markers on its
        unchanged segments — formatting survives partial edits, not
        just verbatim lines."""
        import io

        from docx.oxml.ns import qn

        doc = Document()
        doc.add_paragraph("Name")
        doc.add_paragraph("SECTION", style="Heading 1")
        p = doc.add_paragraph(style="List Bullet")
        r = p.add_run("Kept prefix text")
        r.bold = True
        p.add_run(" and a tail that changes")
        src = tmp_path / "cv.docx"
        doc.save(src)

        ref_md = resume_docx.docx_to_markdown(src)
        clean_md = (
            "# Name\n"
            "## SECTION\n"
            "- Kept prefix text and a DIFFERENT tail\n"
        )
        data = resume_docx.markdown_to_docx(
            clean_md,
            src,
            neutral_donors=True,
            format_reference=ref_md,
        )
        out = Document(io.BytesIO(data))
        edited = next(
            p for p in out.paragraphs if "DIFFERENT" in p.text
        )
        # The bold prefix markers transplanted onto the edited line.
        bold_runs = [
            r
            for r in edited.runs
            if r.bold and "Kept prefix" in r.text
        ]
        assert bold_runs, "edited line lost the master's bold prefix"


def _accent_resume(path: Path) -> None:
    """Two-section resume with accent-colored runs — the pattern
    positional/sibling borrowing must preserve on edited content."""
    doc = Document()
    doc.add_paragraph("Jane Doe")
    doc.add_paragraph("jane@x.com")
    doc.add_paragraph("EXPERIENCE", style="Heading 1")
    p = doc.add_paragraph(style="List Bullet")
    r = p.add_run("Built data pipelines")
    r.font.size = Pt(10)
    r.font.color.rgb = RGBColor(0x04, 0x90, 0x93)
    doc.add_paragraph("Shipped features", style="List Bullet")
    doc.add_paragraph("SKILLS", style="Heading 1")
    p3 = doc.add_paragraph("Python, SQL, AWS")
    p3.runs[0].font.size = Pt(10)
    p3.runs[0].font.color.rgb = RGBColor(0x04, 0x90, 0x93)
    doc.save(path)


def _render_with_reference(md: str, src: Path) -> Document:
    import io

    data = resume_docx.markdown_to_docx(
        md,
        src,
        neutral_donors=True,
        format_reference=resume_docx.docx_to_markdown(src),
    )
    return Document(io.BytesIO(data))


def _colors(para) -> list[str]:
    return [
        str(r.font.color.rgb)
        for r in para.runs
        if r.text.strip() and r.font.color and r.font.color.rgb
    ]


_ACCENT_MD = (
    "# Jane Doe\njane@x.com\n"
    "## EXPERIENCE\n"
    "- Built data pipelines\n"
    "- Shipped features\n"
    "## SKILLS\n"
    "Python, SQL, AWS\n"
)


class TestFormatReferenceGeneral:
    """Format borrowing across resume shapes and LLM edit types —
    not just verbatim lines."""

    def test_rewritten_line_inherits_positional_format(
        self, tmp_path
    ) -> None:
        """A line rewritten wholesale still sits at the same
        structural position — it borrows that slot's format."""
        src = tmp_path / "cv.docx"
        _accent_resume(src)
        md = _ACCENT_MD.replace(
            "Python, SQL, AWS", "Python, R, SQL, AWS, Docker"
        )
        out = _render_with_reference(md, src)
        para = next(p for p in out.paragraphs if "Docker" in p.text)
        assert "049093" in _colors(para)

    def test_inserted_line_inherits_sibling_format(
        self, tmp_path
    ) -> None:
        """A bullet the LLM adds mid-list copies the preceding
        sibling's format — bullets under a header look the same."""
        src = tmp_path / "cv.docx"
        _accent_resume(src)
        md = _ACCENT_MD.replace(
            "- Shipped features",
            "- Added a brand new bullet\n- Shipped features",
        )
        out = _render_with_reference(md, src)
        para = next(p for p in out.paragraphs if "brand new" in p.text)
        assert "049093" in _colors(para)

    def test_inserted_line_at_section_start_inherits_next(
        self, tmp_path
    ) -> None:
        """A line inserted at a section's start has no preceding
        sibling — it inherits the next same-kind line's format."""
        src = tmp_path / "cv.docx"
        _accent_resume(src)
        md = _ACCENT_MD.replace(
            "## SKILLS\nPython, SQL, AWS",
            "## SKILLS\nData tooling and pipelines\nPython, SQL, AWS",
        )
        out = _render_with_reference(md, src)
        para = next(
            p for p in out.paragraphs if "Data tooling" in p.text
        )
        assert "049093" in _colors(para)

    def test_reordered_lines_keep_their_own_formatting(
        self, tmp_path
    ) -> None:
        """Swapping two bullets must not swap their formats —
        content matching, not position, wins when both exist."""
        src = tmp_path / "cv.docx"
        _accent_resume(src)
        md = _ACCENT_MD.replace(
            "- Built data pipelines\n- Shipped features",
            "- Shipped features\n- Built data pipelines",
        )
        out = _render_with_reference(md, src)
        colored = next(p for p in out.paragraphs if "pipelines" in p.text)
        plain = next(p for p in out.paragraphs if "Shipped" in p.text)
        assert "049093" in _colors(colored)
        assert "049093" not in _colors(plain)

    def test_deleted_line_keeps_neighbors_formatted(
        self, tmp_path
    ) -> None:
        src = tmp_path / "cv.docx"
        _accent_resume(src)
        md = _ACCENT_MD.replace("- Shipped features\n", "")
        out = _render_with_reference(md, src)
        colored = next(p for p in out.paragraphs if "pipelines" in p.text)
        assert "049093" in _colors(colored)

    def test_bold_dominant_format_wraps_rewritten_line(
        self, tmp_path
    ) -> None:
        """Different marker type: an all-bold reference line dresses
        a rewritten line in bold."""
        doc = Document()
        doc.add_paragraph("Jane Doe")
        doc.add_paragraph("## WORK")
        p = doc.add_paragraph("Entirely bold body text")
        for r in p.runs:
            r.bold = True
        src = tmp_path / "cv.docx"
        doc.save(src)
        md = "# Jane Doe\n## WORK\nCompletely different wording here\n"
        out = _render_with_reference(md, src)
        para = next(p for p in out.paragraphs if "different" in p.text)
        assert any(r.bold for r in para.runs if r.text.strip())

    def test_borrowed_wrap_strips_nested_emphasis(
        self, tmp_path
    ) -> None:
        """A rewritten line that already carries **/* emphasis must not
        end up with literal asterisks when the borrowed dominant format
        wraps it — the line's own markers are dropped first."""
        doc = Document()
        doc.add_paragraph("Jane Doe")
        doc.add_paragraph("## WORK")
        p = doc.add_paragraph("Entirely bold body text")
        for r in p.runs:
            r.bold = True
        src = tmp_path / "cv.docx"
        doc.save(src)
        md = "# Jane Doe\n## WORK\n**Different Title** and *note*\n"
        out = _render_with_reference(md, src)
        para = next(p for p in out.paragraphs if "Different" in p.text)
        assert "*" not in para.text
        assert any(r.bold for r in para.runs if r.text.strip())

    def test_plain_template_stays_plain(self, tmp_path) -> None:
        """No direct formatting in the master → rewritten lines get
        no borrowed markers (no phantom styling)."""
        doc = Document()
        doc.add_paragraph("Jane Doe")
        doc.add_paragraph("## WORK")
        doc.add_paragraph("Plain body text")
        src = tmp_path / "cv.docx"
        doc.save(src)
        md = "# Jane Doe\n## WORK\nWholly new sentence\n"
        out = _render_with_reference(md, src)
        para = next(p for p in out.paragraphs if "Wholly" in p.text)
        assert _colors(para) == []

    def test_markdown_endpoint_and_regenerate(
        self, client: TestClient, session: Session, resume_dir
    ) -> None:
        session.add(
            UserProfile(email="me@x.com", resume_filename="cv.docx")
        )
        session.commit()
        resp = client.get("/api/profile/resume/markdown")
        assert resp.status_code == 200
        assert "## EXPERIENCE" in resp.json()["markdown"]

        resp = client.post(
            "/api/profile/resume/regenerate",
            json={
                "markdown": (
                    "# New Name\n\ncontact@x.com\n\n"
                    "## EXPERIENCE\n- Built a thing\n"
                )
            },
        )
        assert resp.status_code == 200
        # File rewritten — markdown export reflects the edit.
        md = client.get("/api/profile/resume/markdown").json()["markdown"]
        assert "New Name" in md
        assert "Built a thing" in md
        # resume_text re-extracted for matching.
        profile = session.exec(select(UserProfile)).first()
        assert "Built a thing" in (profile.resume_text or "")

    def test_preview_bytes_strips_page_breaks_keeps_sections(
        self, tmp_path
    ) -> None:
        """Preview derivative removes pageBreakBefore (which fragments
        browser pagination) but keeps mid-document sectPr carriers so
        column sections still render via CSS column-count — docx-preview
        ignores section break type. Content and body sectPr survive."""
        from docx.oxml import OxmlElement
        from docx.oxml.ns import qn

        doc = Document()
        doc.add_paragraph("Name")
        doc.add_paragraph("EXPERIENCE", style="Heading 1")
        doc.add_paragraph("Role", style="Heading 2")
        p = doc.add_paragraph()
        p.add_run("Did a thing")
        # Multi-column section break + pageBreakBefore on a bullet.
        carrier = doc.add_paragraph()._p.get_or_add_pPr()
        sect = OxmlElement("w:sectPr")
        cols = OxmlElement("w:cols")
        cols.set(qn("w:num"), "4")
        sect.append(cols)
        carrier.append(sect)
        bullet = doc.add_paragraph("Later bullet", style="List Bullet")
        bullet._p.get_or_add_pPr().append(OxmlElement("w:pageBreakBefore"))
        src = tmp_path / "cv.docx"
        doc.save(src)

        import io

        out = Document(io.BytesIO(resume_docx.preview_bytes(src)))
        breaks = [
            el
            for para in out.paragraphs
            for el in (
                para._p.pPr.findall(qn("w:pageBreakBefore"))
                if para._p.pPr is not None
                else []
            )
        ]
        assert breaks == []
        sects = [
            el
            for para in out.paragraphs
            if para._p.pPr is not None
            for el in para._p.pPr.findall(qn("w:sectPr"))
        ]
        assert len(sects) == 1
        assert sects[0].find(qn("w:cols")).get(qn("w:num")) == "4"
        texts = [p.text for p in out.paragraphs]
        assert "Later bullet" in texts
        # Body-level sectPr (page setup) survives.
        assert out.element.body.find(qn("w:sectPr")) is not None

    def test_delete_resume_clears_file_and_fields(
        self, client: TestClient, session: Session, resume_dir
    ) -> None:
        session.add(
            UserProfile(
                email="me@x.com",
                resume_filename="cv.docx",
                resume_text="some resume text",
            )
        )
        session.commit()
        resp = client.delete("/api/profile/resume")
        assert resp.status_code == 200
        profile = session.exec(select(UserProfile)).first()
        session.refresh(profile)
        assert profile.resume_filename is None
        assert profile.resume_text is None
        assert profile.resume_uploaded_at is None
        assert not (resume_dir / "cv.docx").exists()
        # Idempotent — deleting again is a no-op, not an error.
        assert client.delete("/api/profile/resume").status_code == 200

    def test_regenerate_409_for_non_docx(
        self, client: TestClient, session: Session, resume_dir
    ) -> None:
        session.add(
            UserProfile(email="me@x.com", resume_filename="cv.pdf")
        )
        session.commit()
        resp = client.post(
            "/api/profile/resume/regenerate", json={"markdown": "# X"}
        )
        assert resp.status_code == 409

    def test_num_marker_preserves_per_list_numbering(
        self, tmp_path
    ) -> None:
        """{num=N} keeps each list's numbering instance — collapsing
        every bullet to the first donor's numId merges distinct lists
        (and drops numId=0 pseudo-bullets like section sub-labels)."""
        import io

        from docx.oxml import parse_xml
        from docx.oxml.ns import nsdecls, qn

        doc = Document()
        doc.add_paragraph("Name")
        doc.add_paragraph("SECTION", style="Heading 1")

        def bullet(text: str, num_id: str | None) -> None:
            p = doc.add_paragraph(text, style="List Bullet")
            if num_id is not None:
                p._p.get_or_add_pPr().append(
                    parse_xml(
                        f'<w:numPr {nsdecls("w")}>'
                        '<w:ilvl w:val="0"/>'
                        f'<w:numId w:val="{num_id}"/>'
                        "</w:numPr>"
                    )
                )

        bullet("Trait A", "3")
        bullet("Trait B", "3")
        # numId=0 suppresses numbering — a styled sub-label, not a bullet.
        sub = doc.add_paragraph("Sub-label, not bulleted")
        sub._p.get_or_add_pPr().append(
            parse_xml(
                f'<w:numPr {nsdecls("w")}>'
                '<w:ilvl w:val="0"/>'
                '<w:numId w:val="0"/>'
                "</w:numPr>"
            )
        )
        bullet("Job bullet", "4")
        src = tmp_path / "cv.docx"
        doc.save(src)

        md = resume_docx.docx_to_markdown(src)
        assert "{num=3} - Trait A" in md
        assert "{num=4} - Job bullet" in md
        assert "\nSub-label, not bulleted\n" in f"\n{md}\n"
        assert "{num=0}" not in md

        data = resume_docx.markdown_to_docx(
            md, src, neutral_donors=True
        )
        out = Document(io.BytesIO(data))
        by_text = {p.text: p for p in out.paragraphs}

        def num_id(para) -> str | None:
            p_pr = para._p.pPr
            numpr = (
                p_pr.find(qn("w:numPr")) if p_pr is not None else None
            )
            if numpr is None:
                return None
            nid = numpr.find(qn("w:numId"))
            return nid.get(qn("w:val")) if nid is not None else None

        assert num_id(by_text["Trait A"]) == "3"
        assert num_id(by_text["Trait B"]) == "3"
        assert num_id(by_text["Job bullet"]) == "4"
        assert num_id(by_text["Sub-label, not bulleted"]) is None

    def test_pm_marker_preserves_empty_para_mark_size(
        self, tmp_path
    ) -> None:
        """{pm …} keeps the paragraph mark's direct size/font on
        textless paragraphs — the pilcrow alone sets blank-line
        height, so dropping it collapses vertical gaps."""
        import io

        from docx.oxml import parse_xml
        from docx.oxml.ns import nsdecls, qn
        from docx.shared import Pt

        doc = Document()
        doc.add_paragraph("Name")
        p = doc.add_paragraph()
        rpr = parse_xml(
            f'<w:rPr {nsdecls("w")}>'
            '<w:sz w:val="20"/><w:szCs w:val="20"/>'
            '<w:rFonts w:ascii="Overlock" w:hAnsi="Overlock"/>'
            "</w:rPr>"
        )
        p._p.get_or_add_pPr().append(rpr)
        doc.add_paragraph("Body")
        src = tmp_path / "cv.docx"
        doc.save(src)

        md = resume_docx.docx_to_markdown(src)
        assert "{pm" in md and "s=10" in md and "f=Overlock" in md

        data = resume_docx.markdown_to_docx(
            md, src, neutral_donors=True
        )
        out = Document(io.BytesIO(data))
        blank = next(p for p in out.paragraphs if not p.text.strip())
        mark_rpr = blank._p.pPr.find(qn("w:rPr"))
        assert mark_rpr is not None
        sz = mark_rpr.find(qn("w:sz"))
        fonts = mark_rpr.find(qn("w:rFonts"))
        assert sz is not None and sz.get(qn("w:val")) == "20"
        assert fonts is not None
        assert fonts.get(qn("w:ascii")) == "Overlock"


class TestResumeBackup:
    def test_regenerate_keeps_restorable_backup(
        self, client: TestClient, session: Session, resume_dir
    ) -> None:
        session.add(
            UserProfile(email="me@x.com", resume_filename="cv.docx")
        )
        session.commit()
        original = (resume_dir / "cv.docx").read_bytes()

        resp = client.post(
            "/api/profile/resume/regenerate",
            json={"markdown": "# Name\n\n## SECTION\nBody line"},
        )
        assert resp.status_code == 200
        backup = resume_dir / "resume-backup.docx"
        assert backup.is_file()
        assert backup.read_bytes() == original

        # Restore returns the pre-regen bytes and re-extracts text.
        resp = client.post("/api/profile/resume/restore")
        assert resp.status_code == 200
        assert (resume_dir / "cv.docx").read_bytes() == original
        # The just-restored-away regen became the new backup.
        assert backup.read_bytes() != original

    def test_backup_download_and_delete_cleanup(
        self, client: TestClient, session: Session, resume_dir
    ) -> None:
        session.add(
            UserProfile(email="me@x.com", resume_filename="cv.docx")
        )
        session.commit()
        original = (resume_dir / "cv.docx").read_bytes()

        assert client.get("/api/profile/resume/backup/download").status_code == 404
        client.post(
            "/api/profile/resume/regenerate",
            json={"markdown": "# Name\n\n## SECTION\nBody line"},
        )
        resp = client.get("/api/profile/resume/backup/download")
        assert resp.status_code == 200
        assert resp.content == original

        client.delete("/api/profile/resume")
        assert not (resume_dir / "resume-backup.docx").exists()
        assert not (resume_dir / "resume-original.docx").exists()
        assert client.post("/api/profile/resume/restore").status_code == 409

    def test_restore_returns_original_upload_not_last_regen(
        self, client: TestClient, session: Session, resume_dir
    ) -> None:
        """Repeated regenerations push the rolling backup forward, but
        restore must always reach the pristine uploaded file."""
        session.add(
            UserProfile(email="me@x.com", resume_filename="cv.docx")
        )
        session.commit()
        original = (resume_dir / "cv.docx").read_bytes()
        # Simulate the upload-time snapshot the API writes for .docx.
        (resume_dir / "resume-original.docx").write_bytes(original)

        for _ in range(2):
            resp = client.post(
                "/api/profile/resume/regenerate",
                json={"markdown": "# Name\n\n## SECTION\nBody line"},
            )
            assert resp.status_code == 200

        # Rolling backup now holds the first regen, not the upload.
        assert (resume_dir / "resume-backup.docx").read_bytes() != original

        resp = client.post("/api/profile/resume/restore")
        assert resp.status_code == 200
        assert (resume_dir / "cv.docx").read_bytes() == original

    def test_preview_numbering_maps_pua_bullets(self) -> None:
        """Symbol-font bullet glyphs (PUA) render as tofu in browsers —
        preview_bytes must map them to Unicode in numbering.xml only."""
        import io
        import zipfile

        numbering = (
            '<w:numbering xmlns:w="x">'
            '<w:lvl><w:lvlText w:val=""/></w:lvl>'
            '<w:lvl><w:lvlText w:val="▪"/></w:lvl>'
            "</w:numbering>"
        )
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("word/numbering.xml", numbering)
            z.writestr("word/document.xml", "<doc/>")
        out = resume_docx._preview_numbering(buf.getvalue())
        z = zipfile.ZipFile(io.BytesIO(out))
        fixed = z.read("word/numbering.xml").decode()
        assert "•" in fixed
        assert "▪" in fixed
        assert "\uf0b7" not in fixed
        # Untouched parts pass through byte-identical.
        assert z.read("word/document.xml") == b"<doc/>"

    def test_hr_regen_includes_vml_fallback(self, tmp_path) -> None:
        """{hr} shapes must regenerate BOTH the DrawingML shape and the
        w:pict VML fallback cloned from the template — docx-preview
        renders only VML, so a drawing-only shape is invisible in the
        browser preview."""
        import io

        from docx.oxml import parse_xml
        from docx.oxml.ns import nsdecls, qn

        doc = Document()
        doc.add_paragraph("Name")
        doc.add_paragraph("SECTION", style="Heading 1")
        p = doc.add_paragraph()
        run = p.add_run()
        run._r.append(resume_docx._hr_run_element("3C7A7B"))
        # VML fallback as Word writes it beside the drawing.
        pict = parse_xml(
            '<w:pict xmlns:w="http://schemas.openxmlformats.org'
            '/wordprocessingml/2006/main" xmlns:v="urn:schemas-microsoft-com'
            ':vml" xmlns:o="urn:schemas-microsoft-com:office:office" '
            'xmlns:w10="urn:schemas-microsoft-com:office:word">'
            '<v:rect id="shape_0" fillcolor="#3c7a7b" stroked="f" '
            'o:allowincell="f" style="position:absolute;width:100pt;'
            'height:1.45pt">'
            '<v:fill type="solid" color2="#c38584"/>'
            '<v:stroke color="#3465a4"/>'
            '<w10:wrap type="square"/>'
            "</v:rect></w:pict>"
        )
        run._r.append(pict)
        doc.add_paragraph("Body")
        src = tmp_path / "cv.docx"
        doc.save(src)

        md = resume_docx.docx_to_markdown(src)
        assert "{hr,c=3C7A7B}" in md

        data = resume_docx.markdown_to_docx(
            md, src, neutral_donors=True
        )
        out = Document(io.BytesIO(data))
        picts = [
            el
            for para in out.paragraphs
            for el in para._p.findall(f".//{qn('w:pict')}")
        ]
        assert len(picts) == 1
        rects = [el for el in picts[0].iter() if el.tag.endswith("}rect")]
        assert rects and rects[0].get("fillcolor") == "#3c7a7b"
