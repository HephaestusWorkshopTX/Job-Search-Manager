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

    def test_required_section_terms_weigh_more(self) -> None:
        """v7: keywords inside qualifications windows count full weight;
        preferred/perks mentions are discounted — covering a required
        term must beat covering a preferred-only term."""
        from app.services.jobsources.jobtext import core_text
        from app.services.jobsources.requirements import requirements_text

        job = (
            "Basic Qualifications\n- python experience required\n\n"
            "Preferred Qualifications\n- kubernetes a plus\n\n"
            "Benefits: health insurance, gym membership, ping pong"
        )
        req_text = requirements_text(core_text(job)) or None

        covers_required = match_score(job, "python developer", required_text=req_text)
        covers_preferred = match_score(
            job, "kubernetes administrator", required_text=req_text
        )
        assert covers_required is not None and covers_preferred is not None
        assert covers_required > covers_preferred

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

    def test_save_rejects_duplicate_via_second_listing(
        self, client, session: Session
    ) -> None:
        """The same job scraped from two boards must not create two
        pipeline entries — the second save is refused."""
        first = self._listing(session)
        client.post(f"/api/listings/{first.id}/save")

        second = JobListing(
            source="lever",
            external_id="e2",
            title="SWE",
            company="Acme",
            url="https://y/jobs/2",
            status=ListingStatus.NEW,
        )
        session.add(second)
        session.commit()
        session.refresh(second)

        resp = client.post(f"/api/listings/{second.id}/save")
        assert resp.status_code == 409
        assert len(session.exec(select(Application)).all()) == 1

    def test_already_in_pipeline_flagged_on_reads(
        self, client, session: Session
    ) -> None:
        first = self._listing(session)
        client.post(f"/api/listings/{first.id}/save")

        dup = JobListing(
            source="lever",
            external_id="e2",
            title="SWE",
            company="Acme",
            url="https://y/jobs/2",
            status=ListingStatus.NEW,
        )
        unrelated = JobListing(
            source="lever",
            external_id="e3",
            title="Designer",
            company="OtherCo",
            url="https://y/jobs/3",
            status=ListingStatus.NEW,
        )
        session.add(dup)
        session.add(unrelated)
        session.commit()

        by_id = {
            row["id"]: row["already_in_pipeline"]
            for row in client.get("/api/listings").json()
        }
        assert by_id[first.id] is False  # own link doesn't flag itself
        assert by_id[dup.id] is True
        assert by_id[unrelated.id] is False

        detail = client.get(f"/api/listings/{dup.id}").json()
        assert detail["already_in_pipeline"] is True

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


class TestListingDetail:
    """Detail-view endpoints: fetch, LLM analysis, tailored resume, PDF."""

    def _listing(self, session: Session, **kwargs) -> JobListing:
        listing = JobListing(
            source="greenhouse",
            external_id="d1",
            title="Python Engineer",
            company="Acme",
            url="https://x/jobs/9",
            status=ListingStatus.NEW,
            **kwargs,
        )
        session.add(listing)
        session.commit()
        session.refresh(listing)
        return listing

    def test_get_listing(self, client, session: Session) -> None:
        listing = self._listing(session, description="python role")
        resp = client.get(f"/api/listings/{listing.id}")
        assert resp.status_code == 200
        body = resp.json()
        assert body["title"] == "Python Engineer"
        assert body["match_analysis"] is None
        assert body["tailored_resume"] is None
        assert client.get("/api/listings/9999").status_code == 404

    def test_analyze_listing_runs_llm_and_stores_result(
        self, client, session: Session, monkeypatch
    ) -> None:
        import app.services.ai.analysis as analysis_mod

        session.add(UserProfile(email="a@b.c", resume_text="python kubernetes"))
        listing = self._listing(session, description="Need python and kubernetes.")
        session.commit()

        monkeypatch.setattr("app.api.listings.llm_available", lambda: True)
        replies = iter(
            [
                '{"requirements": [{"text": "Python", "kind": "required", "category": "technical"}]}',
                '{"matches": [{"index": 0, "verdict": "matched", "evidence": "python"}],'
                ' "resume_items": [], "summary": "strong fit"}',
            ]
        )
        monkeypatch.setattr(analysis_mod, "chat", lambda *a, **k: next(replies))

        resp = client.post(f"/api/listings/{listing.id}/analyze")
        assert resp.status_code == 200

        session.expire_all()
        row = session.get(JobListing, listing.id)
        assert row.match_analysis["status"] == "done"
        assert row.match_analysis["requirements"][0]["verdict"] == "matched"
        assert row.match_analysis["summary"] == "strong fit"

    def test_analyze_listing_no_description_errors(
        self, client, session: Session, monkeypatch
    ) -> None:
        session.add(UserProfile(email="a@b.c", resume_text="python"))
        listing = self._listing(session)  # no description, url won't fetch in tests? it will try httpx
        session.commit()
        monkeypatch.setattr("app.api.listings.llm_available", lambda: True)
        monkeypatch.setattr(
            "app.services.ai.analysis.fetch_posting_text", lambda url: None
        )

        resp = client.post(f"/api/listings/{listing.id}/analyze")
        assert resp.status_code == 200

        session.expire_all()
        row = session.get(JobListing, listing.id)
        assert row.match_analysis["status"] == "error"
        assert "no job description" in row.match_analysis["error"]

    def test_tailor_plan_review_apply_and_pdf(
        self, client, session: Session, monkeypatch
    ) -> None:
        import app.services.ai.tailor as tailor_mod

        session.add(UserProfile(email="a@b.c", resume_text="python kubernetes"))
        listing = self._listing(
            session,
            description="Need python and kubernetes.",
            match_analysis={
                "status": "done",
                "requirements": [
                    {
                        "text": "Python",
                        "kind": "must_have",
                        "category": "skill",
                        "verdict": "partial",
                        "evidence": "",
                    }
                ],
            },
        )
        session.commit()

        monkeypatch.setattr("app.api.listings.llm_available", lambda: True)
        replies = iter(
            [
                # Phase 1: change plan
                '{"changes": [{"requirement": "Python", "action": "add_skill",'
                ' "summary": "Add Python to skills", "detail": "add Python"}],'
                ' "structural": [{"action": "rewrite", "summary": "Tighten summary",'
                ' "detail": "rewrite summary focused on python"}],'
                ' "notes": "two gaps"}',
                # Phase 2: writer output
                "# Jane Doe\n\njane@x.com | 555-123-4567\n\n- Built python services",
            ]
        )
        monkeypatch.setattr(tailor_mod, "chat", lambda *a, **k: next(replies))

        # PDF before generation → 409
        assert client.get(f"/api/listings/{listing.id}/resume.pdf").status_code == 409

        # Phase 1 → review with the proposed plan
        resp = client.post(f"/api/listings/{listing.id}/resume")
        assert resp.status_code == 200
        session.expire_all()
        row = session.get(JobListing, listing.id)
        assert row.tailored_resume["status"] == "review"
        plan = row.tailored_resume["plan"]
        assert len(plan["changes"]) == 1
        assert plan["changes"][0]["id"] == "c1"
        assert len(plan["structural"]) == 1
        assert plan["structural"][0]["id"] == "s1"

        # Phase 2 → apply only the gap change (structural declined)
        resp = client.post(
            f"/api/listings/{listing.id}/resume/apply",
            json={"changes": plan["changes"], "structural": []},
        )
        assert resp.status_code == 200

        session.expire_all()
        row = session.get(JobListing, listing.id)
        assert row.tailored_resume["status"] == "done"
        assert "Jane Doe" in row.tailored_resume["markdown"]
        assert len(row.tailored_resume["applied_changes"]) == 1

        pdf = client.get(f"/api/listings/{listing.id}/resume.pdf")
        assert pdf.status_code == 200
        assert pdf.headers["content-type"] == "application/pdf"
        assert pdf.content[:5] == b"%PDF-"

    def test_apply_without_plan_changes_errors(
        self, client, session: Session, monkeypatch
    ) -> None:
        session.add(UserProfile(email="a@b.c", resume_text="python"))
        listing = self._listing(session, description="python job")
        session.commit()
        monkeypatch.setattr("app.api.listings.llm_available", lambda: True)

        resp = client.post(
            f"/api/listings/{listing.id}/resume/apply",
            json={"changes": [], "structural": []},
        )
        assert resp.status_code == 200

        session.expire_all()
        row = session.get(JobListing, listing.id)
        assert row.tailored_resume["status"] == "error"
        assert "no changes" in row.tailored_resume["error"]

    def test_application_listing_link(self, client, session: Session) -> None:
        listing = self._listing(session)
        app_id = client.post(f"/api/listings/{listing.id}/save").json()["id"]

        resp = client.get(f"/api/applications/{app_id}/listing")
        assert resp.status_code == 200
        assert resp.json()["id"] == listing.id

        # Application with no linked listing → 404
        from app.models import Application, ApplicationKind, ApplicationStage, JobSource

        orphan = Application(
            company="Solo",
            role="Dev",
            source=JobSource.OTHER,
            kind=ApplicationKind.JOB,
            stage=ApplicationStage.SAVED,
        )
        session.add(orphan)
        session.commit()
        session.refresh(orphan)
        assert client.get(f"/api/applications/{orphan.id}/listing").status_code == 404


class TestTrackedJobScoring:
    """Rescore must cover tracked jobs (applications), not just
    discovered listings — each JOB application with a URL gets a
    backing listing so it flows through the same pipeline."""

    _JD = "We need a python engineer with kubernetes experience."

    def _app(self, client, **fields) -> int:
        payload = {"company": "Acme", "role": "Engineer", **fields}
        resp = client.post("/api/applications", json=payload)
        assert resp.status_code == 201
        return resp.json()["id"]

    def test_unlinked_application_gets_scored_listing(
        self, client, session: Session, monkeypatch
    ) -> None:
        session.add(
            UserProfile(email="a@b.c", resume_text="python kubernetes engineer")
        )
        session.commit()
        app_id = self._app(
            client, url="https://jobs.example.com/posting/1", source="linkedin"
        )
        monkeypatch.setattr(
            "app.api.listings.fetch_posting_text", lambda url: self._JD
        )

        resp = client.post("/api/listings/score")
        assert resp.status_code == 200
        assert resp.json()["applications_linked"] >= 1

        session.expire_all()
        listing = session.exec(
            select(JobListing).where(JobListing.application_id == app_id)
        ).first()
        assert listing is not None
        assert listing.status == ListingStatus.APPLIED
        assert listing.source == "linkedin"
        assert listing.description == self._JD
        assert listing.match_score is not None

        app = session.get(Application, app_id)
        assert app.match_score == listing.match_score

    def test_staffing_and_urlless_apps_skipped(
        self, client, session: Session, monkeypatch
    ) -> None:
        session.add(UserProfile(email="a@b.c", resume_text="python"))
        session.commit()
        self._app(client, kind="staffing", url="https://x/jobs/s1")
        self._app(client, url=None)
        monkeypatch.setattr(
            "app.api.listings.fetch_posting_text", lambda url: self._JD
        )

        resp = client.post("/api/listings/score")
        assert resp.json()["applications_linked"] == 0
        assert session.exec(select(JobListing)).all() == []

    def test_existing_listing_linked_not_duplicated(
        self, client, session: Session, monkeypatch
    ) -> None:
        session.add(UserProfile(email="a@b.c", resume_text="python"))
        existing = JobListing(
            source="greenhouse",
            external_id="e9",
            title="Engineer",
            company="Acme",
            url="https://jobs.example.com/posting/2",
            description=self._JD,
            status=ListingStatus.NEW,
        )
        session.add(existing)
        session.commit()
        app_id = self._app(
            client, url="https://jobs.example.com/posting/2"
        )
        monkeypatch.setattr(
            "app.api.listings.fetch_posting_text", lambda url: self._JD
        )

        resp = client.post("/api/listings/score")
        assert resp.json()["applications_linked"] == 0

        session.expire_all()
        rows = session.exec(
            select(JobListing).where(
                JobListing.url == "https://jobs.example.com/posting/2"
            )
        ).all()
        assert len(rows) == 1
        assert rows[0].application_id == app_id


class TestUnsave:
    def _listing(self, session: Session) -> JobListing:
        listing = JobListing(
            source="greenhouse",
            external_id="u1",
            title="Engineer",
            company="Acme",
            url="https://x/jobs/u1",
            description="python job",
            status=ListingStatus.NEW,
        )
        session.add(listing)
        session.commit()
        session.refresh(listing)
        return listing

    def test_unsave_returns_listing_to_new_and_deletes_app(
        self, client, session: Session
    ) -> None:
        listing = self._listing(session)
        app_id = client.post(f"/api/listings/{listing.id}/save").json()["id"]

        resp = client.post(f"/api/listings/{listing.id}/unsave")
        assert resp.status_code == 200
        assert resp.json()["status"] == "new"
        session.expire_all()
        assert session.get(JobListing, listing.id).application_id is None
        assert client.get(f"/api/applications/{app_id}").status_code == 404

    def test_unsave_rejects_progressed_application(
        self, client, session: Session
    ) -> None:
        listing = self._listing(session)
        app_id = client.post(f"/api/listings/{listing.id}/save").json()["id"]
        client.patch(f"/api/applications/{app_id}", json={"stage": "applied"})

        resp = client.post(f"/api/listings/{listing.id}/unsave")
        assert resp.status_code == 409
        session.expire_all()
        row = session.get(JobListing, listing.id)
        assert row.application_id == app_id
        assert row.status == ListingStatus.SAVED
        assert client.get(f"/api/applications/{app_id}").status_code == 200

    def test_unsave_rejects_non_saved_listing(
        self, client, session: Session
    ) -> None:
        listing = self._listing(session)
        assert client.post(f"/api/listings/{listing.id}/unsave").status_code == 409


class TestEmbeddingStaleness:
    def test_scored_but_unembedded_listing_is_stale_when_provider_configured(
        self, client, session: Session, monkeypatch
    ) -> None:
        """Enrich can score a listing before its embedding exists; it must
        stay stale when an embedding provider is configured so a later rescore
        applies semantic + feedback signals."""
        from app.services.ai.client import LLMProvider
        from app.services.jobsources.scoring import SCORE_VERSION

        monkeypatch.setattr(
            "app.services.ai.client.llm_providers",
            lambda: [LLMProvider(name="test", base_url="http://x", api_key="k", model="m")],
        )
        session.add(UserProfile(email="a@b.c", resume_text="python engineer"))
        listing = JobListing(
            source="linkedin",
            external_id="e1",
            title="Engineer",
            company="Acme",
            url="https://x/jobs/e1",
            description="python engineer role",
            status=ListingStatus.APPLIED,
            match_score=50.0,
            score_version=SCORE_VERSION,
        )
        session.add(listing)
        session.commit()

        resp = client.post("/api/listings/score")
        assert resp.status_code == 200
        assert resp.json()["scored"] >= 1


class TestResumeEdit:
    _n = 0

    def _listing(self, session: Session, tailored: dict | None) -> JobListing:
        TestResumeEdit._n += 1
        n = TestResumeEdit._n
        listing = JobListing(
            source="greenhouse",
            external_id=f"r{n}",
            title="Engineer",
            company="Acme",
            url=f"https://x/jobs/r{n}",
            description="python job",
            status=ListingStatus.NEW,
            tailored_resume=tailored,
        )
        session.add(listing)
        session.commit()
        session.refresh(listing)
        return listing

    def test_edit_persists_markdown(self, client, session: Session) -> None:
        listing = self._listing(
            session, {"status": "done", "markdown": "# Old"}
        )
        resp = client.put(
            f"/api/listings/{listing.id}/resume", json={"markdown": "# New"}
        )
        assert resp.status_code == 200
        session.expire_all()
        tailored = session.get(JobListing, listing.id).tailored_resume
        assert tailored["markdown"] == "# New"
        assert tailored["edited_at"]

    def test_edit_requires_done_resume(self, client, session: Session) -> None:
        listing = self._listing(session, {"status": "review", "plan": {}})
        resp = client.put(
            f"/api/listings/{listing.id}/resume", json={"markdown": "# X"}
        )
        assert resp.status_code == 409
        listing2 = self._listing(session, None)
        assert (
            client.put(
                f"/api/listings/{listing2.id}/resume", json={"markdown": "# X"}
            ).status_code
            == 409
        )


class TestCoverLetter:
    _n = 0

    def _listing(self, session: Session, cover_letter: dict | None = None) -> JobListing:
        TestCoverLetter._n += 1
        n = TestCoverLetter._n
        listing = JobListing(
            source="greenhouse",
            external_id=f"cl{n}",
            title="Engineer",
            company="Acme",
            url=f"https://x/jobs/cl{n}",
            description="Need python and kubernetes.",
            status=ListingStatus.NEW,
            cover_letter=cover_letter,
        )
        session.add(listing)
        session.commit()
        session.refresh(listing)
        return listing

    def test_generate_runs_llm_and_stores_letter(
        self, client, session: Session, monkeypatch
    ) -> None:
        import app.services.ai.coverletter as cl_mod

        session.add(UserProfile(email="a@b.c", resume_text="python kubernetes"))
        listing = self._listing(session)
        session.commit()

        monkeypatch.setattr("app.api.listings.llm_available", lambda: True)
        monkeypatch.setattr(
            cl_mod, "chat", lambda *a, **k: "Dear Hiring Manager,\n\nLetter body."
        )

        resp = client.post(f"/api/listings/{listing.id}/cover-letter")
        assert resp.status_code == 200

        session.expire_all()
        letter = session.get(JobListing, listing.id).cover_letter
        assert letter["status"] == "done"
        assert "Dear Hiring Manager" in letter["markdown"]
        assert letter["resume_fingerprint"]

    def test_generate_no_description_errors(
        self, client, session: Session, monkeypatch
    ) -> None:
        import app.services.ai.coverletter as cl_mod

        session.add(UserProfile(email="a@b.c", resume_text="python"))
        listing = self._listing(session)
        listing.description = None
        session.commit()

        monkeypatch.setattr("app.api.listings.llm_available", lambda: True)
        monkeypatch.setattr(
            "app.services.jobsources.fetch_page.fetch_posting_text", lambda url: None
        )

        resp = client.post(f"/api/listings/{listing.id}/cover-letter")
        assert resp.status_code == 200

        session.expire_all()
        letter = session.get(JobListing, listing.id).cover_letter
        assert letter["status"] == "error"
        assert "no job description" in letter["error"]

    def test_edit_persists_and_requires_done(
        self, client, session: Session
    ) -> None:
        listing = self._listing(
            session, {"status": "done", "markdown": "Dear X,\n\nOld"}
        )
        resp = client.put(
            f"/api/listings/{listing.id}/cover-letter",
            json={"markdown": "Dear Y,\n\nNew"},
        )
        assert resp.status_code == 200
        session.expire_all()
        letter = session.get(JobListing, listing.id).cover_letter
        assert letter["markdown"] == "Dear Y,\n\nNew"
        assert letter["edited_at"]

        fresh = self._listing(session)
        assert (
            client.put(
                f"/api/listings/{fresh.id}/cover-letter", json={"markdown": "# X"}
            ).status_code
            == 409
        )


class TestListingUpdate:
    def _listing(
        self, session: Session, url: str = "https://x/jobs/1", **kw
    ) -> JobListing:
        listing = JobListing(
            source="greenhouse",
            external_id=kw.pop("external_id", "e1"),
            title=kw.pop("title", "SWE"),
            company=kw.pop("company", "Acme"),
            url=url,
            status=ListingStatus.NEW,
            **kw,
        )
        session.add(listing)
        session.commit()
        session.refresh(listing)
        return listing

    def test_update_fields(self, client, session: Session) -> None:
        listing = self._listing(session)
        resp = client.patch(
            f"/api/listings/{listing.id}",
            json={
                "title": "Senior SWE",
                "company": "Acme Corp",
                "url": "https://x/jobs/1-full",
                "location": "Remote",
            },
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["title"] == "Senior SWE"
        assert body["url"] == "https://x/jobs/1-full"
        assert body["location"] == "Remote"

        session.expire_all()
        row = session.get(JobListing, listing.id)
        assert row.title == "Senior SWE"

    def test_partial_update_leaves_other_fields(self, client, session: Session) -> None:
        listing = self._listing(session, location="Austin, TX")
        resp = client.patch(
            f"/api/listings/{listing.id}", json={"location": "Remote"}
        )
        assert resp.status_code == 200
        assert resp.json()["title"] == "SWE"
        assert resp.json()["location"] == "Remote"

    def test_blank_url_rejected(self, client, session: Session) -> None:
        listing = self._listing(session)
        resp = client.patch(
            f"/api/listings/{listing.id}", json={"url": "   "}
        )
        assert resp.status_code == 422

    def test_duplicate_url_conflicts(self, client, session: Session) -> None:
        self._listing(session, url="https://x/jobs/other", external_id="e2")
        listing = self._listing(session)
        resp = client.patch(
            f"/api/listings/{listing.id}", json={"url": "https://x/jobs/other"}
        )
        assert resp.status_code == 409

    def test_missing_listing_404(self, client) -> None:
        assert client.patch("/api/listings/9999", json={"title": "X"}).status_code == 404
