"""Confirmed-skills profile API + augment_resume_text: held-but-not-
resume-worthy qualifications satisfy JD requirements at match time."""

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from app.models import JobListing, ListingStatus, UserProfile
from app.services.resume import augment_resume_text

_JD_WITH_QUALS = """
Research Scientist

Basic Qualifications
- Master's degree required
- US citizenship required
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


class TestAugmentResumeText:
    def test_appends_work_auth_and_confirmed_skills(self) -> None:
        out = augment_resume_text(
            "MS Biology. Experience with assays.",
            work_authorization="US Citizen",
            confirmed_skills=["able to relocate", "weekend availability"],
        )
        assert "Work authorization: US Citizen" in out
        assert "- able to relocate" in out
        assert "- weekend availability" in out
        # Original text preserved first.
        assert out.startswith("MS Biology.")

    def test_empty_inputs_return_cleaned_text(self) -> None:
        assert augment_resume_text("resume text") == "resume text"
        assert augment_resume_text("", work_authorization="US Citizen") == ""

    def test_blank_phrases_skipped(self) -> None:
        out = augment_resume_text(
            "resume", confirmed_skills=["  ", "", "valid phrase"]
        )
        assert "- valid phrase" in out
        assert out.count("- ") == 1


class TestConfirmedSkillsApi:
    def test_add_then_dedupe(
        self, client: TestClient, session: Session, account
    ) -> None:
        resp = client.post(
            "/api/profile/confirmed-skills",
            json={"phrase": "US citizenship"},
        )
        assert resp.status_code == 200
        assert resp.json()["confirmed_skills"] == ["US citizenship"]

        resp = client.post(
            "/api/profile/confirmed-skills",
            json={"phrase": "us CITIZENSHIP"},
        )
        assert resp.json()["confirmed_skills"] == ["US citizenship"]

        profile = session.exec(select(UserProfile)).one()
        assert profile.confirmed_skills == ["US citizenship"]

    def test_add_marks_all_scores_stale(
        self, client: TestClient, session: Session, account
    ) -> None:
        listing = _listing(session)
        resp = client.post(
            "/api/profile/confirmed-skills", json={"phrase": "TS/SCI clearance"}
        )
        assert resp.status_code == 200
        session.expire_all()
        row = session.get(JobListing, listing.id)
        assert row.score_version is None
        assert row.match_score == 88.0

    def test_remove(
        self, client: TestClient, session: Session, account
    ) -> None:
        client.post(
            "/api/profile/confirmed-skills", json={"phrase": "US citizenship"}
        )
        client.post(
            "/api/profile/confirmed-skills", json={"phrase": "able to relocate"}
        )
        resp = client.request(
            "DELETE",
            "/api/profile/confirmed-skills",
            json={"phrase": "US citizenship"},
        )
        assert resp.status_code == 200
        assert resp.json()["confirmed_skills"] == ["able to relocate"]

    def test_too_short_rejected(
        self, client: TestClient, session: Session, account
    ) -> None:
        resp = client.post(
            "/api/profile/confirmed-skills", json={"phrase": "x"}
        )
        assert resp.status_code == 422

    def test_works_without_connected_gmail(
        self, client: TestClient, monkeypatch
    ) -> None:
        monkeypatch.setattr(
            "app.services.gmail.tokens.account_email", lambda: None
        )
        resp = client.post(
            "/api/profile/confirmed-skills", json={"phrase": "US citizenship"}
        )
        assert resp.status_code == 200
        assert resp.json()["confirmed_skills"] == ["US citizenship"]


class TestConfirmedSkillScoring:
    def test_confirmed_skill_appears_in_matching_resume(
        self, client: TestClient, session: Session, monkeypatch
    ) -> None:
        """The augmented resume text (resume + work auth + confirmed
        skills) is what the scorer embeds and keyword-matches against."""
        seen: list[str] = []

        def fake_blended(desc, resume_text, *a, **kw):
            seen.append(resume_text or "")
            return 50.0, {"method": "blend"}

        # listings.py binds blended_score at import time — patch there.
        monkeypatch.setattr("app.api.listings.blended_score", fake_blended)
        session.add(
            UserProfile(
                email="me@test.com",
                resume_text="MS Biology. Experience with assays.",
                work_authorization="US Citizen",
                confirmed_skills=["able to relocate"],
            )
        )
        _listing(session, _JD_WITH_QUALS)
        session.commit()

        resp = client.post("/api/listings/score?force=true")
        assert resp.status_code == 200

        assert seen, "scorer never ran"
        assert "Work authorization: US Citizen" in seen[0]
        assert "- able to relocate" in seen[0]
