"""Structural-preservation tests for tailored resumes: header fields and
every dated entry's title, company/institution, dates, and location."""

from sqlmodel import Session

from app.models import JobListing, ListingStatus, UserProfile
from app.services.ai import tailor as tailor_mod
from app.services.resume_integrity import (
    check_structural_preservation,
    extract_entry_elements,
    extract_header_elements,
)

SOURCE_RESUME = """Alex Rivera
Biomedical Engineer | Systems Engineer
(555) 014-8920 | alex.rivera@example.com | Denver Metro Area
linkedin.com/in/alexrivera | portfolio.example/alex | github.com/ExampleOrg

PROFESSIONAL SUMMARY
Systems engineer with ten years of experience in clinical R&D.

PROFESSIONAL EXPERIENCE
Principal Systems Engineer
Acme Medical Labs • Jun 2022 – Present • Denver, CO
- Led cross-functional clinical software delivery

Senior Research Associate
Example Bio Institute • Aug 2018 – May 2022 • Austin, TX
- Built real-time signal processing pipelines

Graduate Researcher • Example Tech • Chicago, IL • Aug 2016 – May 2018
- Developed medical imaging tools

COMMUNITY & PUBLIC SERVICE
Board Treasurer • Maplewood Civic Association • Boulder, CO | 2023 – Present
- Managed annual operating budget and vendor contracts

EDUCATION
PhD Systems Engineering • Example University • Austin, TX • Aug 2018 – May 2022
BS Biomedical Engineering • Example Tech • Chicago, IL • Aug 2012 – May 2016
"""


class TestExtractors:
    def test_extracts_all_header_elements(self) -> None:
        hdr = extract_header_elements(SOURCE_RESUME)
        assert hdr.name == "Alex Rivera"
        assert hdr.tagline == "Biomedical Engineer | Systems Engineer"
        assert hdr.emails == ["alex.rivera@example.com"]
        assert hdr.phones == ["(555) 014-8920"]
        assert set(hdr.links) == {
            "linkedin.com/in/alexrivera",
            "portfolio.example/alex",
            "github.com/exampleorg",
        }
        assert hdr.locations == ["Denver Metro Area"]

    def test_extracts_all_dated_entries_across_sections(self) -> None:
        entries = extract_entry_elements(SOURCE_RESUME)
        assert len(entries) == 6
        titles = [e.title for e in entries]
        assert "Principal Systems Engineer" in titles
        assert "Senior Research Associate" in titles
        assert "Graduate Researcher" in titles
        assert "Board Treasurer" in titles
        assert "PhD Systems Engineering" in titles
        assert "BS Biomedical Engineering" in titles
        # Each entry carries its company/org, dates, and location.
        for e in entries:
            assert e.orgs, f"missing org on {e}"
            assert e.dates, f"missing dates on {e}"
            assert e.locations, f"missing location on {e}"


class TestHeaderPreservation:
    def test_intact_reformatted_header_passes(self) -> None:
        tailored = SOURCE_RESUME.replace("(555) 014-8920", "555.014.8920").replace(
            "linkedin.com/in/alexrivera",
            "[linkedin.com/in/alexrivera](https://linkedin.com/in/alexrivera)",
        )
        rep = check_structural_preservation(SOURCE_RESUME, tailored)
        assert rep.ok is True
        assert rep.matched_entries == 6

    def test_flags_dropped_email_phone_link_and_location(self) -> None:
        broken = (
            SOURCE_RESUME.replace("alex.rivera@example.com", "")
            .replace("(555) 014-8920", "")
            .replace("github.com/ExampleOrg", "")
            .replace("Denver Metro Area", "")
        )
        rep = check_structural_preservation(SOURCE_RESUME, broken)
        assert rep.ok is False
        header_fields = {m.field for m in rep.missing if m.scope == "header"}
        assert {"email", "phone", "link", "location"} <= header_fields

    def test_tailored_tagline_passes_but_dropped_tagline_fails(self) -> None:
        tailored_tag = SOURCE_RESUME.replace(
            "Biomedical Engineer | Systems Engineer",
            "Clinical Project Manager | Systems Engineer",
        )
        assert check_structural_preservation(SOURCE_RESUME, tailored_tag).ok is True

        dropped_tag = SOURCE_RESUME.replace(
            "Biomedical Engineer | Systems Engineer\n", ""
        )
        rep = check_structural_preservation(SOURCE_RESUME, dropped_tag)
        assert rep.ok is False
        assert any(
            m.scope == "header" and m.field == "tagline" for m in rep.missing
        )


class TestEntryPreservation:
    def test_reworded_bullets_and_dash_variants_pass(self) -> None:
        tailored = (
            SOURCE_RESUME.replace("Jun 2022 – Present", "June 2022 - Present")
            .replace("Aug 2018 – May 2022", "August 2018 — May 2022")
            .replace("PhD Systems Engineering", "**Ph.D. Systems Engineering**")
            .replace(
                "Led cross-functional clinical software delivery",
                "Directed cross-functional clinical validation and risk registers",
            )
        )
        rep = check_structural_preservation(SOURCE_RESUME, tailored)
        assert rep.ok is True

    def test_flags_dropped_dates_on_entry(self) -> None:
        broken = SOURCE_RESUME.replace("• Aug 2018 – May 2022 •", "•")
        rep = check_structural_preservation(SOURCE_RESUME, broken)
        assert rep.ok is False
        assert any(
            m.scope == "entry"
            and m.field == "dates"
            and "2018" in m.expected
            for m in rep.missing
        )

    def test_flags_dropped_company_on_entry(self) -> None:
        broken = SOURCE_RESUME.replace("Acme Medical Labs • ", "")
        rep = check_structural_preservation(SOURCE_RESUME, broken)
        assert rep.ok is False
        assert any(
            m.scope == "entry"
            and m.field == "company"
            and "Acme Medical Labs" in m.expected
            for m in rep.missing
        )

    def test_flags_dropped_location_on_entry(self) -> None:
        broken = SOURCE_RESUME.replace(" • Chicago, IL", "")
        rep = check_structural_preservation(SOURCE_RESUME, broken)
        assert rep.ok is False
        missing_locs = [
            m for m in rep.missing
            if m.scope == "entry" and m.field == "location" and m.expected == "Chicago, IL"
        ]
        # Both Graduate Researcher and BS Biomedical Engineering had Chicago, IL.
        assert len(missing_locs) == 2

    def test_flags_dropped_location_in_bulletized_parenthesized_entry(self) -> None:
        broken = SOURCE_RESUME.replace(
            "Graduate Researcher • Example Tech • Chicago, IL • Aug 2016 – May 2018\n"
            "- Developed medical imaging tools",
            "* **Graduate Researcher (Example Tech | Aug 2016 – May 2018):** "
            "Developed medical imaging tools.",
        )
        rep = check_structural_preservation(SOURCE_RESUME, broken)
        assert rep.ok is False
        assert any(
            m.scope == "entry"
            and m.entry == "Graduate Researcher"
            and m.field == "location"
            and m.expected == "Chicago, IL"
            for m in rep.missing
        )

    def test_flags_dropped_entire_entry(self) -> None:
        broken = SOURCE_RESUME.replace(
            "Board Treasurer • Maplewood Civic Association • Boulder, CO | 2023 – Present\n"
            "- Managed annual operating budget and vendor contracts\n",
            "",
        )
        rep = check_structural_preservation(SOURCE_RESUME, broken)
        assert rep.ok is False
        board_missing = {
            m.field for m in rep.missing if m.entry == "Board Treasurer"
        }
        assert {"title", "company", "dates", "location"} <= board_missing


class TestTailorIntegrityGate:
    def test_run_apply_repairs_dropped_structural_elements(
        self, session: Session, monkeypatch
    ) -> None:
        session.add(
            UserProfile(email="alex.rivera@example.com", resume_text=SOURCE_RESUME)
        )
        listing = JobListing(
            source="greenhouse",
            external_id="int-1",
            title="Clinical PM",
            company="Sample Health",
            url="https://example.com/jobs/1",
            description="Manage clinical projects and validation readiness.",
            status=ListingStatus.SAVED,
        )
        session.add(listing)
        session.commit()
        session.refresh(listing)

        # First LLM reply drops Chicago, IL and dates on one entry; repair pass restores them.
        broken_first = SOURCE_RESUME.replace(" • Chicago, IL", "")
        replies = iter([broken_first, SOURCE_RESUME])
        calls: list[list[dict]] = []

        def fake_chat(messages, **kwargs):
            calls.append(messages)
            return next(replies)

        monkeypatch.setattr(tailor_mod, "chat", fake_chat)
        monkeypatch.setattr(tailor_mod, "_measure_pages", lambda *a, **k: 2)

        tailor_mod._run_apply(
            session,
            listing,
            [{"id": "c1", "detail": "Highlight validation readiness"}],
            [],
        )

        assert len(calls) == 2
        assert "Chicago, IL" in calls[1][1]["content"]
        assert listing.tailored_resume["status"] == "done"
        assert listing.tailored_resume["integrity"]["ok"] is True
        assert "Chicago, IL" in listing.tailored_resume["markdown"]

    def test_tightening_pass_cannot_strip_structural_elements(
        self, session: Session, monkeypatch
    ) -> None:
        session.add(
            UserProfile(
                email="alex.rivera@example.com",
                resume_text=SOURCE_RESUME,
                resume_length_limit="2 pages",
            )
        )
        listing = JobListing(
            source="greenhouse",
            external_id="int-2",
            title="Clinical PM",
            company="Sample Health",
            url="https://example.com/jobs/2",
            description="Manage clinical projects.",
            status=ListingStatus.SAVED,
        )
        session.add(listing)
        session.commit()
        session.refresh(listing)

        # Initial pass is structurally intact (renders 3 pages); tightening
        # pass cheats by deleting Austin, TX and dates — must be rejected.
        destructive_tighten = SOURCE_RESUME.replace(" • Austin, TX", "")
        replies = iter([SOURCE_RESUME, destructive_tighten])
        monkeypatch.setattr(tailor_mod, "chat", lambda *a, **k: next(replies))
        monkeypatch.setattr(tailor_mod, "_measure_pages", lambda *a, **k: 3)

        tailor_mod._run_apply(
            session,
            listing,
            [{"id": "c1", "detail": "Highlight project plans"}],
            [],
        )

        assert listing.tailored_resume["integrity"]["ok"] is True
        assert "Austin, TX" in listing.tailored_resume["markdown"]
