"""Application materials library endpoints."""

from fastapi.testclient import TestClient


def test_create_list_get_update_delete(client: TestClient) -> None:
    created = client.post(
        "/api/materials",
        json={
            "kind": "cover_letter",
            "filename": "ExampleCo cover letter.txt",
            "text": "Dear Hiring Team, ...",
            "role": "Scientific Advisor",
            "company": "ExampleCo",
        },
    )
    assert created.status_code == 201
    material = created.json()
    assert material["kind"] == "cover_letter"
    assert material["origin"] == "uploaded"

    listed = client.get("/api/materials", params={"kind": "cover_letter"})
    assert [m["id"] for m in listed.json()] == [material["id"]]

    # q filter matches role/company/filename
    assert client.get("/api/materials", params={"q": "exampleco"}).json()
    assert client.get("/api/materials", params={"q": "nomatch"}).json() == []

    updated = client.put(
        f"/api/materials/{material['id']}", json={"text": "edited body"}
    )
    assert updated.status_code == 200
    assert updated.json()["text"] == "edited body"
    assert updated.json()["updated_at"] >= material["updated_at"]

    assert client.delete(f"/api/materials/{material['id']}").status_code == 204
    assert client.get(f"/api/materials/{material['id']}").status_code == 404


def test_upload_extracts_text(client: TestClient) -> None:
    resp = client.post(
        "/api/materials/upload",
        files=[
            ("files", ("resume-v1.txt", b"Jane Doe\nEngineer\nPython, FDA", "text/plain")),
            ("files", ("letter.docx.txt", b"Dear team,\nCover letter body", "text/plain")),
        ],
        data={"kind": "resume"},
    )
    assert resp.status_code == 201
    rows = resp.json()
    assert len(rows) == 2
    assert all(r["text"] for r in rows)
    assert rows[0]["filename"] == "resume-v1.txt"


def test_upload_rejects_unsupported_type(client: TestClient) -> None:
    resp = client.post(
        "/api/materials/upload",
        files=[("files", ("archive.zip", b"PK\x03\x04", "application/zip"))],
    )
    assert resp.status_code == 422


def test_404s(client: TestClient) -> None:
    assert client.get("/api/materials/9999").status_code == 404
    assert client.put("/api/materials/9999", json={"text": "x"}).status_code == 404
    assert client.delete("/api/materials/9999").status_code == 404


class TestReportScore:
    def test_all_matched_is_100(self) -> None:
        from app.services.ai.analysis import report_score

        reqs = [
            {"kind": "must_have", "verdict": "matched"},
            {"kind": "nice_to_have", "verdict": "matched"},
        ]
        assert report_score(reqs) == 100

    def test_must_have_weighs_more(self) -> None:
        from app.services.ai.analysis import report_score

        # One missing must-have hurts more than one missing nice-to-have.
        must_gap = report_score(
            [
                {"kind": "must_have", "verdict": "missing"},
                {"kind": "must_have", "verdict": "matched"},
                {"kind": "nice_to_have", "verdict": "matched"},
            ]
        )
        nice_gap = report_score(
            [
                {"kind": "must_have", "verdict": "matched"},
                {"kind": "must_have", "verdict": "matched"},
                {"kind": "nice_to_have", "verdict": "missing"},
            ]
        )
        assert must_gap is not None and nice_gap is not None
        assert must_gap < nice_gap

    def test_partial_counts_half_and_empty_is_none(self) -> None:
        from app.services.ai.analysis import report_score

        assert report_score([{"kind": "must_have", "verdict": "partial"}]) == 50
        assert report_score([{"kind": "must_have", "verdict": "matched"}]) == 100
        assert report_score([]) is None
        assert report_score([{"kind": "must_have"}]) is None

    def test_responsibility_partial_counts_full(self) -> None:
        from app.services.ai.analysis import report_score

        # Duties aren't qualifications: partial evidence of a responsibility
        # shouldn't drag the score; missing still does.
        assert (
            report_score([{"kind": "responsibility", "verdict": "partial"}]) == 100
        )
        assert (
            report_score([{"kind": "responsibility", "verdict": "missing"}]) == 0
        )
        assert (
            report_score([{"kind": "nice_to_have", "verdict": "partial"}]) == 50
        )

    def test_report_score_profile_overrides(self) -> None:
        from app.services.ai.analysis import report_score

        reqs = [
            {
                "kind": "must_have",
                "verdict": "missing",
                "text": "US citizen required",
            },
            {
                "kind": "must_have",
                "verdict": "partial",
                "text": "AWS experience",
            },
        ]
        # Confirmed skills lift missing/partial verdicts to matched.
        assert report_score(reqs, confirmed_skills=["US citizenship", "AWS"]) == 100
        # Missing skills drag a matched verdict to zero.
        assert (
            report_score(
                [
                    {
                        "kind": "must_have",
                        "verdict": "matched",
                        "text": "Kubernetes required",
                    }
                ],
                missing_skills=["k8s"],
            )
            == 0
        )
        # Missing wins over confirmed when both fuzzy-hit the same req.
        assert (
            report_score(
                [
                    {
                        "kind": "must_have",
                        "verdict": "matched",
                        "text": "AWS required",
                    }
                ],
                missing_skills=["AWS"],
                confirmed_skills=["AWS"],
            )
            == 0
        )

    def test_report_score_or_requirement_semantics(self) -> None:
        from app.services.ai.analysis import report_score

        # "nanotech or CS/AI" — lacking nanotech alone can't fail it.
        or_req = {
            "kind": "must_have",
            "verdict": "matched",
            "text": "Experience in nanotechnology or computer science domain",
        }
        assert (
            report_score(
                [or_req], missing_skills=["nanotechnology"]
            )
            == 100
        )
        # ...but lacking EVERY alternative does.
        assert (
            report_score(
                [or_req],
                missing_skills=["nanotechnology", "computer science"],
            )
            == 0
        )
        # A confirmed skill covering any alternative satisfies it even
        # when the resume verdict was missing.
        assert (
            report_score(
                [{**or_req, "verdict": "missing"}],
                confirmed_skills=["computer science"],
            )
            == 100
        )
        # Explicit any_of list wins over text splitting.
        any_of_req = {
            "kind": "must_have",
            "verdict": "missing",
            "text": "Experience with LangGraph, Langfuse, pgvector, or OpenSearch",
            "any_of": ["LangGraph", "Langfuse", "pgvector", "OpenSearch"],
        }
        assert (
            report_score([any_of_req], confirmed_skills=["pgvector"]) == 100
        )
