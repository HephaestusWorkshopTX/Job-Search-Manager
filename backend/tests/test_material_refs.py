"""Style-reference retrieval: past materials ranked for prompt
injection into tailored-document generation."""

from datetime import datetime, timedelta, timezone

from sqlmodel import Session

from app.models import (
    ApplicationMaterial,
    JobListing,
    ListingStatus,
    MaterialKind,
    MaterialOrigin,
)
from app.services import material_refs


def _mat(
    session: Session,
    kind: MaterialKind = MaterialKind.RESUME,
    text: str | None = None,
    origin: MaterialOrigin = MaterialOrigin.UPLOADED,
    role: str | None = None,
    company: str | None = None,
    listing_id: int | None = None,
    age_days: int = 0,
) -> ApplicationMaterial:
    m = ApplicationMaterial(
        kind=kind,
        filename="doc",
        text=text if text is not None else "x" * 400,
        origin=origin,
        role=role,
        company=company,
        listing_id=listing_id,
        created_at=datetime.now(timezone.utc) - timedelta(days=age_days),
    )
    session.add(m)
    session.commit()
    session.refresh(m)
    return m


def _listing(session: Session) -> JobListing:
    listing = JobListing(
        source="greenhouse",
        external_id="e1",
        title="Bioinformatics Engineer",
        company="Baylor Genetics",
        url="https://x/jobs/1",
        status=ListingStatus.NEW,
    )
    session.add(listing)
    session.commit()
    session.refresh(listing)
    return listing


class TestStyleReferences:
    def test_empty_library_returns_empty(self, session: Session) -> None:
        assert material_refs.style_references(
            session, MaterialKind.RESUME
        ) == ""

    def test_short_and_wrong_kind_excluded(self, session: Session) -> None:
        _mat(session, text="tiny", kind=MaterialKind.RESUME)
        _mat(session, text="y" * 400, kind=MaterialKind.COVER_LETTER)
        assert material_refs.style_references(
            session, MaterialKind.RESUME
        ) == ""

    def test_returns_formatted_block(self, session: Session) -> None:
        _mat(session, role="Bioinformatician", company="Baylor Genetics")
        out = material_refs.style_references(session, MaterialKind.RESUME)
        assert "Style references" in out
        assert "Reference 1" in out
        assert "Bioinformatician" in out

    def test_relevance_beats_recency(self, session: Session) -> None:
        listing = _listing(session)
        # Older but company-relevant material should outrank newer noise.
        _mat(
            session,
            role="Bioinformatics SWE",
            company="Baylor Genetics",
            age_days=30,
        )
        _mat(
            session,
            role="Retail manager",
            company="Unrelated Co",
            age_days=1,
        )
        out = material_refs.style_references(
            session, MaterialKind.RESUME, listing=listing
        )
        first = out.index("Baylor Genetics")
        second = out.index("Unrelated Co")
        assert first < second

    def test_excludes_materials_generated_for_this_listing(
        self, session: Session
    ) -> None:
        listing = _listing(session)
        _mat(session, listing_id=listing.id, origin=MaterialOrigin.GENERATED)
        assert material_refs.style_references(
            session, MaterialKind.RESUME, listing=listing
        ) == ""

    def test_uploaded_outranks_generated(self, session: Session) -> None:
        _mat(
            session,
            origin=MaterialOrigin.GENERATED,
            role="Gen role",
            company="Zeta",
            age_days=1,
        )
        _mat(
            session,
            origin=MaterialOrigin.IMPORTED,
            role="Real sent resume",
            company="Alpha",
            age_days=30,
        )
        out = material_refs.style_references(session, MaterialKind.RESUME)
        assert out.index("Real sent resume") < out.index("Gen role")

    def test_truncates_long_documents(self, session: Session) -> None:
        _mat(session, text="z" * 5000)
        out = material_refs.style_references(session, MaterialKind.RESUME)
        # Header + at most _CHARS_PER_REF of body.
        assert "z" * 1600 not in out
        assert "z" * 1400 in out
