"""Tests for startup recovery of interrupted background jobs."""

from app.models import Application, JobListing, JobSource, UserProfile
from app.services.recovery import recover_interrupted_jobs


def test_recover_interrupted_jobs_resets_orphaned_running_states(session):
    listing_sub = JobListing(
        source=JobSource.LINKEDIN,
        external_id="rec-1",
        title="PM",
        company="Sample Health",
        url="https://example.com/jobs/1",
        match_analysis={"status": "done", "overall_score": 88},
        tailored_resume={"status": "running", "started_at": "2026-12-18T00:00:00Z"},
        cover_letter={
            "status": "done",
            "markdown": "Dear Sample Health Hiring Team,\n\nDraft text.",
            "review": {"status": "running", "started_at": "2026-12-18T00:00:00Z"},
            "revising": {"status": "running", "started_at": "2026-12-18T00:00:00Z"},
        },
    )
    listing_top = JobListing(
        source=JobSource.LINKEDIN,
        external_id="rec-2",
        title="Scientist",
        company="Beacon Diagnostics",
        url="https://example.com/jobs/2",
        match_analysis={"status": "running"},
        cover_letter={
            "status": "running",
            "history": [{"id": "h1", "markdown": "Prior draft"}],
        },
    )
    app = Application(
        company="Sample Health",
        role="PM",
        match_analysis={"status": "running"},
    )
    profile = UserProfile(
        email="alex@example.com",
        resume_links=[
            {"url": "https://linktr.ee/alexrivera", "label": "Linktree", "status": "fetching"},
            {"url": "https://github.com/alexrivera", "label": "GitHub", "status": "done"},
        ],
    )
    session.add_all([listing_sub, listing_top, app, profile])
    session.commit()

    count = recover_interrupted_jobs(session)
    assert count == 7

    session.refresh(listing_sub)
    session.refresh(listing_top)
    session.refresh(app)
    session.refresh(profile)

    # Done statuses stay untouched; interrupted statuses become recoverable errors.
    assert listing_sub.match_analysis["status"] == "done"
    assert listing_sub.tailored_resume["status"] == "error"
    assert "restart" in listing_sub.tailored_resume["error"].lower()
    assert listing_sub.cover_letter["status"] == "done"
    assert listing_sub.cover_letter["markdown"] == "Dear Sample Health Hiring Team,\n\nDraft text."
    assert listing_sub.cover_letter["review"]["status"] == "error"
    assert listing_sub.cover_letter["revising"]["status"] == "error"

    assert listing_top.match_analysis["status"] == "error"
    assert listing_top.cover_letter["status"] == "error"
    assert listing_top.cover_letter["history"] == [{"id": "h1", "markdown": "Prior draft"}]

    assert app.match_analysis["status"] == "error"
    assert profile.resume_links[0]["status"] == "error"
    assert profile.resume_links[1]["status"] == "done"

    # Idempotent on a second call.
    assert recover_interrupted_jobs(session) == 0
