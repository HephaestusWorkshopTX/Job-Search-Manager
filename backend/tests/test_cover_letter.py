"""Tests for cover-letter style reference retrieval, generation metadata,
and branded DOCX/PDF export using the master resume letterhead."""

import io
from pathlib import Path

import pytest
from docx import Document
from docx.shared import Pt, RGBColor
from fastapi.testclient import TestClient
from sqlmodel import Session

from app.api.materials import _detect_material_kind
from app.models import (
    ApplicationMaterial,
    JobListing,
    ListingStatus,
    MaterialKind,
    MaterialOrigin,
    UserProfile,
)
from app.services import cover_letter_docx, material_refs, resume_docx, resume_pdf
from app.services.ai import coverletter as cover_mod

_SOURCE_RESUME = """Alex Rivera
Biomedical Engineer | Systems Engineer
(555) 014-8920 | alex.rivera@example.com | Denver Metro Area
linkedin.com/in/alexrivera | github.com/ExampleOrg

PROFESSIONAL EXPERIENCE
Senior Systems Engineer
Acme Medical Labs • Aug 2020 – Present • Denver, CO
- Led cross-functional clinical software validation
"""

_SAMPLE_LETTER = """Dear Sample Health Hiring Team,

I am applying for the Clinical Project Manager role at Sample Health. My background leading translational software and regulatory deliverables aligns directly with your clinical development priorities.

Across my work at Acme Medical Labs, I managed project timelines, risk registers, and validation readiness for multi-team clinical releases.

Sincerely,
Alex Rivera
"""


def _make_master(path: Path) -> None:
    doc = Document()
    n = doc.add_paragraph("Alex Rivera")
    n.runs[0].font.size = Pt(22)
    n.runs[0].font.color.rgb = RGBColor(0x04, 0x90, 0x93)
    tag = doc.add_paragraph("Biomedical Engineer | Systems Engineer")
    tag.runs[0].bold = True
    c = doc.add_paragraph("(555) 014-8920 | alex.rivera@example.com")
    c.runs[0].font.size = Pt(10)
    c.runs[0].font.color.rgb = RGBColor(0x3C, 0x7A, 0x7B)
    doc.add_paragraph("EXPERIENCE", style="Heading 1")
    doc.add_paragraph("Delivered clinical validation pipelines", style="List Bullet")
    doc.save(path)


class TestMaterialKindAndRefs:
    def test_detects_cover_letter_with_letterhead_above_salutation(self) -> None:
        text = (
            "Alex Rivera\n"
            "(555) 014-8920 | alex@example.com\n\n"
            "November 11, 2026\n\n"
            "Sample Health Team\n"
            "Dear Hiring Committee,\n\n"
            "I am applying for the project manager role.\n\n"
            "Sincerely,\nAlex Rivera"
        )
        assert _detect_material_kind("application-note.docx", text) == MaterialKind.COVER_LETTER

    def test_style_references_picks_up_cover_letters_and_blocks_cross_leak(
        self, session: Session
    ) -> None:
        cl_body = (
            "Dear Sample Health Hiring Team,\n\n"
            "I managed clinical project timelines, validation readiness, and risk "
            "registers across translational engineering teams for five years, "
            "partnering directly with clinical and regulatory stakeholders."
        )
        res_body = (
            "Alex Rivera\nBiomedical Engineer\nPROFESSIONAL EXPERIENCE\n"
            "Acme Medical Labs • 2020 – 2025 • Denver, CO\n"
            "- Engineered automated validation pipelines and software releases "
            "for clinical R&D teams across multiple hospital sites."
        )
        # Simulate an older upload where a cover letter landed with kind=RESUME.
        session.add(
            ApplicationMaterial(
                kind=MaterialKind.RESUME,
                origin=MaterialOrigin.UPLOADED,
                filename="AlexRivera_ClinicalPM_CoverLetter.docx",
                text=cl_body,
            )
        )
        session.add(
            ApplicationMaterial(
                kind=MaterialKind.RESUME,
                origin=MaterialOrigin.UPLOADED,
                filename="26-12-13_AlexRivera_Resume.docx",
                text=res_body,
            )
        )
        session.commit()

        listing = JobListing(
            source="linkedin",
            external_id="cl-1",
            title="Clinical Project Manager",
            company="Sample Health",
            url="https://example.com/jobs/cl-1",
            description="Manage clinical project timelines and risk registers.",
            status=ListingStatus.SAVED,
        )
        cl_text, cl_names = material_refs.style_references_with_names(
            session, MaterialKind.COVER_LETTER, listing=listing
        )
        assert cl_names == ["AlexRivera_ClinicalPM_CoverLetter.docx"]
        assert "Dear Sample Health Hiring Team" in cl_text

        res_text, res_names = material_refs.style_references_with_names(
            session, MaterialKind.RESUME, listing=listing
        )
        assert res_names == ["26-12-13_AlexRivera_Resume.docx"]
        assert "Dear Sample Health Hiring Team" not in res_text


class TestCoverLetterExport:
    def test_docx_includes_matching_letterhead_and_dedupes_top(
        self, tmp_path
    ) -> None:
        master = tmp_path / "master.docx"
        _make_master(master)
        # Even if the letter text repeats name/contact at the top, letterhead
        # should appear once cleanly above the date and salutation.
        dup_letter = "Alex Rivera\n(555) 014-8920 | alex.rivera@example.com\n\n" + _SAMPLE_LETTER
        data = cover_letter_docx.cover_letter_to_docx(
            dup_letter, master, source_resume_text=_SOURCE_RESUME, date_str="December 17, 2026"
        )
        doc = Document(io.BytesIO(data))
        texts = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
        assert texts[0] == "Alex Rivera"
        assert any("alex.rivera@example.com" in t for t in texts[:3])
        assert "December 17, 2026" in texts
        assert any(t.startswith("Dear Sample Health Hiring Team") for t in texts)
        # Duplicate contact line from letter body must not repeat.
        contact_hits = [t for t in texts if "alex.rivera@example.com" in t]
        assert len(contact_hits) == 1

    def test_single_newline_letter_keeps_separate_paragraphs_and_dedupes_links(
        self, tmp_path
    ) -> None:
        master = tmp_path / "master.docx"
        _make_master(master)
        single_nl_letter = "\n".join([
            "Alex Rivera",
            "(555) 014-8920 | alex.rivera@example.com | Denver Metro Area",
            "linkedin.com/in/alexrivera | github.com/ExampleOrg",
            "Sample Health",
            "Hiring Committee",
            "Dear Sample Health Hiring Team,",
            "First paragraph describing clinical validation and project delivery.",
            "Second paragraph connecting systems leadership to clinical milestones.",
            "Sincerely,",
            "Alex Rivera",
        ])
        data = cover_letter_docx.cover_letter_to_docx(
            single_nl_letter,
            master,
            source_resume_text=_SOURCE_RESUME,
            date_str="December 17, 2026",
        )
        doc = Document(io.BytesIO(data))
        texts = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
        assert "Dear Sample Health Hiring Team," in texts
        assert "First paragraph describing clinical validation and project delivery." in texts
        assert "Second paragraph connecting systems leadership to clinical milestones." in texts
        assert "Sincerely," in texts
        assert texts[-1] == "Alex Rivera"
        # Recipient address preserved; candidate links not duplicated.
        assert "Sample Health" in texts
        assert sum(1 for t in texts if "linkedin.com/in/alexrivera" in t) == 1

    @pytest.mark.skipif(
        not resume_pdf.libreoffice_available(), reason="LibreOffice not installed"
    )
    def test_cover_letter_endpoints_return_1_page_pdf_and_docx(
        self, client: TestClient, session: Session, tmp_path, monkeypatch
    ) -> None:
        resume_dir = tmp_path / "resumes"
        resume_dir.mkdir()
        monkeypatch.setattr(resume_docx, "_RESUME_DIR", resume_dir)
        _make_master(resume_dir / "cv.docx")

        session.add(
            UserProfile(
                email="alex.rivera@example.com",
                resume_filename="cv.docx",
                resume_text=_SOURCE_RESUME,
            )
        )
        listing = JobListing(
            source="linkedin",
            external_id="cl-2",
            title="Clinical PM",
            company="Sample Health",
            url="https://example.com/jobs/cl-2",
            status=ListingStatus.SAVED,
            cover_letter={"status": "done", "markdown": _SAMPLE_LETTER},
        )
        session.add(listing)
        session.commit()
        session.refresh(listing)

        docx_resp = client.get(f"/api/listings/{listing.id}/cover-letter.docx")
        assert docx_resp.status_code == 200
        assert docx_resp.content[:2] == b"PK"

        pdf_resp = client.get(f"/api/listings/{listing.id}/cover-letter.pdf")
        assert pdf_resp.status_code == 200
        assert pdf_resp.content[:5] == b"%PDF-"
        assert resume_pdf.pdf_page_count(pdf_resp.content) == 1

    def test_generate_records_references_and_word_count(
        self, session: Session, monkeypatch
    ) -> None:
        session.add(
            UserProfile(
                email="alex.rivera@example.com",
                resume_text=_SOURCE_RESUME,
            )
        )
        session.add(
            ApplicationMaterial(
                kind=MaterialKind.COVER_LETTER,
                origin=MaterialOrigin.UPLOADED,
                filename="Sample_CoverLetter.docx",
                text=_SAMPLE_LETTER + " Extra context describing clinical project leadership in detail.",
            )
        )
        listing = JobListing(
            source="linkedin",
            external_id="cl-3",
            title="Clinical PM",
            company="Sample Health",
            url="https://example.com/jobs/cl-3",
            description="Lead clinical development projects and risk registers.",
            status=ListingStatus.SAVED,
        )
        session.add(listing)
        session.commit()
        session.refresh(listing)

        monkeypatch.setattr(cover_mod, "chat", lambda *a, **k: _SAMPLE_LETTER)
        cover_mod._run(session, listing)

        assert listing.cover_letter["status"] == "done"
        assert listing.cover_letter["references"] == ["Sample_CoverLetter.docx"]
        assert listing.cover_letter["word_count"] == len(_SAMPLE_LETTER.split())


class TestCoverLetterReviewAndRevise:
    def _seed(self, session: Session, markdown: str = _SAMPLE_LETTER) -> JobListing:
        session.add(
            UserProfile(
                email="alex.rivera@example.com",
                resume_text=_SOURCE_RESUME,
            )
        )
        listing = JobListing(
            source="linkedin",
            external_id="cl-rev-1",
            title="Clinical PM",
            company="Sample Health",
            url="https://example.com/jobs/cl-rev-1",
            description="Lead clinical development timelines, risk registers, and regulatory validation.",
            status=ListingStatus.SAVED,
            cover_letter={
                "status": "done",
                "markdown": markdown,
                "draft_hash": cover_mod.draft_hash(markdown),
                "word_count": len(markdown.split()),
            },
        )
        session.add(listing)
        session.commit()
        session.refresh(listing)
        return listing

    def test_review_stores_structured_feedback_without_mutating_draft(
        self, session: Session, monkeypatch
    ) -> None:
        listing = self._seed(session)
        review_json = """```json
        {
          "overall_score": 84,
          "summary": "Clear alignment to clinical project leadership.",
          "voice_match": "Direct and grounded.",
          "length_assessment": "Concise and well within one page.",
          "strengths": ["Concrete validation background"],
          "covered_priorities": ["Risk registers", "Timeline leadership"],
          "missed_priorities": ["Regulatory submission milestones"],
          "cliches_or_flags": [],
          "suggestions": [
            {
              "target": "Paragraph 2",
              "issue": "Could quantify team scope.",
              "suggestion": "Mention cross-functional clinical software validation scope from Acme Medical Labs."
            }
          ]
        }
        ```"""
        monkeypatch.setattr(cover_mod, "chat", lambda *a, **k: review_json)

        cover_mod._run_review(session, listing)

        assert listing.cover_letter["markdown"] == _SAMPLE_LETTER
        review = listing.cover_letter["review"]
        assert review["status"] == "done"
        assert review["overall_score"] == 84
        assert review["draft_hash"] == cover_mod.draft_hash(_SAMPLE_LETTER)
        assert review["missed_priorities"] == ["Regulatory submission milestones"]
        assert len(review["suggestions"]) == 1
        assert review["suggestions"][0]["target"] == "Paragraph 2"

    def test_review_unparseable_output_preserves_draft(
        self, session: Session, monkeypatch
    ) -> None:
        listing = self._seed(session)
        monkeypatch.setattr(cover_mod, "chat", lambda *a, **k: "not json at all")

        cover_mod._run_review(session, listing)

        assert listing.cover_letter["markdown"] == _SAMPLE_LETTER
        assert listing.cover_letter["review"]["status"] == "error"

    def test_revise_preserves_previous_markdown_and_uses_instructions(
        self, session: Session, monkeypatch
    ) -> None:
        listing = self._seed(session)
        captured: list[str] = []

        def fake_chat(messages, **_kwargs):
            captured.append(messages[-1]["content"])
            return (
                "Dear Sample Health Hiring Team,\n\n"
                "Revised opening tailored to clinical validation milestones.\n\n"
                "Sincerely,\nAlex Rivera"
            )

        monkeypatch.setattr(cover_mod, "chat", fake_chat)
        cover_mod._run_revise(
            session,
            listing,
            instructions="Keep it crisp and highlight validation milestones.",
            use_review=True,
        )

        assert "Keep it crisp and highlight validation milestones." in captured[0]
        assert listing.cover_letter["previous_markdown"] == _SAMPLE_LETTER.strip()
        assert "Revised opening" in listing.cover_letter["markdown"]
        assert listing.cover_letter["revising"]["status"] == "done"
        assert listing.cover_letter["word_count"] == len(
            listing.cover_letter["markdown"].split()
        )

    def test_revise_empty_output_keeps_user_draft_intact(
        self, session: Session, monkeypatch
    ) -> None:
        listing = self._seed(session)
        monkeypatch.setattr(cover_mod, "chat", lambda *a, **k: "   ")

        cover_mod._run_revise(session, listing, instructions="Tighten opening")

        assert listing.cover_letter["markdown"] == _SAMPLE_LETTER
        assert listing.cover_letter["revising"]["status"] == "error"

    def test_review_and_revise_endpoints_persist_inline_edits(
        self, client: TestClient, session: Session, monkeypatch
    ) -> None:
        import app.api.listings as listings_api

        listing = self._seed(session)
        monkeypatch.setattr(listings_api, "llm_available", lambda: True)
        monkeypatch.setattr(listings_api, "review_cover_letter", lambda _id: None)
        monkeypatch.setattr(listings_api, "revise_cover_letter", lambda *_a: None)

        edited = "Dear Sample Health Hiring Team,\n\nHand-edited paragraph.\n\nSincerely,\nAlex Rivera"
        put_resp = client.put(
            f"/api/listings/{listing.id}/cover-letter", json={"markdown": edited}
        )
        assert put_resp.status_code == 200
        assert put_resp.json()["cover_letter"]["word_count"] == len(edited.split())
        assert put_resp.json()["cover_letter"]["draft_hash"] == cover_mod.draft_hash(edited)

        edited2 = edited + "\nOne more note."
        rev_resp = client.post(
            f"/api/listings/{listing.id}/cover-letter/review",
            json={"markdown": edited2},
        )
        assert rev_resp.status_code == 200
        body = rev_resp.json()["cover_letter"]
        assert body["markdown"] == edited2
        assert body["review"]["status"] == "running"

        polish_resp = client.post(
            f"/api/listings/{listing.id}/cover-letter/revise",
            json={"instructions": "Trim last sentence", "use_review": True},
        )
        assert polish_resp.status_code == 200
        assert polish_resp.json()["cover_letter"]["revising"]["status"] == "running"
        assert polish_resp.json()["cover_letter"]["revising"]["instructions"] == "Trim last sentence"

        empty_listing = JobListing(
            source="linkedin",
            external_id="cl-rev-empty",
            title="Clinical PM",
            company="Sample Health",
            url="https://example.com/jobs/cl-rev-empty",
            status=ListingStatus.SAVED,
        )
        session.add(empty_listing)
        session.commit()
        session.refresh(empty_listing)
        assert (
            client.post(f"/api/listings/{empty_listing.id}/cover-letter/review").status_code
            == 409
        )
        assert (
            client.post(
                f"/api/listings/{empty_listing.id}/cover-letter/revise",
                json={"instructions": "Polish"},
            ).status_code
            == 409
        )


class TestHistoryVoiceStyleRulesAndFingerprint:
    def test_tailor_resume_fingerprint_matches_profile_with_xml_noise(
        self, session: Session
    ) -> None:
        from app.services.ai import tailor as tailor_mod

        noisy_resume = "100000\n" + _SOURCE_RESUME
        profile = UserProfile(
            email="alex.rivera@example.com",
            resume_text=noisy_resume,
        )
        session.add(profile)
        session.commit()
        session.refresh(profile)

        raw, fp = tailor_mod._resume(session)
        assert "100000" not in raw
        assert fp == profile.resume_fingerprint

    def test_reference_excerpt_preserves_opening_and_closing_signoff(self) -> None:
        long_letter = (
            "Dear Sample Health Team,\n\n"
            + ("I led clinical software validation across teams. " * 90)
            + "\n\nAll the best,\nAlex Rivera"
        )
        excerpt = material_refs._excerpt_preserving_edges(long_letter, max_chars=800)
        assert len(excerpt) <= 820
        assert excerpt.startswith("Dear Sample Health Team,")
        assert "All the best,\nAlex Rivera" in excerpt

    def test_generate_extracts_voice_profile_and_injects_style_rules(
        self, session: Session, monkeypatch
    ) -> None:
        session.add(
            UserProfile(
                email="alex.rivera@example.com",
                resume_text=_SOURCE_RESUME,
                cover_letter_style_rules=["Always sign off with All the best,"],
            )
        )
        session.add(
            ApplicationMaterial(
                kind=MaterialKind.COVER_LETTER,
                origin=MaterialOrigin.UPLOADED,
                filename="Sample_CoverLetter.docx",
                text=_SAMPLE_LETTER + " Detailed project narrative describing clinical leadership.",
            )
        )
        listing = JobListing(
            source="linkedin",
            external_id="cl-voice-1",
            title="Clinical PM",
            company="Sample Health",
            url="https://example.com/jobs/cl-voice-1",
            description="Manage clinical validation milestones and project timelines.",
            status=ListingStatus.SAVED,
        )
        session.add(listing)
        session.commit()
        session.refresh(listing)

        prompts_seen: list[str] = []

        def fake_chat(messages, **_kwargs):
            prompts_seen.append(messages[-1]["content"])
            if len(prompts_seen) == 1:
                return "- Uses direct openings\n- Warm closing"
            return _SAMPLE_LETTER

        monkeypatch.setattr(cover_mod, "chat", fake_chat)
        cover_mod._run(session, listing)

        assert len(prompts_seen) == 2
        assert "Uses direct openings" in prompts_seen[1]
        assert "Always sign off with All the best," in prompts_seen[1]
        assert listing.cover_letter["voice_profile"] == "- Uses direct openings\n- Warm closing"

    def test_draft_history_caps_at_three_and_restores_snapshot(
        self, client: TestClient, session: Session
    ) -> None:
        listing = JobListing(
            source="linkedin",
            external_id="cl-hist-1",
            title="Clinical PM",
            company="Sample Health",
            url="https://example.com/jobs/cl-hist-1",
            status=ListingStatus.SAVED,
            cover_letter={
                "status": "done",
                "markdown": "Draft 1 body",
                "draft_hash": cover_mod.draft_hash("Draft 1 body"),
                "word_count": 3,
            },
        )
        session.add(listing)
        session.commit()
        session.refresh(listing)

        for n in (2, 3, 4, 5):
            r = client.put(
                f"/api/listings/{listing.id}/cover-letter",
                json={"markdown": f"Draft {n} body"},
            )
            assert r.status_code == 200

        cl = client.get(f"/api/listings/{listing.id}").json()["cover_letter"]
        assert cl["markdown"] == "Draft 5 body"
        assert len(cl["history"]) == 3
        assert [h["markdown"] for h in cl["history"]] == [
            "Draft 4 body",
            "Draft 3 body",
            "Draft 2 body",
        ]

        target_id = cl["history"][1]["id"]
        restored = client.post(
            f"/api/listings/{listing.id}/cover-letter/restore",
            json={"draft_id": target_id},
        )
        assert restored.status_code == 200
        restored_cl = restored.json()["cover_letter"]
        assert restored_cl["markdown"] == "Draft 3 body"
        assert restored_cl["history"][0]["markdown"] == "Draft 5 body"
        assert len(restored_cl["history"]) == 3

    def test_profile_style_rules_and_letter_preview_endpoint(
        self, client: TestClient, session: Session, tmp_path, monkeypatch
    ) -> None:
        resume_dir = tmp_path / "resumes"
        resume_dir.mkdir()
        monkeypatch.setattr(resume_docx, "_RESUME_DIR", resume_dir)
        _make_master(resume_dir / "cv.docx")

        session.add(
            UserProfile(
                email="alex.rivera@example.com",
                resume_filename="cv.docx",
                resume_text=_SOURCE_RESUME,
            )
        )
        session.commit()

        add1 = client.post(
            "/api/profile/cover-letter-rules",
            json={"rule": "Use contractions naturally"},
        )
        assert add1.status_code == 200
        assert add1.json()["cover_letter_style_rules"] == ["Use contractions naturally"]

        # Case-insensitive dedupe
        add2 = client.post(
            "/api/profile/cover-letter-rules",
            json={"rule": "use contractions naturally"},
        )
        assert add2.json()["cover_letter_style_rules"] == ["Use contractions naturally"]

        prof = client.get("/api/profile").json()
        assert prof["cover_letter_style_rules"] == ["Use contractions naturally"]

        rem = client.request(
            "DELETE",
            "/api/profile/cover-letter-rules",
            json={"rule": "Use contractions naturally"},
        )
        assert rem.status_code == 200
        assert rem.json()["cover_letter_style_rules"] == []

        prev = client.get("/api/profile/resume/letter-preview.docx")
        assert prev.status_code == 200
        assert prev.content[:2] == b"PK"
        doc = Document(io.BytesIO(prev.content))
        texts = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
        assert texts[0] == "Alex Rivera"
        assert any("Dear Hiring Team," in t for t in texts)

    def test_missing_skills_injected_into_cover_letter_generate_review_revise_and_tailor(
        self, session: Session, monkeypatch
    ) -> None:
        from app.services.ai import tailor as tailor_mod

        session.add(
            UserProfile(
                email="alex.rivera@example.com",
                resume_text=_SOURCE_RESUME,
                missing_skills=["wet-lab PCR assays", "FDA 510(k) lead author"],
            )
        )
        listing = JobListing(
            source="linkedin",
            external_id="cl-miss-1",
            title="Clinical PM",
            company="Sample Health",
            url="https://example.com/jobs/cl-miss-1",
            description="Lead clinical validation, wet-lab PCR assays, and regulatory milestones.",
            status=ListingStatus.SAVED,
            match_analysis={
                "status": "done",
                "requirements": [
                    {"requirement": "wet-lab PCR assays", "verdict": "missing"}
                ],
            },
        )
        session.add(listing)
        session.commit()
        session.refresh(listing)

        captured_cover: list[str] = []

        def fake_cover_chat(messages, **_kwargs):
            captured_cover.append(messages[-1]["content"])
            if "Return ONLY a single valid JSON object" in messages[-1]["content"]:
                return '{"overall_score": 80, "summary": "ok", "suggestions": []}'
            return _SAMPLE_LETTER

        monkeypatch.setattr(cover_mod, "chat", fake_cover_chat)

        cover_mod._run(session, listing)
        cover_mod._run_review(session, listing)
        cover_mod._run_revise(session, listing, instructions="Tighten opening")

        assert len(captured_cover) == 3
        for prompt_text in captured_cover:
            assert "wet-lab PCR assays" in prompt_text
            assert "FDA 510(k) lead author" in prompt_text

        captured_tailor: list[str] = []

        def fake_tailor_chat(messages, **_kwargs):
            captured_tailor.append(messages[-1]["content"])
            return '{"changes": [], "structural": [], "notes": ""}'

        monkeypatch.setattr(tailor_mod, "chat", fake_tailor_chat)
        tailor_mod._run_plan(session, listing)
        assert len(captured_tailor) == 1
        assert "wet-lab PCR assays" in captured_tailor[0]
        assert "FDA 510(k) lead author" in captured_tailor[0]

    def test_preliminary_match_and_match_report_inform_cover_letter_prompts(
        self, session: Session, monkeypatch
    ) -> None:
        session.add(
            UserProfile(
                email="alex.rivera@example.com",
                resume_text=_SOURCE_RESUME,
            )
        )
        listing = JobListing(
            source="linkedin",
            external_id="cl-match-1",
            title="Clinical PM",
            company="Sample Health",
            url="https://example.com/jobs/cl-match-1",
            description="Lead clinical validation, risk registers, and GMP manufacturing.",
            status=ListingStatus.SAVED,
            match_score=87.4,
            match_breakdown={
                "score": 87.4,
                "domain": 92.0,
                "semantic": 84.0,
                "keywords": 80.0,
                "fit_flags": [
                    {"code": "missing-skill", "label": "GMP manufacturing"},
                    {"code": "applied-sim", "label": "Similar to applied roles", "tone": "good"},
                ],
            },
            match_analysis={
                "status": "done",
                "fit_score": 82,
                "summary": "Strong validation fit; lacks GMP manufacturing.",
                "requirements": [
                    {
                        "text": "Clinical software validation leadership",
                        "verdict": "matched",
                        "evidence": "Led cross-functional clinical software validation at Acme Medical Labs",
                    },
                    {
                        "text": "Risk register management",
                        "verdict": "partial",
                        "evidence": "Coordinated release readiness reviews",
                    },
                    {
                        "text": "GMP manufacturing floor operations",
                        "verdict": "missing",
                        "evidence": "",
                    },
                ],
                "resume_items": [
                    {"text": "Led cross-functional clinical software validation", "verdict": "used"}
                ],
            },
        )
        session.add(listing)
        session.commit()
        session.refresh(listing)

        captured: list[str] = []

        def fake_chat(messages, **_kwargs):
            captured.append(messages[-1]["content"])
            if "Return ONLY a single valid JSON object" in messages[-1]["content"]:
                return '{"overall_score": 85, "summary": "grounded", "suggestions": []}'
            return _SAMPLE_LETTER

        monkeypatch.setattr(cover_mod, "chat", fake_chat)

        cover_mod._run(session, listing)
        assert listing.cover_letter["used_match_report"] is True
        cover_mod._run_review(session, listing)
        cover_mod._run_revise(session, listing, instructions="Keep tight")

        assert len(captured) == 3
        for prompt_text in captured:
            assert "overall 87.4/100" in prompt_text
            assert "GMP manufacturing" in prompt_text
            assert "Clinical software validation leadership" in prompt_text
            assert "Led cross-functional clinical software validation at Acme Medical Labs" in prompt_text
            assert "GMP manufacturing floor operations" in prompt_text


def test_format_review_for_revision_includes_voice_length_flags_and_suggestions():
    review = {
        "status": "done",
        "overall_score": 74,
        "summary": "Good technical facts, but opening feels generic and runs long.",
        "voice_match": "Stiff corporate opener; use direct contractions like past letters.",
        "length_assessment": "At 440 words this risks spilling past 1 page — cut ~80 words.",
        "strengths": ["Concrete QA automation metrics"],
        "covered_priorities": ["Python validation pipelines"],
        "missed_priorities": ["Cross-functional milestone tracking"],
        "cliches_or_flags": ["Overstatement: 'aligns closely with' corporate filler"],
        "suggestions": [
            {
                "target": "Opening",
                "issue": "Generic corporate phrasing",
                "suggestion": "Lead with your 6-to-18 engineer validation project.",
            }
        ],
    }
    formatted = cover_mod._format_review_for_revision(review)
    assert "74/100" in formatted
    assert "Stiff corporate opener" in formatted
    assert "cut ~80 words" in formatted
    assert "aligns closely with" in formatted
    assert "Cross-functional milestone tracking" in formatted
    assert "[Opening]" in formatted
    assert "Concrete QA automation metrics" in formatted
