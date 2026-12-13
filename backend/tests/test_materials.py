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
