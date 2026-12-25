"""Threads API — multi-application links via the join table."""

from datetime import datetime, timezone

from sqlmodel import Session, select

from app.models import (
    Application,
    MailSource,
    Thread,
    ThreadApplication,
)


def _thread(session: Session, **kwargs) -> Thread:
    thread = Thread(
        source=MailSource.ATS,
        subject=kwargs.pop("subject", "Application update"),
        counterpart="ats@example.com",
        provider_thread_id=kwargs.pop("provider_thread_id", "t-1"),
        last_message_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
        **kwargs,
    )
    session.add(thread)
    session.commit()
    session.refresh(thread)
    return thread


def _app(session: Session, company: str, role: str) -> Application:
    app = Application(company=company, role=role)
    session.add(app)
    session.commit()
    session.refresh(app)
    return app


def _link(session: Session, thread: Thread, app: Application) -> None:
    session.add(ThreadApplication(thread_id=thread.id, application_id=app.id))
    session.commit()


def test_list_threads_filters_by_join_link(client, session: Session) -> None:
    """A thread covering two applications must appear under BOTH
    ?application_id= filters, not just the primary link."""
    app_a = _app(session, "Acme", "Engineer A")
    app_b = _app(session, "Acme", "Engineer B")
    thread = _thread(session, application_id=app_a.id)
    _link(session, thread, app_a)
    _link(session, thread, app_b)

    for app_id in (app_a.id, app_b.id):
        resp = client.get("/api/threads", params={"application_id": app_id})
        assert resp.status_code == 200
        ids = [t["id"] for t in resp.json()]
        assert ids == [thread.id]


def test_thread_read_lists_all_linked_applications(client, session: Session) -> None:
    app_a = _app(session, "Acme", "Engineer A")
    app_b = _app(session, "Acme", "Engineer B")
    thread = _thread(session, application_id=app_a.id)
    _link(session, thread, app_a)
    _link(session, thread, app_b)

    resp = client.get(f"/api/threads/{thread.id}")
    assert resp.status_code == 200
    data = resp.json()
    # Primary first, then the rest.
    assert data["application_ids"] == [app_a.id, app_b.id]
    assert data["application_id"] == app_a.id


def test_unlinked_only_excludes_join_linked_threads(
    client, session: Session
) -> None:
    app = _app(session, "Acme", "Engineer")
    linked = _thread(session, provider_thread_id="t-linked")
    _link(session, linked, app)
    _thread(session, provider_thread_id="t-free")

    resp = client.get("/api/threads", params={"unlinked_only": True})
    ids = {t["provider_thread_id"] for t in resp.json()}
    assert ids == {"t-free"}


def test_thread_read_includes_priority_and_star_metadata(
    client, session: Session
) -> None:
    thread = _thread(
        session,
        attention_level="high",
        attention_reasons=["concrete_role_details", "response_requested"],
        gmail_starred_at=datetime(2026, 1, 2, tzinfo=timezone.utc),
    )

    resp = client.get(f"/api/threads/{thread.id}")

    assert resp.status_code == 200
    data = resp.json()
    assert data["attention_level"] == "high"
    assert data["attention_reasons"] == [
        "concrete_role_details",
        "response_requested",
    ]
    assert data["gmail_starred_at"].startswith("2026-01-02T00:00:00")


def test_patch_application_id_adds_join_row(client, session: Session) -> None:
    app = _app(session, "Acme", "Engineer")
    thread = _thread(session)

    resp = client.patch(
        f"/api/threads/{thread.id}", json={"application_id": app.id}
    )
    assert resp.status_code == 200
    assert resp.json()["application_ids"] == [app.id]

    rows = session.exec(select(ThreadApplication)).all()
    assert [(r.thread_id, r.application_id) for r in rows] == [
        (thread.id, app.id)
    ]


def test_patch_application_id_null_unlinks_all(client, session: Session) -> None:
    app_a = _app(session, "Acme", "Engineer A")
    app_b = _app(session, "Acme", "Engineer B")
    thread = _thread(session, application_id=app_a.id)
    _link(session, thread, app_a)
    _link(session, thread, app_b)

    resp = client.patch(
        f"/api/threads/{thread.id}", json={"application_id": None}
    )
    assert resp.status_code == 200
    assert resp.json()["application_id"] is None
    assert resp.json()["application_ids"] == []
    assert session.exec(select(ThreadApplication)).all() == []


def test_delete_application_removes_join_rows(client, session: Session) -> None:
    app = _app(session, "Acme", "Engineer")
    thread = _thread(session, application_id=app.id)
    _link(session, thread, app)

    resp = client.delete(f"/api/applications/{app.id}")
    assert resp.status_code == 204
    assert session.exec(select(ThreadApplication)).all() == []
