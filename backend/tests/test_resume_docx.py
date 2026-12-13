"""Docx tailored-resume export: markdown→docx styled by the uploaded
master resume template, plus the /resume.docx endpoint gating."""

from pathlib import Path

import pytest
from docx import Document
from docx.shared import RGBColor
from fastapi.testclient import TestClient
from sqlmodel import Session

from app.models import JobListing, ListingStatus, UserProfile
from app.services import resume_docx

_MD = """# Alex Rivera
alex@example.com | 555-1234

## EXPERIENCE

### Hephaestus Workshop — Founder
- Built a job platform with LLM match analysis
- **Shipped** live clinical-trial software updates

## SKILLS
Python, FastAPI, React
"""


def _make_template(path: Path) -> None:
    doc = Document()
    doc.add_paragraph("Alex Rivera").runs[0].bold = True
    doc.add_paragraph("alex@example.com | 555-1234")
    doc.add_paragraph("Dallas, TX")
    doc.add_paragraph("EXPERIENCE", style="Heading 1")
    exp_run = doc.paragraphs[-1].runs[0]
    exp_run.bold = True
    exp_run.font.color.rgb = RGBColor(0x1F, 0x4E, 0x79)
    doc.add_paragraph("Hephaestus Workshop — Founder").runs[0].bold = True
    doc.add_paragraph("Built old bullet", style="List Bullet")
    doc.add_paragraph("SKILLS", style="Heading 1")
    doc.add_paragraph("Python, old stack")
    doc.save(path)


@pytest.fixture()
def template(tmp_path, monkeypatch):
    resume_dir = tmp_path / "resumes"
    resume_dir.mkdir()
    monkeypatch.setattr(resume_docx, "_RESUME_DIR", resume_dir)
    _make_template(resume_dir / "cv.docx")
    return resume_dir


class TestMarkdownToDocx:
    def test_renders_all_blocks_with_template_styles(self, template) -> None:
        data = resume_docx.markdown_to_docx(_MD, template / "cv.docx")
        out = Document(__import__("io").BytesIO(data))
        texts = [p.text for p in out.paragraphs]

        assert "Alex Rivera" in texts
        assert "alex@example.com | 555-1234" in texts
        assert "EXPERIENCE" in texts
        assert "Built a job platform with LLM match analysis" in texts
        assert "Shipped live clinical-trial software updates" in texts
        assert "Python, FastAPI, React" in texts

        # Section headings reuse the template's Heading 1 style.
        exp = next(p for p in out.paragraphs if p.text == "EXPERIENCE")
        assert "Heading" in exp.style.name
        # Bullets reuse the List Bullet style (template donor).
        bullet = next(
            p for p in out.paragraphs if "LLM match analysis" in p.text
        )
        assert "List" in bullet.style.name or "Bullet" in bullet.style.name

    def test_run_formatting_carries_over(self, template) -> None:
        """Direct run formatting (color, bold) on template donors is
        cloned onto generated runs — not just the paragraph style."""
        data = resume_docx.markdown_to_docx(_MD, template / "cv.docx")
        out = Document(__import__("io").BytesIO(data))
        exp = next(p for p in out.paragraphs if p.text == "EXPERIENCE")
        run = exp.runs[0]
        assert run.bold is True
        assert run.font.color.rgb == RGBColor(0x1F, 0x4E, 0x79)

    def test_inline_bold_becomes_real_run(self, template) -> None:
        data = resume_docx.markdown_to_docx(_MD, template / "cv.docx")
        out = Document(__import__("io").BytesIO(data))
        para = next(p for p in out.paragraphs if "clinical-trial" in p.text)
        bold_runs = [r.text for r in para.runs if r.bold]
        assert bold_runs == ["Shipped"]

    def test_template_path_requires_docx_and_existing_file(
        self, template
    ) -> None:
        profile = UserProfile(
            email="me@x.com", resume_filename="cv.docx"
        )
        assert resume_docx.template_path(profile) == template / "cv.docx"

        pdf_profile = UserProfile(
            email="me@x.com", resume_filename="cv.pdf"
        )
        assert resume_docx.template_path(pdf_profile) is None

        missing = UserProfile(
            email="me@x.com", resume_filename="other.docx"
        )
        assert resume_docx.template_path(missing) is None

        no_resume = UserProfile(email="me@x.com")
        assert resume_docx.template_path(no_resume) is None


def _listing(session: Session, tailored: dict | None) -> JobListing:
    listing = JobListing(
        source="greenhouse",
        external_id="e1",
        title="Engineer",
        company="Acme",
        url="https://x/jobs/1",
        status=ListingStatus.NEW,
        tailored_resume=tailored,
    )
    session.add(listing)
    session.commit()
    session.refresh(listing)
    return listing


class TestResumeDocxEndpoint:
    def test_docx_export_with_template(
        self, client: TestClient, session: Session, template
    ) -> None:
        session.add(
            UserProfile(
                email="me@x.com",
                resume_filename="cv.docx",
            )
        )
        listing = _listing(
            session, {"status": "done", "markdown": _MD}
        )
        session.commit()

        resp = client.get(f"/api/listings/{listing.id}/resume.docx")
        assert resp.status_code == 200
        assert "wordprocessingml" in resp.headers["content-type"]
        assert resp.content[:2] == b"PK"  # docx is a zip

    def test_409_without_docx_master(
        self, client: TestClient, session: Session, template
    ) -> None:
        session.add(
            UserProfile(
                email="me@x.com",
                resume_filename="cv.pdf",
            )
        )
        listing = _listing(
            session, {"status": "done", "markdown": _MD}
        )
        session.commit()

        resp = client.get(f"/api/listings/{listing.id}/resume.docx")
        assert resp.status_code == 409
        assert "docx" in resp.json()["detail"].lower()

    def test_409_without_finished_resume(
        self, client: TestClient, session: Session, template
    ) -> None:
        session.add(
            UserProfile(email="me@x.com", resume_filename="cv.docx")
        )
        listing = _listing(session, {"status": "running"})
        session.commit()

        resp = client.get(f"/api/listings/{listing.id}/resume.docx")
        assert resp.status_code == 409
