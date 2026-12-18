from app.models import Application, ApplicationStage, TrackedOrg
from app.services.gmail.linking import detect_stage_signal, suggest_application


def _app(app_id: int, company: str, role: str = "Engineer") -> Application:
    return Application(id=app_id, company=company, role=role)


class TestSuggestApplication:
    def test_domain_label_matches_company(self) -> None:
        apps = [_app(1, "Acme Corp")]
        assert suggest_application("recruiter@acme.com", "Hello", "", apps) == 1

    def test_company_name_in_subject(self) -> None:
        apps = [_app(2, "Beta Inc")]
        assert suggest_application("recruiter@gmail.com", "Interview at Beta", "", apps) == 2

    def test_ambiguous_match_returns_none(self) -> None:
        apps = [_app(1, "Acme"), _app(2, "Acme Labs")]
        # Both companies share the "acme" domain label → ambiguous → no link.
        assert suggest_application("recruiter@acme.com", "Hello", "", apps) is None

    def test_no_match_returns_none(self) -> None:
        apps = [_app(1, "Acme Corp")]
        assert suggest_application("random@other.com", "Hello there", "", apps) is None

    def test_disambiguates_multiple_apps_at_same_org_using_body_role(self) -> None:
        apps = [
            _app(10, "State University", "Academic Project Manager"),
            _app(
                11,
                "State University",
                "Academic Support Specialist – Undergraduate Services",
            ),
        ]
        orgs = [TrackedOrg(id=1, name="State University", domain="stateu.edu")]
        body = (
            "Dear Alex Rivera,\n\n"
            "After careful review and consideration of the applications received "
            "for the position of Academic Support Specialist – Undergraduate Services, "
            "Posting Number S01234, the hiring department selected candidates whose "
            "qualifications appear to most closely match the requirements of the position."
        )
        matched = suggest_application(
            "jobs@stateu.edu",
            "Your Application with SU",
            "After careful review...",
            apps,
            body_text=body,
            tracked_orgs=orgs,
        )
        assert matched == 11

    def test_disambiguates_ats_email_with_nbsp_and_display_name(self) -> None:
        apps = [
            _app(20, "Northstar Federal", "Data Analyst"),
            _app(21, "Northstar Federal", "Software Developer - Mid"),
        ]
        body = (
            "Re:&nbsp; Req #3008-Software Developer - Mid\n"
            "Dear Alex:\n"
            "We wanted to inform you that the position of&nbsp;Software Developer - Mid"
            "&nbsp;has been filled by another candidate."
        )
        matched = suggest_application(
            "Northstar Federal Talent Acquisition <do-not-reply@candidatecare.com>",
            "A career opportunity with Northstar Federal",
            "We wanted to inform you...",
            apps,
            body_text=body,
        )
        assert matched == 21


class TestStageSignalDetection:
    def test_detects_polite_university_and_filled_position_rejections(self) -> None:
        polite_uni = (
            "After careful review of applications received for the position, "
            "the hiring department selected candidates whose qualifications appear "
            "to most closely match the requirements of the position. We wish you "
            "future success in your personal and professional goals."
        )
        assert detect_stage_signal(polite_uni) == ApplicationStage.REJECTED

        filled = (
            "We wanted to inform you that the position of Systems Analyst "
            "has been filled by another candidate."
        )
        assert detect_stage_signal(filled) == ApplicationStage.REJECTED

    def test_benign_confirmation_selected_candidates_not_misread_as_rejection(self) -> None:
        confirm = (
            "Thank you for applying for the Systems Engineer position. "
            "Your application has been received. Selected candidates will be "
            "contacted for an interview."
        )
        assert detect_stage_signal(confirm) == ApplicationStage.APPLIED
