"""Resume format check + normalize: deterministic docx inconsistency
detection and paragraph/run-level fix application."""

from pathlib import Path

import pytest
from docx import Document
from docx.shared import Pt, RGBColor
from fastapi.testclient import TestClient
from sqlmodel import Session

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

    def test_all_default_dominant_uses_clear_fix_and_converges(
        self, tmp_path
    ) -> None:
        """Regression: dominant body runs carrying only explicit
        non-bold produce an all-None format signature — the fix must be
        clear_run_format, and applying it must converge (no finding on
        re-analysis)."""
        doc = Document()
        doc.add_paragraph("Name")
        doc.add_paragraph("EXPERIENCE", style="Heading 1")
        for _ in range(3):
            p = doc.add_paragraph("Body line")
            for run in p.runs:
                run.font.bold = False  # w:b val=0 -> signature tuple
        drift = doc.add_paragraph("Odd line")
        drift.runs[0].font.size = Pt(14)
        path = tmp_path / "cv.docx"
        doc.save(path)

        findings = resume_format.analyze_docx(path)
        body = [f for f in findings if f["id"] == "body-format"]
        assert body and body[0]["fix"]["type"] == "clear_run_format"

        data, _ = resume_format.apply_fixes(path, ["body-format"])
        out_path = tmp_path / "fixed.docx"
        Document(__import__("io").BytesIO(data)).save(out_path)
        remaining = [
            f
            for f in resume_format.analyze_docx(out_path)
            if f["id"] == "body-format"
        ]
        assert remaining == []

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
