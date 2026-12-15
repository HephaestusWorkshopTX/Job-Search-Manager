import io
import zipfile

import pytest
from fastapi.testclient import TestClient

from app.services.resume import extract_resume_text


def _docx_bytes(text: str) -> bytes:
    xml = (
        '<?xml version="1.0"?><w:document xmlns:w="w"><w:body>'
        f"<w:p><w:r><w:t>{text}</w:t></w:r></w:p>"
        "<w:p><w:r><w:t>Second line</w:t></w:r></w:p>"
        "</w:body></w:document>"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("word/document.xml", xml)
    return buf.getvalue()


class TestExtractResumeText:
    def test_plain_text_passthrough(self) -> None:
        assert extract_resume_text("resume.txt", b"Hello\nWorld") == "Hello\nWorld"

    def test_docx_extracts_text(self) -> None:
        text = extract_resume_text("resume.docx", _docx_bytes("Jane Doe"))
        assert "Jane Doe" in text
        assert "Second line" in text

    def test_unsupported_type_rejected(self) -> None:
        with pytest.raises(ValueError, match="unsupported"):
            extract_resume_text("resume.pages", b"whatever")

    def test_empty_extraction_rejected(self) -> None:
        with pytest.raises(ValueError, match="extract any text"):
            extract_resume_text("empty.txt", b"   \n  ")

    def test_docx_named_html_is_parsed(self) -> None:
        html = b"<html><body><p>Jane Doe</p><p>Engineer</p><script>x()</script></body></html>"
        text = extract_resume_text("resume.docx", html)
        assert "Jane Doe" in text and "Engineer" in text
        assert "x()" not in text

    def test_docx_named_plain_text_passthrough(self) -> None:
        text = extract_resume_text("resume.docx", b"Plain text resume\nLine two")
        assert text == "Plain text resume\nLine two"

    def test_docx_named_ole2_rejected_with_hint(self) -> None:
        data = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 64
        with pytest.raises(ValueError, match="legacy .doc"):
            extract_resume_text("resume.docx", data)

    def test_docx_named_rtf_rejected_with_hint(self) -> None:
        with pytest.raises(ValueError, match="RTF"):
            extract_resume_text("resume.docx", b"{\\rtf1\n\\b hello\\b0}")

    def test_docx_named_xlsx_identified(self) -> None:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("xl/workbook.xml", "<workbook/>")
        with pytest.raises(ValueError, match="Excel"):
            extract_resume_text("resume.docx", buf.getvalue())

    def test_docx_named_binary_rejected(self) -> None:
        with pytest.raises(ValueError, match="not a valid Office"):
            extract_resume_text("resume.docx", b"\x89PNG\r\n\x1a\n" + b"\x00" * 32)


class TestResumeEndpoints:
    def test_upload_works_without_gmail(
        self,
        client: TestClient,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path,
    ) -> None:
        monkeypatch.setattr(
            "app.services.gmail.tokens.account_email", lambda: None
        )
        monkeypatch.setattr("app.api.profile._RESUME_DIR", tmp_path / "resumes")
        resp = client.post(
            "/api/profile/resume",
            files={"file": ("resume.txt", b"Jane Doe\nEngineer", "text/plain")},
        )
        assert resp.status_code == 200
        assert resp.json()["resume_filename"] == "resume.txt"

    def test_upload_stores_text_and_serves_it(
        self,
        client: TestClient,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path,
    ) -> None:
        monkeypatch.setattr(
            "app.services.gmail.tokens.account_email", lambda: "me@test.com"
        )
        monkeypatch.setattr("app.api.profile._RESUME_DIR", tmp_path / "resumes")

        resp = client.post(
            "/api/profile/resume",
            files={"file": ("resume.txt", b"Jane Doe\nSenior Engineer", "text/plain")},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["resume_filename"] == "resume.txt"
        assert body["resume_uploaded_at"] is not None

        got = client.get("/api/profile/resume")
        assert got.status_code == 200
        assert got.json()["text"] == "Jane Doe\nSenior Engineer"

    def test_download_resume_serves_original_file(
        self,
        client: TestClient,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path,
    ) -> None:
        monkeypatch.setattr(
            "app.services.gmail.tokens.account_email", lambda: "me@test.com"
        )
        monkeypatch.setattr("app.api.profile._RESUME_DIR", tmp_path / "resumes")

        payload = b"Jane Doe\nSenior Engineer\nspecial chars: \xc3\xa9"
        resp = client.post(
            "/api/profile/resume",
            files={"file": ("cv.txt", payload, "text/plain")},
        )
        assert resp.status_code == 200

        got = client.get("/api/profile/resume/download")
        assert got.status_code == 200
        assert got.content == payload
        assert "cv.txt" in got.headers["content-disposition"]

    def test_download_resume_404_without_file(
        self, client: TestClient, session
    ) -> None:
        from app.models import UserProfile

        session.add(
            UserProfile(
                email="me@test.com",
                resume_filename="ghost.docx",
                resume_text="text",
            )
        )
        session.commit()
        resp = client.get("/api/profile/resume/download")
        assert resp.status_code == 404

    def test_get_resume_404_without_profile(self, client: TestClient) -> None:
        assert client.get("/api/profile/resume").status_code == 404

    def _upload(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path, text: str
    ) -> None:
        monkeypatch.setattr(
            "app.services.gmail.tokens.account_email", lambda: "me@test.com"
        )
        monkeypatch.setattr("app.api.profile._RESUME_DIR", tmp_path / "resumes")
        resp = client.post(
            "/api/profile/resume",
            files={"file": ("resume.txt", text.encode(), "text/plain")},
        )
        assert resp.status_code == 200

    def test_changed_resume_invalidates_listing_scores(
        self,
        client: TestClient,
        session,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path,
    ) -> None:
        from app.models import JobListing, ListingStatus
        from app.services.jobsources.scoring import SCORE_VERSION

        listing = JobListing(
            source="greenhouse",
            external_id="e1",
            title="SWE",
            company="Acme",
            url="https://x/jobs/1",
            status=ListingStatus.NEW,
            match_score=88.0,
            score_version=SCORE_VERSION,
        )
        session.add(listing)
        session.commit()

        self._upload(client, monkeypatch, tmp_path, "Jane Doe\nEngineer v2")

        session.expire_all()
        assert session.get(JobListing, listing.id).score_version is None

    def test_identical_resume_keeps_listing_scores(
        self,
        client: TestClient,
        session,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path,
    ) -> None:
        from app.models import JobListing, ListingStatus
        from app.services.jobsources.scoring import SCORE_VERSION

        self._upload(client, monkeypatch, tmp_path, "Jane Doe\nEngineer")
        listing = JobListing(
            source="greenhouse",
            external_id="e1",
            title="SWE",
            company="Acme",
            url="https://x/jobs/1",
            status=ListingStatus.NEW,
            match_score=88.0,
            score_version=SCORE_VERSION,
        )
        session.add(listing)
        session.commit()

        self._upload(client, monkeypatch, tmp_path, "Jane Doe\nEngineer")

        session.expire_all()
        assert session.get(JobListing, listing.id).score_version == SCORE_VERSION


class TestCleanResumeText:
    def test_strips_contact_and_closers(self) -> None:
        from app.services.resume import clean_resume_text

        raw = (
            "Jane Doe\n"
            "jane@example.com | 555-123-4567 | linkedin.com/in/jane\n"
            "Austin, TX\n\n"
            "Experience\n"
            "- Built Python pipelines at Acme\n\n"
            "References available upon request\n"
        )
        clean = clean_resume_text(raw)
        assert "jane@example.com" not in clean
        assert "555-123-4567" not in clean
        assert "linkedin.com" not in clean
        assert "References available" not in clean
        assert "Built Python pipelines" in clean
        assert "Jane Doe" in clean  # name line kept — too risky to detect

    def test_urls_inside_bullets_survive(self) -> None:
        from app.services.resume import clean_resume_text

        raw = "- Shipped https://github.com/me/project for internal tools\n"
        assert "github.com" in clean_resume_text(raw)

    def test_empty(self) -> None:
        from app.services.resume import clean_resume_text

        assert clean_resume_text(None) == ""
        assert clean_resume_text("") == ""


class TestResumeNoise:
    def test_dates_headers_orgs_removed(self) -> None:
        from app.services.resume import clean_resume_text

        raw = (
            "Jane Doe\n"
            "PROFESSIONAL EXPERIENCE\n"
            "Senior Engineer\n"
            "Acme Corporation • Jan 2020 – Present • Austin, TX\n"
            "• Built pipeline tooling in Python\n"
            "2019 – 2020\n"
        )
        clean = clean_resume_text(raw)
        assert "PROFESSIONAL EXPERIENCE" not in clean
        assert "Acme" not in clean
        assert "Austin, TX" not in clean
        assert "Jan 2020" not in clean
        assert "2019 – 2020" not in clean
        assert "Senior Engineer" in clean
        assert "Built pipeline tooling" in clean

    def test_meta_line_keeps_role_segment(self) -> None:
        from app.services.resume import clean_resume_text

        raw = "Graduate RA • Tech Institute • Chicago, IL • Aug 2017 – May 2018\n"
        clean = clean_resume_text(raw)
        assert "Graduate RA" in clean
        assert "Tech Institute" not in clean
        assert "Chicago" not in clean
        assert "Aug 2017" not in clean


class TestResumeFingerprint:
    def test_stable_and_content_sensitive(self) -> None:
        from app.services.resume import resume_fingerprint

        a = resume_fingerprint("Python, FDA experience")
        assert a == resume_fingerprint("Python, FDA experience")
        assert a != resume_fingerprint("Python, FDA, robotics")
        assert len(a) == 16

    def test_ignores_cleaned_noise(self) -> None:
        """Contact details and dates are stripped before hashing — edits
        that only touch them must not invalidate analyses."""
        from app.services.resume import resume_fingerprint

        assert resume_fingerprint("a@b.com • (555) 123-4567\nPython") == (
            resume_fingerprint("x@y.com\nPython • Jan 2020 – Present")
        )

    def test_empty(self) -> None:
        from app.services.resume import fingerprint_resume_text, resume_fingerprint

        assert resume_fingerprint(None) == ""
        assert resume_fingerprint("") == ""
        assert fingerprint_resume_text("") == ""
