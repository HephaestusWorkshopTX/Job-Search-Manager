"""Job-source adapter + poller tests with a fake HTTP client — no network."""

import pytest
from sqlmodel import Session, select

from app.models import JobListing, TrackedOrg
from app.services.jobsources import poller
from app.services.jobsources.adp import ADAPTER as ADP
from app.services.jobsources.ashby import ADAPTER as ASHBY
from app.services.jobsources.clinchtalent import ADAPTER as CLINCHTALENT
from app.services.jobsources.greenhouse import ADAPTER as GREENHOUSE
from app.services.jobsources.lever import ADAPTER as LEVER
from app.services.jobsources.registry import detect_adapter
from app.services.jobsources.rippling import ADAPTER as RIPPLING
from app.services.jobsources.smartrecruiters import ADAPTER as SMARTRECRUITERS
from app.services.jobsources.ultipro import ADAPTER as ULTIPRO
from app.services.jobsources.workday import ADAPTER as WORKDAY


class _FakeResponse:
    def __init__(self, data):
        self._data = data

    def raise_for_status(self):
        return None

    def json(self):
        return self._data


class FakeClient:
    """Routes keyed by (method, url); params ignored — tests use single pages."""

    def __init__(self, routes: dict[tuple[str, str], object]):
        self.routes = routes
        self.calls: list[tuple[str, str]] = []

    def get(self, url, params=None, **kwargs):
        self.calls.append(("GET", url))
        return _FakeResponse(self.routes[("GET", url)])

    def post(self, url, json=None, **kwargs):
        self.calls.append(("POST", url))
        return _FakeResponse(self.routes[("POST", url)])


class TestDetectAdapter:
    def test_known_platforms(self) -> None:
        assert detect_adapter("https://acme.wd5.myworkdayjobs.com/en-US/Careers") is WORKDAY
        assert detect_adapter("https://boards.greenhouse.io/acme") is GREENHOUSE
        assert detect_adapter("https://jobs.lever.co/acme") is LEVER
        assert detect_adapter("https://jobs.ashbyhq.com/acme") is ASHBY
        assert detect_adapter("https://jobs.smartrecruiters.com/acme") is SMARTRECRUITERS
        assert (
            detect_adapter("https://myjobs.adp.com/ecsfederal/cx/job-listing") is ADP
        )
        assert detect_adapter("https://ats.rippling.com/acme") is RIPPLING
        assert (
            detect_adapter(
                "https://careers.untsystem.edu/jobs/search/search-page-unt-staff"
            )
            is CLINCHTALENT
        )
        # Bare /jobs/search filter URLs (adjunct board) also match.
        assert (
            detect_adapter("https://careers.untsystem.edu/jobs/search?page=1")
            is CLINCHTALENT
        )
        # Host-matched adapters still win over the Clinch path heuristic.
        assert (
            detect_adapter("https://boards.greenhouse.io/acme/jobs/search/x")
            is GREENHOUSE
        )

    def test_unknown_and_non_http(self) -> None:
        assert detect_adapter("https://acme.com/careers") is None
        assert detect_adapter("not a url") is None
        assert detect_adapter("ftp://x.com") is None


class TestWorkdayAdapter:
    def test_fetch_normalizes_postings(self) -> None:
        client = FakeClient(
            {
                (
                    "POST",
                    "https://acme.wd5.myworkdayjobs.com/wday/cxs/acme/Careers/jobs",
                ): {
                    "jobPostings": [
                        {
                            "title": "Software Engineer",
                            "externalPath": "/job/Dallas-EEUU/Software-Engineer_R123",
                            "locationsText": "Dallas, TX",
                        }
                    ]
                }
            }
        )
        postings = WORKDAY.fetch(
            "https://acme.wd5.myworkdayjobs.com/en-US/Careers", client=client
        )
        assert len(postings) == 1
        p = postings[0]
        assert p.title == "Software Engineer"
        assert p.location == "Dallas, TX"
        assert p.url == (
            "https://acme.wd5.myworkdayjobs.com/en-US/Careers"
            "/job/Dallas-EEUU/Software-Engineer_R123"
        )

    def test_fetch_url_without_locale_defaults_en_us(self) -> None:
        client = FakeClient(
            {
                (
                    "POST",
                    "https://acme.wd5.myworkdayjobs.com/wday/cxs/acme/Careers/jobs",
                ): {
                    "jobPostings": [
                        {
                            "title": "SWE",
                            "externalPath": "/job/X/SWE_R1",
                        }
                    ]
                }
            }
        )
        postings = WORKDAY.fetch(
            "https://acme.wd5.myworkdayjobs.com/Careers", client=client
        )
        assert postings[0].url == (
            "https://acme.wd5.myworkdayjobs.com/en-US/Careers/job/X/SWE_R1"
        )


class TestGreenhouseAdapter:
    def test_fetch(self) -> None:
        client = FakeClient(
            {
                (
                    "GET",
                    "https://boards-api.greenhouse.io/v1/boards/acme/jobs",
                ): {
                    "jobs": [
                        {
                            "id": 42,
                            "title": "PM",
                            "absolute_url": "https://boards.greenhouse.io/acme/jobs/42",
                            "location": {"name": "Remote"},
                        }
                    ]
                }
            }
        )
        postings = GREENHOUSE.fetch("https://boards.greenhouse.io/acme", client=client)
        assert postings[0].external_id == "42"
        assert postings[0].location == "Remote"


class TestLeverAdapter:
    def test_fetch(self) -> None:
        client = FakeClient(
            {
                ("GET", "https://api.lever.co/v0/postings/acme"): [
                    {
                        "id": "abc",
                        "text": "Designer",
                        "hostedUrl": "https://jobs.lever.co/acme/abc",
                        "categories": {"location": "NYC"},
                        "createdAt": 1730000000000,
                    }
                ]
            }
        )
        postings = LEVER.fetch("https://jobs.lever.co/acme", client=client)
        assert postings[0].title == "Designer"
        assert postings[0].location == "NYC"
        assert postings[0].posted_at is not None


class TestAshbyAndSmartRecruiters:
    def test_ashby(self) -> None:
        client = FakeClient(
            {
                ("GET", "https://api.ashbyhq.com/posting-api/job-board/acme"): {
                    "jobs": [
                        {
                            "id": "j1",
                            "title": "Analyst",
                            "jobUrl": "https://jobs.ashbyhq.com/acme/j1",
                            "locationName": "Austin",
                            "isListed": True,
                        },
                        {"id": "j2", "title": "Hidden", "isListed": False},
                    ]
                }
            }
        )
        postings = ASHBY.fetch("https://jobs.ashbyhq.com/acme", client=client)
        assert [p.title for p in postings] == ["Analyst"]

    def test_smartrecruiters(self) -> None:
        client = FakeClient(
            {
                (
                    "GET",
                    "https://api.smartrecruiters.com/v1/companies/acme/postings",
                ): {
                    "content": [
                        {
                            "id": "sr1",
                            "name": "Nurse",
                            "location": {"city": "Dallas", "country": "US"},
                        }
                    ],
                    "totalFound": 1,
                }
            }
        )
        postings = SMARTRECRUITERS.fetch(
            "https://jobs.smartrecruiters.com/acme", client=client
        )
        assert postings[0].title == "Nurse"
        assert postings[0].location == "Dallas, US"


class TestAdpAdapter:
    _CAREER_SITE = (
        "GET",
        "https://myjobs.adp.com/public/staffing/v1/career-site/ecsfederal",
    )
    _SEARCH = (
        "GET",
        "https://my.adp.com/myadp_prefix/mycareer/public/staffing/v1/"
        "job-requisitions/apply-custom-filters",
    )

    def _client(self, jobs: list[dict]) -> FakeClient:
        return FakeClient(
            {
                self._CAREER_SITE: {"myJobsToken": "tok123", "orgoid": "ORG"},
                self._SEARCH: {"count": len(jobs), "jobRequisitions": jobs},
            }
        )

    def test_fetch_normalizes_postings(self) -> None:
        client = self._client(
            [
                {
                    "reqId": "5001",
                    "jobTitle": "Systems Engineer",
                    "publishedJobTitle": "Sr Systems Engineer",
                    "type": "Normal",
                    "workLevelCode": "Full-time",
                    "jobDescription": "<p>Build <b>systems</b>.</p>",
                    "jobQualifications": "<ul><li>5 yrs</li></ul>",
                    "requisitionLocations": [
                        {
                            "primaryIndicator": True,
                            "address": {
                                "cityName": "Fairfax",
                                "countrySubdivisionLevel1": {
                                    "longName": "Virginia"
                                },
                                "country": {"longName": "United States"},
                            },
                        }
                    ],
                }
            ]
        )
        postings = ADP.fetch(
            "https://myjobs.adp.com/ecsfederal/cx/job-listing?rb=CareerSite",
            client=client,
        )
        assert len(postings) == 1
        p = postings[0]
        assert p.external_id == "5001"
        assert p.title == "Sr Systems Engineer"
        assert p.url == (
            "https://myjobs.adp.com/ecsfederal/cx/job-details?reqId=5001"
        )
        assert p.location == "Fairfax, Virginia, United States"
        assert "Build systems." in p.description
        assert "5 yrs" in p.description

    def test_fetch_missing_token_raises(self) -> None:
        client = FakeClient(
            {self._CAREER_SITE: {"orgoid": "ORG"}, self._SEARCH: {"count": 0}}
        )
        with pytest.raises(RuntimeError, match="myJobsToken"):
            ADP.fetch("https://myjobs.adp.com/ecsfederal", client=client)

    @pytest.mark.parametrize(
        ("description", "expected"),
        [
            (
                "<p>Acme seeks an Analyst to work in a hybrid capacity "
                "(1-2 days per week onsite) for the client.</p>",
                "Fairfax, Virginia, United States (Hybrid)",
            ),
            (
                "<p>Acme is seeking a Developer to work in our "
                "Washington, DC office / remote.</p>",
                "Fairfax, Virginia, United States (Remote)",
            ),
            ("<p>Acme seeks a Developer for our Arlington office.</p>",
             "Fairfax, Virginia, United States"),
            # Boilerplate must not flip the badge.
            ("<p>Join a team that values remote and on-site collaboration. "
             "This role is based in our Fairfax office.</p>",
             "Fairfax, Virginia, United States"),
        ],
    )
    def test_work_mode_from_description(
        self, description: str, expected: str
    ) -> None:
        client = self._client(
            [
                {
                    "reqId": "5001",
                    "jobTitle": "Engineer",
                    "jobDescription": description,
                    "requisitionLocations": [
                        {
                            "primaryIndicator": True,
                            "address": {
                                "cityName": "Fairfax",
                                "countrySubdivisionLevel1": {
                                    "longName": "Virginia"
                                },
                                "country": {"longName": "United States"},
                            },
                        }
                    ],
                }
            ]
        )
        postings = ADP.fetch(
            "https://myjobs.adp.com/ecsfederal/cx/job-listing", client=client
        )
        assert postings[0].location == expected

    def test_match_rejects_non_site_paths(self) -> None:
        assert ADP.match("https://myjobs.adp.com/public/staffing/v1/x") is False
        assert ADP.match("https://example.com/ecsfederal/cx/job-listing") is False


class TestRipplingAdapter:
    def test_fetch_normalizes_postings(self) -> None:
        client = FakeClient(
            {
                (
                    "GET",
                    "https://api.rippling.com/platform/api/ats/v1/board/acme/jobs",
                ): [
                    {
                        "uuid": "u1",
                        "name": "AI Engineer",
                        "url": "https://ats.rippling.com/acme/jobs/u1",
                        "workLocation": {"label": "Remote (United States)"},
                        "createdOn": "2026-09-19T10:12:44.161000-07:00",
                    }
                ]
            }
        )
        postings = RIPPLING.fetch("https://ats.rippling.com/acme", client=client)
        assert len(postings) == 1
        p = postings[0]
        assert p.external_id == "u1"
        assert p.title == "AI Engineer"
        assert p.location == "Remote (United States)"
        assert p.posted_at is not None

    def test_describe_joins_company_and_role(self) -> None:
        client = FakeClient(
            {
                (
                    "GET",
                    "https://api.rippling.com/platform/api/ats/v1/board/acme/jobs/u1",
                ): {
                    "description": {
                        "company": "<p>About us</p>",
                        "role": "<p>Do things</p>",
                    }
                }
            }
        )
        from app.services.jobsources.base import JobPosting

        text = RIPPLING.describe(
            "https://ats.rippling.com/acme",
            JobPosting(external_id="u1", title="T", url="https://x"),
            client=client,
        )
        assert "About us" in text and "Do things" in text


class TestPoller:
    def test_upsert_dedupes_and_preserves_status(self, session: Session) -> None:
        from app.services.jobsources.base import JobPosting

        org = TrackedOrg(name="Acme", domain="acme.com", careers_url="https://x")
        session.add(org)
        session.commit()

        posting = JobPosting(
            external_id="e1", title="Eng", url="https://x/jobs/1", location="Dallas"
        )
        listing, created = poller.upsert_listing(session, org, "workday", posting)
        assert created is True
        session.commit()
        listing, created = poller.upsert_listing(session, org, "workday", posting)
        assert created is False
        session.commit()
        assert listing.id is not None

        rows = session.exec(select(JobListing)).all()
        assert len(rows) == 1
        assert rows[0].company == "Acme"
        assert rows[0].tracked_org_id == org.id

    def test_poll_org_uses_detected_adapter(self, session: Session, monkeypatch) -> None:
        from app.services.jobsources.base import JobPosting

        org = TrackedOrg(
            name="Acme",
            domain="acme.com",
            careers_url="https://acme.wd5.myworkdayjobs.com/en-US/Careers",
        )
        session.add(org)
        session.commit()

        class FakeAdapter:
            name = "workday"

            def fetch(self, url, client=None):
                return [
                    JobPosting(
                        external_id="e9",
                        title="SWE",
                        url="https://acme.wd5.myworkdayjobs.com/job/1",
                    )
                ]

        monkeypatch.setattr(poller, "detect_adapter", lambda url: FakeAdapter())
        stats = poller.poll_org(session, org)
        assert stats.fetched == 1 and stats.new == 1
        row = session.exec(select(JobListing)).one()
        assert row.title == "SWE"

    def test_poll_org_describes_new_listings(self, session: Session, monkeypatch) -> None:
        from app.services.jobsources.base import JobPosting

        org = TrackedOrg(
            name="Acme",
            domain="acme.com",
            careers_url="https://boards.greenhouse.io/acme",
        )
        session.add(org)
        session.commit()

        class FakeAdapter:
            name = "greenhouse"

            def fetch(self, url, client=None):
                return [
                    JobPosting(
                        external_id="e1",
                        title="SWE",
                        url="https://boards.greenhouse.io/acme/jobs/e1",
                    )
                ]

            def describe(self, url, posting, client=None):
                return "We need Python and medical device experience."

        monkeypatch.setattr(poller, "detect_adapter", lambda url: FakeAdapter())
        stats = poller.poll_org(session, org)
        assert stats.new == 1
        row = session.exec(select(JobListing)).one()
        assert row.description == "We need Python and medical device experience."

    def test_poll_org_describe_failure_keeps_listing(self, session: Session, monkeypatch) -> None:
        from app.services.jobsources.base import JobPosting

        org = TrackedOrg(
            name="Acme",
            domain="acme.com",
            careers_url="https://boards.greenhouse.io/acme",
        )
        session.add(org)
        session.commit()

        class FakeAdapter:
            name = "greenhouse"

            def fetch(self, url, client=None):
                return [
                    JobPosting(
                        external_id="e1",
                        title="SWE",
                        url="https://boards.greenhouse.io/acme/jobs/e1",
                    )
                ]

            def describe(self, url, posting, client=None):
                raise RuntimeError("boom")

        monkeypatch.setattr(poller, "detect_adapter", lambda url: FakeAdapter())
        stats = poller.poll_org(session, org)
        assert stats.new == 1
        row = session.exec(select(JobListing)).one()
        assert row.description is None


class _HtmlResponse:
    def __init__(self, text: str):
        self.text = text

    def raise_for_status(self):
        return None


class HtmlClient:
    """Routes keyed by URL returning HTML text (job-source pages)."""

    def __init__(self, routes: dict[str, str]):
        self.routes = routes
        self.calls: list[str] = []

    def get(self, url, **kwargs):
        self.calls.append(url)
        return _HtmlResponse(self.routes[url])


_CLINCH_PAGE_1 = """
<html><head><script src="https://files.clinchtalent.com/x/y.js"></script></head>
<body>
<article class="col-12 job-search-results-card-col">
  <div class="card job-search-results-card"><div class="card-body job-search-results-card-body">
    <h3 class="card-title job-search-results-card-title">
      <a id="link_job_title_1_0_0" href="https://careers.untsystem.edu/jobs/swe-denton-texas-united-states-abc">Software Engineer</a>
    </h3>
    <div class="job-component-details x">
      <div class="job-component-list job-component-list-location"><ul>
        <li class="job-component-icon-and-text job-component-location">
          <i class="fas fa-location-arrow"></i>
          <span id="location_icon_text_x">Denton, Texas, United States</span></li>
      </ul></div>
    </div>
    <p class="card-text job-search-results-summary" id="summary_1_0_0">Build things.</p>
  </div></div>
</article>
<a class="page-link" rel="next" href="/jobs/search/search-page-unt-staff?page=2">&#8250;</a>
</body></html>
"""

_CLINCH_PAGE_2 = """
<html><head><script src="https://files.clinchtalent.com/x/y.js"></script></head>
<body>
<article class="col-12 job-search-results-card-col">
  <div class="card job-search-results-card"><div class="card-body job-search-results-card-body">
    <h3 class="card-title job-search-results-card-title">
      <a id="link_job_title_1_0_1" href="https://careers.untsystem.edu/jobs/data-analyst-denton-texas-united-states-def">Data Analyst</a>
    </h3>
    <div class="job-component-details x">
      <div class="job-component-list job-component-list-location"><ul>
        <li class="job-component-icon-and-text job-component-location">
          <i class="fas fa-location-arrow"></i>
          <span id="location_icon_text_y">Frisco, Texas, United States</span></li>
      </ul></div>
    </div>
    <p class="card-text job-search-results-summary" id="summary_1_0_1">Analyze data.</p>
  </div></div>
</article>
</body></html>
"""

_CLINCH_BASE = "https://careers.untsystem.edu/jobs/search/search-page-unt-staff"
_CLINCH_PAGE_2_URL = _CLINCH_BASE + "?page=2"


class TestClinchTalentAdapter:
    def test_fetch_paginates_and_normalizes(self) -> None:
        client = HtmlClient({_CLINCH_BASE: _CLINCH_PAGE_1, _CLINCH_PAGE_2_URL: _CLINCH_PAGE_2})
        postings = CLINCHTALENT.fetch(_CLINCH_BASE, client=client)
        assert [p.title for p in postings] == ["Software Engineer", "Data Analyst"]
        assert postings[0].url.endswith("swe-denton-texas-united-states-abc")
        assert postings[0].location == "Denton, Texas, United States"
        assert postings[0].description == "Build things."
        assert postings[0].external_id == postings[0].url
        assert client.calls == [_CLINCH_BASE, _CLINCH_PAGE_2_URL]

    def test_fetch_rejects_non_clinch_page(self) -> None:
        client = HtmlClient({"https://acme.com/jobs/search/x": "<html><body>hi</body></html>"})
        with pytest.raises(ValueError, match="not a ClinchTalent"):
            CLINCHTALENT.fetch("https://acme.com/jobs/search/x", client=client)

    def test_describe_reads_json_ld(self) -> None:
        page = """
        <html><head><script type="application/ld+json">
        {"@context":"https://schema.org/","@type":"JobPosting","title":"SWE",
         "description":"<p>Build <b>things</b>.</p>",
         "datePosted":"2026-11-23T22:52:51Z"}
        </script></head><body></body></html>
        """
        client = HtmlClient({"https://x/jobs/swe": page})
        from app.services.jobsources.base import JobPosting

        text = CLINCHTALENT.describe(
            _CLINCH_BASE,
            JobPosting(external_id="x", title="T", url="https://x/jobs/swe"),
            client=client,
        )
        assert text == "Build things."


class TestDescribeAdapters:
    def test_greenhouse_describe(self) -> None:
        client = FakeClient(
            {
                (
                    "GET",
                    "https://boards-api.greenhouse.io/v1/boards/acme/jobs/42",
                ): {"content": "<p>Build <b>things</b>.</p><script>x()</script>"}
            }
        )
        from app.services.jobsources.base import JobPosting

        text = GREENHOUSE.describe(
            "https://boards.greenhouse.io/acme",
            JobPosting(external_id="42", title="T", url="https://x"),
            client=client,
        )
        assert text == "Build things."

    def test_lever_describe_includes_lists(self) -> None:
        client = FakeClient(
            {
                ("GET", "https://api.lever.co/v0/postings/acme/abc"): {
                    "description": "<p>Main body</p>",
                    "lists": [{"text": "Requirements", "content": "<ul><li>Python</li></ul>"}],
                }
            }
        )
        from app.services.jobsources.base import JobPosting

        text = LEVER.describe(
            "https://jobs.lever.co/acme",
            JobPosting(external_id="abc", title="T", url="https://x"),
            client=client,
        )
        assert "Main body" in text
        assert "Python" in text

    def test_workday_describe(self) -> None:
        client = FakeClient(
            {
                (
                    "GET",
                    "https://acme.wd5.myworkdayjobs.com/wday/cxs/acme/Careers/job/Dallas/SWE_R1",
                ): {
                    "jobPostingInfo": {
                        "jobDescription": "<p>Workday body</p>",
                    }
                }
            }
        )
        from app.services.jobsources.base import JobPosting

        text = WORKDAY.describe(
            "https://acme.wd5.myworkdayjobs.com/en-US/Careers",
            JobPosting(
                external_id="/job/Dallas/SWE_R1", title="T", url="https://x"
            ),
            client=client,
        )
        assert text == "Workday body"

    def test_smartrecruiters_describe(self) -> None:
        client = FakeClient(
            {
                (
                    "GET",
                    "https://api.smartrecruiters.com/v1/companies/acme/postings/sr1",
                ): {
                    "jobAd": {
                        "sections": [
                            {"title": "About", "text": "<p>SR body</p>"},
                            {"title": "Reqs", "text": "<p>5 yrs</p>"},
                        ]
                    }
                }
            }
        )
        from app.services.jobsources.base import JobPosting

        text = SMARTRECRUITERS.describe(
            "https://jobs.smartrecruiters.com/acme",
            JobPosting(external_id="sr1", title="T", url="https://x"),
            client=client,
        )
        assert "SR body" in text and "5 yrs" in text


_ULTIPRO_BASE = (
    "https://recruiting2.ultipro.com/BAY1006BML/JobBoard/0669eed3-5441-4f8e-a7b1-c5df596a4dfe"
)

_ULTIPRO_OPP_1 = {
    "Id": "opp-guid-1",
    "Featured": True,
    "Title": "Lab Director",
    "RequisitionNumber": "R-1",
    "FullTime": True,
    "JobCategoryName": "R&D",
    "Locations": [
        {
            "LocalizedName": "Remote",
            "DisplayName": True,
            "Address": {"Line1": "Remote", "City": None, "State": None,
                        "Country": {"Name": "United States"}},
        }
    ],
    "PostedDate": "2026-12-01T10:00:00.000Z",
    "BriefDescription": "<p>Run the lab.</p>",
    "MatchScore": 1.0,
    "MatchedLocations": [],
    "Distance": None,
    "JobLocationType": 2,
    "OpportunityType": 0,
}

_ULTIPRO_OPP_2 = {
    "Id": "opp-guid-2",
    "Featured": False,
    "Title": "Data Scientist",
    "RequisitionNumber": "R-2",
    "FullTime": False,
    "JobCategoryName": "Analytics",
    "Locations": [
        {
            "LocalizedName": None,
            "DisplayName": False,
            "DisplayAddress": True,
            "Address": {"Line1": None, "City": "Dallas",
                        "State": {"Code": "TX", "Name": "Texas"},
                        "Country": {"Name": "United States"}},
        }
    ],
    "PostedDate": None,
    "BriefDescription": None,
    "MatchScore": 1.0,
    "MatchedLocations": [],
    "Distance": None,
    "JobLocationType": 1,
    "OpportunityType": 0,
}

_ULTIPRO_SEARCH_URL = _ULTIPRO_BASE + "/JobBoardView/LoadSearchResults"


class _PagingClient:
    """POST-only client returning successive search pages; records Skip."""

    def __init__(self, pages: list[dict]):
        self.pages = pages
        self.skips: list[int] = []

    def post(self, url, json=None, **kwargs):
        self.skips.append(json["opportunitySearch"]["Skip"])
        return _FakeResponse(self.pages[len(self.skips) - 1])


class TestUltiProAdapter:
    def test_detect_adapter(self) -> None:
        assert (
            detect_adapter(
                "https://recruiting2.ultipro.com/BAY1006BML/JobBoard/abc-123/"
            )
            is ULTIPRO
        )
        assert (
            detect_adapter("https://recruiting.ultipro.com/ACME/JobBoard/")
            is ULTIPRO
        )
        assert detect_adapter("https://recruiting2.ultipro.com/") is None
        assert detect_adapter("https://example.com/jobboard/x") is None

    def test_fetch_normalizes_postings(self) -> None:
        client = FakeClient(
            {
                ("POST", _ULTIPRO_SEARCH_URL): {
                    "opportunities": [_ULTIPRO_OPP_1, _ULTIPRO_OPP_2],
                    "totalCount": 2,
                    "initialTotalOpportunitiesCount": 2,
                    "locations": [],
                }
            }
        )
        postings = ULTIPRO.fetch(_ULTIPRO_BASE + "/", client=client)
        assert [p.title for p in postings] == ["Lab Director", "Data Scientist"]
        p1, p2 = postings
        assert p1.external_id == "opp-guid-1"
        assert p1.url == (
            _ULTIPRO_BASE + "/OpportunityDetail?opportunityId=opp-guid-1"
        )
        assert p1.location == "Remote"
        assert p1.description == "Run the lab."
        assert p1.posted_at is not None and p1.posted_at.year == 2026
        assert p2.location == "Dallas, Texas, United States"
        assert p2.description is None
        assert p2.posted_at is None
        # careers_url with a board id needs no preliminary GET.
        assert client.calls == [("POST", _ULTIPRO_SEARCH_URL)]

    def test_fetch_paginates_until_total_count(self, monkeypatch) -> None:
        monkeypatch.setattr("app.services.jobsources.ultipro._PAGE_SIZE", 1)
        client = _PagingClient(
            [
                {
                    "opportunities": [_ULTIPRO_OPP_1],
                    "totalCount": 2,
                    "initialTotalOpportunitiesCount": 2,
                    "locations": [],
                },
                {
                    "opportunities": [_ULTIPRO_OPP_2],
                    "totalCount": 2,
                    "initialTotalOpportunitiesCount": 2,
                    "locations": [],
                },
            ]
        )
        postings = ULTIPRO.fetch(_ULTIPRO_BASE + "/", client=client)
        assert [p.external_id for p in postings] == ["opp-guid-1", "opp-guid-2"]
        assert client.skips == [0, 1]

    def test_fetch_rejects_non_board_url(self) -> None:
        client = FakeClient(
            {
                ("GET", "https://recruiting2.ultipro.com/"): {},
                ("GET", "https://recruiting2.ultipro.com/Search"): {},
                ("GET", "https://recruiting2.ultipro.com/Opportunities"): {},
            }
        )
        with pytest.raises(ValueError, match="job board id"):
            ULTIPRO.fetch("https://recruiting2.ultipro.com/", client=client)

    def test_describe_reads_embedded_detail_json(self) -> None:
        import json as _json

        detail = {
            "Id": "opp-guid-1",
            "Title": "Lab Director",
            "Description": "<p>Do <b>science</b>.</p><ul><li>PhD</li></ul>",
            "CompensationAnnualMinimum": 90000,
            "CompensationAnnualMaximum": 120000,
            "CompensationCurrencyCode": "USD",
        }
        page = (
            "<html><body><script>var x = new US.Opportunity."
            "CandidateOpportunityDetail("
            + _json.dumps(detail)
            + ");</script></body></html>"
        )
        url = _ULTIPRO_BASE + "/OpportunityDetail?opportunityId=opp-guid-1"
        client = HtmlClient({url: page})
        from app.services.jobsources.base import JobPosting

        text = ULTIPRO.describe(
            _ULTIPRO_BASE,
            JobPosting(external_id="opp-guid-1", title="T", url=url),
            client=client,
        )
        assert "Do science." in text
        assert "PhD" in text
        assert "Compensation: $90,000–$120,000 USD/year" in text

    def test_describe_returns_none_without_marker(self) -> None:
        url = _ULTIPRO_BASE + "/OpportunityDetail?opportunityId=x"
        client = HtmlClient({url: "<html><body>no model</body></html>"})
        from app.services.jobsources.base import JobPosting

        assert (
            ULTIPRO.describe(
                _ULTIPRO_BASE,
                JobPosting(external_id="x", title="T", url=url),
                client=client,
            )
            is None
        )


class TestHtmlToText:
    def test_strips_markup_and_scripts(self) -> None:
        from app.services.jobsources.htmltext import html_to_text

        html = "<div><h2>Role</h2><p>Line one<br>line two</p><script>bad()</script></div>"
        text = html_to_text(html)
        assert "Role" in text
        assert "Line one" in text and "line two" in text
        assert "bad()" not in text
        assert "<" not in text

    def test_empty(self) -> None:
        from app.services.jobsources.htmltext import html_to_text

        assert html_to_text(None) == ""
        assert html_to_text("") == ""


class TestDiscoveryKeywordBlacklist:
    def test_poll_org_hard_drops_blacklisted_titles_before_llm(
        self, session: Session, monkeypatch
    ) -> None:
        from app.models import UserProfile
        from app.services.jobsources.base import JobPosting

        session.add(
            UserProfile(
                email="user@example.com",
                role_domains="data scientist, research scientist",
                excluded_keywords="intern, sales",
            )
        )
        org = TrackedOrg(
            name="Acme",
            domain="acme.com",
            careers_url="https://boards.greenhouse.io/acme",
        )
        session.add(org)
        session.commit()

        class FakeAdapter:
            name = "greenhouse"

            def fetch(self, url, client=None):
                return [
                    JobPosting(
                        external_id="1",
                        title="Data Scientist Intern",
                        url="https://boards.greenhouse.io/acme/jobs/1",
                    ),
                    JobPosting(
                        external_id="2",
                        title="Enterprise Sales Representative",
                        url="https://boards.greenhouse.io/acme/jobs/2",
                    ),
                    JobPosting(
                        external_id="3",
                        title="Senior Data Scientist",
                        url="https://boards.greenhouse.io/acme/jobs/3",
                    ),
                ]

        llm_calls: list[list[tuple[str, str]]] = []
        monkeypatch.setattr(poller, "detect_adapter", lambda url: FakeAdapter())
        monkeypatch.setattr(
            poller,
            "llm_role_filter",
            lambda items, domains: (llm_calls.append(items), [True] * len(items))[1],
        )

        stats = poller.poll_org(session, org)
        assert stats.fetched == 3
        assert stats.new == 1
        assert stats.filtered == 2
        assert llm_calls == []
        rows = session.exec(select(JobListing)).all()
        assert [r.title for r in rows] == ["Senior Data Scientist"]

    def test_profile_save_filters_existing_new_listings_only(
        self, session: Session
    ) -> None:
        from app.api.profile import upsert_profile
        from app.models import ListingStatus, ProfileUpdate

        new_intern = JobListing(
            source="greenhouse",
            external_id="a1",
            title="Bioinformatics Intern",
            company="Acme",
            url="https://example.com/1",
            status=ListingStatus.NEW,
        )
        saved_intern = JobListing(
            source="greenhouse",
            external_id="a2",
            title="Research Intern",
            company="Acme",
            url="https://example.com/2",
            status=ListingStatus.SAVED,
        )
        new_keep = JobListing(
            source="greenhouse",
            external_id="a3",
            title="Internal Systems Scientist",
            company="Acme",
            url="https://example.com/3",
            status=ListingStatus.NEW,
        )
        session.add_all([new_intern, saved_intern, new_keep])
        session.commit()

        upsert_profile(
            ProfileUpdate(email="user@example.com", excluded_keywords="intern"),
            session=session,
        )
        session.refresh(new_intern)
        session.refresh(saved_intern)
        session.refresh(new_keep)

        assert new_intern.status == ListingStatus.FILTERED
        assert saved_intern.status == ListingStatus.SAVED
        assert new_keep.status == ListingStatus.NEW
