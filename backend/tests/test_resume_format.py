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

    def test_preview_bytes_strips_break_semantics(
        self, tmp_path
    ) -> None:
        """Preview derivative removes mid-document sectPr and
        pageBreakBefore so browser renderers produce one flowing
        document; content and the body-level sectPr survive."""
        from docx.oxml.ns import qn

        doc = Document()
        doc.add_paragraph("Name")
        doc.add_paragraph("EXPERIENCE", style="Heading 1")
        doc.add_paragraph("Role", style="Heading 2")
        p = doc.add_paragraph()
        p.add_run("Did a thing")
        # Section break after para 2 + pageBreakBefore on a bullet.
        sect = doc.add_paragraph()._p.get_or_add_pPr()
        from docx.oxml import OxmlElement

        sect.append(OxmlElement("w:sectPr"))
        bullet = doc.add_paragraph("Later bullet", style="List Bullet")
        bullet._p.get_or_add_pPr().append(OxmlElement("w:pageBreakBefore"))
        src = tmp_path / "cv.docx"
        doc.save(src)

        import io

        out = Document(io.BytesIO(resume_docx.preview_bytes(src)))
        remaining = [
            el
            for para in out.paragraphs
            for tag in ("w:sectPr", "w:pageBreakBefore")
            for el in (
                para._p.pPr.findall(qn(tag)) if para._p.pPr is not None else []
            )
        ]
        assert remaining == []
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
