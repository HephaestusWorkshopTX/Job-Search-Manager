"""Outcome feedback: similarity to past applied/dismissed listings."""

import json

from sqlmodel import Session

from app.models import JobListing, ListingStatus
from app.services.jobsources.feedback import FeedbackIndex
from app.services.jobsources.scoring import (
    FEEDBACK_APPLIED_BONUS,
    FEEDBACK_SIMILARITY_THRESHOLD,
    FLAG_PENALTY,
    blended_score,
)

_JD = """
Engineer

What you'll need:
- 5+ years of relevant experience
- Strong communication skills
"""
_RESUME = "ENGINEER\n5 years building systems. Strong communication."


def _vec_listing(
    session: Session,
    status: ListingStatus,
    vec: list[float],
    external_id: str,
) -> JobListing:
    listing = JobListing(
        source="greenhouse",
        external_id=external_id,
        title="Role",
        company="Co",
        url=f"https://x/jobs/{external_id}",
        status=status,
        embedding=json.dumps(vec),
    )
    session.add(listing)
    session.commit()
    session.refresh(listing)
    return listing


class TestFeedbackIndex:
    def test_similarities_group_by_outcome(self, session: Session) -> None:
        _vec_listing(session, ListingStatus.DISMISSED, [1.0, 0.0, 0.0], "d1")
        _vec_listing(session, ListingStatus.APPLIED, [0.0, 1.0, 0.0], "a1")
        idx = FeedbackIndex.load(session)

        sims = idx.similarities([1.0, 0.0, 0.0])
        assert sims["dismissed_sim"] == 1.0
        assert sims["applied_sim"] == 0.0

        sims = idx.similarities([0.0, 1.0, 0.0])
        assert sims["dismissed_sim"] == 0.0
        assert sims["applied_sim"] == 1.0

    def test_self_match_excluded(self, session: Session) -> None:
        dismissed = _vec_listing(
            session, ListingStatus.DISMISSED, [1.0, 0.0, 0.0], "d1"
        )
        idx = FeedbackIndex.load(session)
        # Rescoring the dismissed listing itself must not flag it.
        sims = idx.similarities([1.0, 0.0, 0.0], exclude_id=dismissed.id)
        assert sims["dismissed_sim"] == 0.0

    def test_ignores_new_and_filtered_and_missing_embeddings(
        self, session: Session
    ) -> None:
        _vec_listing(session, ListingStatus.NEW, [1.0, 0.0, 0.0], "n1")
        _vec_listing(session, ListingStatus.FILTERED, [1.0, 0.0, 0.0], "f1")
        no_vec = JobListing(
            source="x",
            external_id="d2",
            title="Role",
            company="Co",
            url="https://x/jobs/d2",
            status=ListingStatus.DISMISSED,
        )
        session.add(no_vec)
        session.commit()
        idx = FeedbackIndex.load(session)
        assert idx.dismissed == [] and idx.applied == []

    def test_dimension_mismatch_skipped(self, session: Session) -> None:
        _vec_listing(session, ListingStatus.DISMISSED, [1.0, 0.0], "d1")
        _vec_listing(
            session, ListingStatus.DISMISSED, [1.0, 0.0, 0.0, 0.0], "d2"
        )
        idx = FeedbackIndex.load(session)
        # Only the first-dimensions row defines the index dimension.
        assert len(idx.dismissed) == 1

    def test_empty_index_returns_zero_sims(self, session: Session) -> None:
        idx = FeedbackIndex.load(session)
        sims = idx.similarities([1.0, 0.0])
        assert sims == {"dismissed_sim": 0.0, "applied_sim": 0.0}
        assert idx.similarities(None) == {}


class TestFeedbackScoring:
    def test_similar_dismissed_penalizes(self) -> None:
        score, breakdown = blended_score(
            _JD,
            _RESUME,
            semantic=100.0,
            role_kw=None,
            feedback={"dismissed_sim": 0.97, "applied_sim": 0.2},
        )
        assert score is not None
        codes = [f["code"] for f in breakdown["fit_flags"]]
        assert codes == ["similar-dismissed"]
        assert breakdown["fit_adjustment"] == -FLAG_PENALTY
        assert breakdown["feedback"]["dismissed_sim"] == 0.97

    def test_similar_applied_bonuses(self) -> None:
        score, breakdown = blended_score(
            _JD,
            _RESUME,
            semantic=100.0,
            role_kw=None,
            feedback={"dismissed_sim": 0.1, "applied_sim": 0.96},
        )
        assert score is not None
        codes = [f["code"] for f in breakdown["fit_flags"]]
        assert codes == ["similar-applied"]
        assert breakdown["fit_flags"][0]["tone"] == "good"
        assert breakdown["fit_adjustment"] == FEEDBACK_APPLIED_BONUS

    def test_below_threshold_records_but_does_not_flag(self) -> None:
        _, breakdown = blended_score(
            _JD,
            _RESUME,
            semantic=100.0,
            role_kw=None,
            feedback={
                "dismissed_sim": FEEDBACK_SIMILARITY_THRESHOLD - 0.01,
                "applied_sim": 0.5,
            },
        )
        assert "feedback" in breakdown
        assert "fit_flags" not in breakdown

    def test_no_feedback_unchanged(self) -> None:
        _, breakdown = blended_score(
            _JD, _RESUME, semantic=100.0, role_kw=None
        )
        assert "feedback" not in breakdown
        assert "fit_flags" not in breakdown
