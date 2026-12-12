"""Listing scoring + save/dismiss endpoint tests."""

from sqlmodel import Session, select

from app.models import Application, JobListing, ListingStatus, UserProfile
from app.services.jobsources.role import parse_role_keywords
from app.services.jobsources.scoring import (
    blended_score,
    domain_coverage,
    match_score,
    significant_terms,
)


class TestScoring:
    def test_coverage_score(self) -> None:
        resume = "Senior Python engineer with FDA quality systems and medical device experience."
        job = "We need a Python engineer. FDA quality systems and medical device knowledge required."
        score = match_score(job, resume)
        assert score is not None and score > 0

    def test_no_overlap_scores_low(self) -> None:
        resume = "nurse with patient care experience"
        job = "Kubernetes platform engineer golang terraform aws"
        score = match_score(job, resume)
        assert score is not None and score < 10

    def test_missing_inputs_return_none(self) -> None:
        assert match_score(None, "resume") is None
        assert match_score("job", None) is None
        assert match_score("", "") is None

    def test_stopwords_excluded(self) -> None:
        terms = significant_terms("The team will work on this role")
        assert "the" not in terms and "team" not in terms and "role" not in terms


class TestDomainCoverage:
    def test_full_and_partial_phrase_coverage(self) -> None:
        rf = parse_role_keywords("medical device development, data science")
        assert domain_coverage(
            "Role in medical device development and data science pipelines.", rf
        ) == 100.0
        # One of two phrases fully present → 50%.
        assert domain_coverage("medical device development role", rf) == 50.0

    def test_prefix_tolerant_matching(self) -> None:
        rf = parse_role_keywords("biomedical engineering")
        # "engineer" prefix-matches keyword "engineering" (len >= 4 rule).
        assert domain_coverage("biomedical engineer needed", rf) == 100.0

    def test_missing_inputs_return_none(self) -> None:
        rf = parse_role_keywords("data science")
        assert domain_coverage(None, rf) is None
        assert domain_coverage("data science job", None) is None
        assert domain_coverage("data science job", parse_role_keywords(None)) is None


class TestBlendedScore:
    def test_single_component_passthrough(self) -> None:
        # No semantic vector, no role keywords → keyword component alone,
        # weights renormalize to it.
        score, breakdown = blended_score(
            "python kubernetes terraform job",
            "python kubernetes terraform resume",
        )
        assert score is not None
        assert breakdown["score"] == score
        assert breakdown["keywords"] is not None
        assert "semantic" not in breakdown and "domain" not in breakdown
        assert breakdown["weights"] == {"keywords": 0.30}
        assert breakdown["raw"]["keywords"] is not None

    def test_components_normalized_and_weighted(self) -> None:
        rf = parse_role_keywords("data science")
        score, breakdown = blended_score(
            "data science machine learning role",
            "data science python resume",
            semantic=60.0,
            role_kw=rf,
        )
        assert score is not None and 0 <= score <= 100
        # All three components present → full weight set.
        assert set(breakdown["weights"]) == {"semantic", "keywords", "domain"}
        # Normalized components live in 0-100 regardless of raw scale.
        for k in ("semantic", "keywords", "domain"):
            assert breakdown[k] is None or 0 <= breakdown[k] <= 100
        # Raw values preserved alongside.
        assert breakdown["raw"]["semantic"] == 60.0

    def test_no_inputs_returns_none(self) -> None:
        score, breakdown = blended_score(None, None)
        assert score is None and breakdown == {}


class TestListingActions:
    def _listing(self, session: Session) -> JobListing:
        listing = JobListing(
            source="greenhouse",
            external_id="e1",
            title="SWE",
            company="Acme",
            url="https://x/jobs/1",
            status=ListingStatus.NEW,
        )
        session.add(listing)
        session.commit()
        session.refresh(listing)
        return listing

    def test_save_creates_application_and_links(self, client, session: Session) -> None:
        listing = self._listing(session)
        resp = client.post(f"/api/listings/{listing.id}/save")
        assert resp.status_code == 201
        app = resp.json()
        assert app["company"] == "Acme"
        assert app["role"] == "SWE"
        assert app["kind"] == "job"
        assert app["stage"] == "saved"

        session.expire_all()
        row = session.get(JobListing, listing.id)
        assert row.status == ListingStatus.SAVED
        assert row.application_id == app["id"]

    def test_save_is_idempotent(self, client, session: Session) -> None:
        listing = self._listing(session)
        first = client.post(f"/api/listings/{listing.id}/save").json()
        second = client.post(f"/api/listings/{listing.id}/save").json()
        assert first["id"] == second["id"]
        apps = session.exec(select(Application)).all()
        assert len(apps) == 1

    def test_dismiss(self, client, session: Session) -> None:
        listing = self._listing(session)
        resp = client.post(f"/api/listings/{listing.id}/dismiss")
        assert resp.status_code == 200
        assert resp.json()["status"] == "dismissed"

    def test_score_endpoint(self, client, session: Session) -> None:
        session.add(
            UserProfile(email="a@b.c", resume_text="python kubernetes terraform")
        )
        listing = self._listing(session)
        listing.description = "We need python and kubernetes experience."
        session.add(listing)
        session.commit()

        resp = client.post("/api/listings/score")
        assert resp.status_code == 200
        assert resp.json()["scored"] >= 1

        session.expire_all()
        row = session.get(JobListing, listing.id)
        assert row.match_score is not None
        assert row.match_breakdown is not None
        assert "score" in row.match_breakdown

    def test_save_copies_listing_match_score(self, client, session: Session) -> None:
        listing = self._listing(session)
        listing.match_score = 77.5
        session.add(listing)
        session.commit()

        resp = client.post(f"/api/listings/{listing.id}/save")
        assert resp.status_code == 201
        assert resp.json()["match_score"] == 77.5

    def test_rescore_propagates_score_to_application(
        self, client, session: Session
    ) -> None:
        session.add(
            UserProfile(email="a@b.c", resume_text="python kubernetes terraform")
        )
        listing = self._listing(session)
        listing.description = "We need python and kubernetes experience."
        listing.match_score = 1.0
        listing.score_version = 0  # force stale → rescore recomputes
        session.add(listing)
        session.commit()
        app_id = client.post(f"/api/listings/{listing.id}/save").json()["id"]

        resp = client.post("/api/listings/score")
        assert resp.status_code == 200

        session.expire_all()
        listing_score = session.get(JobListing, listing.id).match_score
        app_score = session.exec(
            select(Application).where(Application.id == app_id)
        ).one().match_score
        assert listing_score is not None
        assert app_score == listing_score

    def test_score_is_stale_only_unless_forced(self, client, session: Session) -> None:
        from app.services.jobsources.scoring import SCORE_VERSION

        session.add(
            UserProfile(email="a@b.c", resume_text="python kubernetes terraform")
        )
        listing = self._listing(session)
        listing.description = "We need python and kubernetes experience."
        session.add(listing)
        session.commit()

        first = client.post("/api/listings/score").json()
        assert first["stale"] == 1

        second = client.post("/api/listings/score").json()
        assert second["stale"] == 0 and second["scored"] == 0

        forced = client.post("/api/listings/score?force=true").json()
        assert forced["stale"] == 1

        session.expire_all()
        row = session.get(JobListing, listing.id)
        assert row.score_version == SCORE_VERSION
