"""Tailored-resume post-processing: contact-info reinsertion and raw input."""

from sqlmodel import Session

from app.models import UserProfile
from app.services.ai.tailor import _contact_block, _ensure_contact_info, _resume
from app.services.resume import clean_resume_text, fingerprint_resume_text

RESUME = """Alex Rivera
Biomedical Engineer | Bioinformatics Scientist | Software Engineer
(555) 014-8920 |  alex.rivera@example.com  |  linkedin.com/in/alexrivera  |  portfolio.example/alex
Denver Metro Area
PROFESSIONAL SUMMARY
Systems and Biomedical Engineer with 10 years of applied experience.
"""


class TestContactBlock:
    def test_extracts_contact_and_location(self) -> None:
        block = _contact_block(RESUME)
        assert block == [
            "(555) 014-8920 |  alex.rivera@example.com  |  linkedin.com/in/alexrivera  |  portfolio.example/alex",
            "Denver Metro Area",
        ]

    def test_keeps_long_links_line_after_contact(self) -> None:
        two_line = (
            "Alex Rivera\n"
            "Engineer\n"
            "(555) 014-8920 | alex@example.com | Denver Metro Area\n"
            "linkedin.com/in/alexrivera | portfolio.example/alex | github.com/ExampleOrg-Project\n"
            "PROFESSIONAL SUMMARY\n"
            "Summary body.\n"
        )
        block = _contact_block(two_line)
        assert len(block) == 2
        assert "github.com/ExampleOrg" in block[1]

    def test_no_contact_returns_empty(self) -> None:
        assert _contact_block("Jane Doe\nEngineer\nEXPERIENCE\nDid things") == []


class TestEnsureContactInfo:
    def test_reinserts_dropped_contact(self) -> None:
        md = "Alex Rivera\nBiomedical Engineer • Specialist\n\nSUMMARY\nText."
        out = _ensure_contact_info(md, RESUME)
        lines = out.split("\n")
        assert "alex.rivera@example.com" in lines[1]
        assert "Denver Metro Area" in lines[2]
        # Tagline preserved after a blank separator.
        assert lines[3] == ""
        assert "Biomedical Engineer • Specialist" in lines[4]

    def test_keeps_existing_contact(self) -> None:
        md = "Jane Doe\njane@x.com | 555-123-4567\n\nSUMMARY\nText."
        assert _ensure_contact_info(md, RESUME) == md

    def test_no_source_contact_leaves_output(self) -> None:
        md = "Jane Doe\nEngineer\n\nSUMMARY"
        bare = "Jane Doe\nEngineer\nEXPERIENCE\nThings"
        assert _ensure_contact_info(md, bare) == md


class TestResumeInputPreservation:
    def test_tailor_preserves_contact_dates_and_headers_with_cleaned_fp(
        self, session: Session
    ) -> None:
        raw = (
            "Alex Rivera\n"
            "(555) 014-8920 | alex@example.com\n"
            "PROFESSIONAL EXPERIENCE\n"
            "100000\n"
            "Acme University • Aug 2020 – May 2024 • Austin, TX\n"
            "- Built clinical data pipelines\n"
        )
        session.add(UserProfile(email="alex@example.com", resume_text=raw))
        session.commit()

        text, fp = _resume(session)
        assert "alex@example.com" in text
        assert "PROFESSIONAL EXPERIENCE" in text
        assert "Aug 2020 – May 2024" in text
        assert "Acme University" in text
        assert "\n100000\n" not in text
        expected_fp = fingerprint_resume_text(
            clean_resume_text(raw.replace("\n100000\n", "\n"))
        )
        assert fp == expected_fp
