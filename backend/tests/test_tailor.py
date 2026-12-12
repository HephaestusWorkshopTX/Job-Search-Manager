"""Tailored-resume post-processing: contact-info reinsertion."""

from app.services.ai.tailor import _contact_block, _ensure_contact_info

RESUME = """Alex Rivera
Biomedical Engineer | Bioinformatics Scientist | Software Engineer
(555) 014-8920 |  alex.rivera@example.com  |  linkedin.com/in/alexrivera  |  portfolio.example/alex
Dallas-Fort Worth Metroplex
PROFESSIONAL SUMMARY
Systems and Biomedical Engineer with 10 years of applied experience.
"""


class TestContactBlock:
    def test_extracts_contact_and_location(self) -> None:
        block = _contact_block(RESUME)
        assert block == [
            "(555) 014-8920 |  alex.rivera@example.com  |  linkedin.com/in/alexrivera  |  portfolio.example/alex",
            "Dallas-Fort Worth Metroplex",
        ]

    def test_no_contact_returns_empty(self) -> None:
        assert _contact_block("Jane Doe\nEngineer\nEXPERIENCE\nDid things") == []


class TestEnsureContactInfo:
    def test_reinserts_dropped_contact(self) -> None:
        md = "Alex Rivera\nBiomedical Engineer • Specialist\n\nSUMMARY\nText."
        out = _ensure_contact_info(md, RESUME)
        lines = out.split("\n")
        assert "alex.rivera@example.com" in lines[1]
        assert "Dallas-Fort Worth Metroplex" in lines[2]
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
