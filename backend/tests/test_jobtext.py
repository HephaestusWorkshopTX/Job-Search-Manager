"""Tests for universal job-description cleaning (removing scraped page chrome,
auth walls, HTML markup, trailing widgets, and EEO/legal boilerplate)."""

from fastapi.testclient import TestClient
from sqlmodel import Session

from app.models import JobListing, ListingStatus
from app.services.jobsources.jobtext import clean_job_description


class TestCleanJobDescription:
    def test_strips_scraped_auth_wall_and_trailing_board_widgets(self) -> None:
        raw = "\n".join([
            "Clinical Project Manager",
            "Sample Health",
            "United States",
            "2 weeks ago",
            "45 applicants",
            "See who Sample Health has hired for this role",
            "Apply",
            "Join or sign in to find your next job",
            "Join to apply for the Clinical Project Manager role at Sample Health",
            "Email or phone",
            "Password",
            "Show",
            "Forgot password?",
            "Sign in",
            "Sign in with Email",
            "or",
            "New to JobBoard? Join now",
            "By clicking Continue to join or sign in, you agree to JobBoard's User Agreement, Privacy Policy, and Cookie Policy.",
            "Save",
            "Report this job",
            "Use AI to assess how you fit",
            "Tailor my resume",
            "Job Summary",
            "Lead clinical software validation timelines across engineering and regulatory teams.",
            "Responsibilities",
            "- Maintain project plans, dependency maps, and risk registers.",
            "- Coordinate cross-functional release readiness reviews.",
            "EEO Statement",
            "Sample Health is an equal opportunity employer without regard to race, religion, or protected veteran status.",
            "If you need a reasonable accommodation during the application process, contact HR.",
            "Show more",
            "Show less",
            "Seniority level",
            "Mid-Senior level",
            "Employment type",
            "Full-time",
            "Industries",
            "Biotechnology Research",
            "Referrals increase your chances of interviewing at Sample Health by 2x",
            "See who you know",
        ])

        cleaned = clean_job_description(raw)
        assert cleaned.startswith("Job Summary")
        assert "Lead clinical software validation timelines" in cleaned
        assert "Maintain project plans, dependency maps, and risk registers." in cleaned
        for junk in (
            "Email or phone",
            "Forgot password?",
            "Tailor my resume",
            "45 applicants",
            "EEO Statement",
            "equal opportunity employer",
            "Show more",
            "Seniority level",
            "Referrals increase your chances",
            "See who you know",
        ):
            assert junk not in cleaned

    def test_converts_raw_html_and_strips_legal_lines(self) -> None:
        raw_html = (
            '<div class="content-intro"><p><strong>Role Overview</strong></p>'
            "<p>Design and validate medical software workflows with clinical partners.</p>"
            "<p>Sample Corp is an equal opportunity employer and provides reasonable accommodation upon request.</p></div>"
        )
        cleaned = clean_job_description(raw_html)
        assert "<div" not in cleaned
        assert "<p>" not in cleaned
        assert "Role Overview" in cleaned
        assert "Design and validate medical software workflows" in cleaned
        assert "equal opportunity employer" not in cleaned

    def test_preserves_short_clean_description_without_blanking(self) -> None:
        short = "Adjunct instructor teaching biomedical instrumentation lab for Spring 2027."
        assert clean_job_description(short) == short

    def test_listing_api_returns_cleaned_description(
        self, client: TestClient, session: Session
    ) -> None:
        noisy = (
            "Apply\nEmail or phone\nPassword\nSign in\n"
            "Job Summary\nManage clinical validation milestones and regulatory deliverables.\n"
            "Show more\nSeniority level\nMid-Senior\nEmployment type\nFull-time"
        )
        listing = JobListing(
            source="linkedin",
            external_id="clean-api-1",
            title="Clinical PM",
            company="Sample Health",
            url="https://example.com/jobs/clean-api-1",
            description=noisy,
            status=ListingStatus.SAVED,
        )
        session.add(listing)
        session.commit()
        session.refresh(listing)

        resp = client.get(f"/api/listings/{listing.id}")
        assert resp.status_code == 200
        desc = resp.json()["description"]
        assert desc.startswith("Job Summary")
        assert "Email or phone" not in desc
        assert "Show more" not in desc
