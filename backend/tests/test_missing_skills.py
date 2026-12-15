"""Missing-skills profile API: confirm/remove phrases, stale marking,
and their effect on listing scores."""

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from app.models import JobListing, ListingStatus, UserProfile

_JD_WITH_SKILL = """
Research Scientist

Basic Qualifications
- Master's degree required
- molecular sequencing experience required
- 3+ years of lab experience
"""


@pytest.fixture()
def account(monkeypatch):
    monkeypatch.setattr(
        "app.services.gmail.tokens.account_email", lambda: "me@test.com"
    )


def _listing(session: Session, description: str | None = None) -> JobListing:
    listing = JobListing(
        source="greenhouse",
        external_id="e1",
        title="Research Scientist",
        company="Acme",
        url="https://x/jobs/1",
        description=description,
        status=ListingStatus.NEW,
        match_score=88.0,
        score_version=6,
    )
    session.add(listing)
    session.commit()
    session.refresh(listing)
    return listing


class TestMissingSkillsApi:
    def test_add_then_dedupe(
        self, client: TestClient, session: Session, account
    ) -> None:
        resp = client.post(
            "/api/profile/missing-skills", json={"phrase": "wet-lab experience"}
        )
        assert resp.status_code == 200
        assert resp.json()["missing_skills"] == ["wet-lab experience"]

        # Case-insensitive dedupe — no duplicate row.
        resp = client.post(
            "/api/profile/missing-skills", json={"phrase": "Wet-Lab Experience"}
        )
        assert resp.json()["missing_skills"] == ["wet-lab experience"]

        profile = session.exec(select(UserProfile)).one()
        assert profile.missing_skills == ["wet-lab experience"]

    def test_add_marks_all_scores_stale(
        self, client: TestClient, session: Session, account
    ) -> None:
        listing = _listing(session)
        resp = client.post(
            "/api/profile/missing-skills", json={"phrase": "cryo em"}
        )
        assert resp.status_code == 200
        session.expire_all()
        row = session.get(JobListing, listing.id)
        assert row.score_version is None
        # Score itself is kept until the next /score run — no UI flicker.
        assert row.match_score == 88.0

    def test_remove(
        self, client: TestClient, session: Session, account
    ) -> None:
        client.post(
            "/api/profile/missing-skills", json={"phrase": "wet-lab"}
        )
        client.post(
            "/api/profile/missing-skills", json={"phrase": "clia certified"}
        )
        resp = client.request(
            "DELETE",
            "/api/profile/missing-skills",
            json={"phrase": "wet-lab"},
        )
        assert resp.status_code == 200
        assert resp.json()["missing_skills"] == ["clia certified"]

    def test_too_short_rejected(
        self, client: TestClient, session: Session, account
    ) -> None:
        resp = client.post("/api/profile/missing-skills", json={"phrase": "x"})
        assert resp.status_code == 422

    def test_works_without_connected_gmail(
        self, client: TestClient, monkeypatch
    ) -> None:
        monkeypatch.setattr(
            "app.services.gmail.tokens.account_email", lambda: None
        )
        resp = client.post(
            "/api/profile/missing-skills", json={"phrase": "wet-lab"}
        )
        assert resp.status_code == 200
        assert resp.json()["missing_skills"] == ["wet-lab"]


class TestMissingSkillScoring:
    def test_confirmed_skill_flags_listing_on_rescore(
        self, client: TestClient, session: Session
    ) -> None:
        session.add(
            UserProfile(
                email="me@test.com",
                resume_text="MS Biology. Experience with assays.",
                missing_skills=["molecular sequencing"],
            )
        )
        listing = _listing(session, _JD_WITH_SKILL)
        session.commit()

        resp = client.post("/api/listings/score?force=true")
        assert resp.status_code == 200
        assert resp.json()["scored"] >= 1

        session.expire_all()
        row = session.get(JobListing, listing.id)
        assert row.match_breakdown is not None
        labels = [
            f["label"] for f in row.match_breakdown["fit_flags"]
        ]
        assert "molecular sequencing" in labels
        # Master's requirement is met — no degree flag.
        assert all(f["code"] != "degree-gap" for f in row.match_breakdown["fit_flags"])


class TestReportScoreOverrides:
    def test_confirmed_skill_restamps_stored_report_score(
        self, client: TestClient, session: Session, account
    ) -> None:
        listing = _listing(session)
        listing.match_analysis = {
            "status": "done",
            "requirements": [
                {
                    "kind": "must_have",
                    "verdict": "missing",
                    "text": "US citizen required",
                },
                {
                    "kind": "must_have",
                    "verdict": "matched",
                    "text": "Python required",
                },
            ],
            "fit_score": 50,
        }
        session.add(listing)
        session.commit()

        resp = client.post(
            "/api/profile/confirmed-skills",
            json={"phrase": "US citizenship"},
        )
        assert resp.status_code == 200

        session.expire_all()
        row = session.get(JobListing, listing.id)
        assert row.match_analysis["fit_score"] == 100
        # Verdicts stay resume-derived — only the score reflects overrides.
        assert row.match_analysis["requirements"][0]["verdict"] == "missing"

    def test_missing_skill_restamps_stored_report_score(
        self, client: TestClient, session: Session, account
    ) -> None:
        listing = _listing(session)
        listing.match_analysis = {
            "status": "done",
            "requirements": [
                {
                    "kind": "must_have",
                    "verdict": "matched",
                    "text": "Kubernetes required",
                },
            ],
            "fit_score": 100,
        }
        session.add(listing)
        session.commit()

        resp = client.post(
            "/api/profile/missing-skills", json={"phrase": "k8s"}
        )
        assert resp.status_code == 200

        session.expire_all()
        row = session.get(JobListing, listing.id)
        assert row.match_analysis["fit_score"] == 0
