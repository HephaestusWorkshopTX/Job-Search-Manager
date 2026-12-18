from fastapi import APIRouter, Depends, HTTPException
from sqlmodel import Session, select

from app.db import get_session
from app.models import (
    Application,
    MailSource,
    Message,
    MessageDirection,
    MessageRead,
    Thread,
    ThreadApplication,
    ThreadRead,
    ThreadUpdate,
    utcnow,
)
from app.services.gmail.linking import _clean_mail_text, apply_stage_signal

router = APIRouter(prefix="/threads", tags=["threads"])

JUNK_REASONS = {"sender", "topic", "personal", "other"}


@router.get("", response_model=list[ThreadRead])
def list_threads(
    source: MailSource | None = None,
    application_id: int | None = None,
    unlinked_only: bool = False,
    review: str | None = None,
    session: Session = Depends(get_session),
) -> list[Thread]:
    statement = select(Thread).order_by(Thread.last_message_at.desc())
    if source is not None:
        statement = statement.where(Thread.source == source)
    if application_id is not None:
        # Primary link OR any join-table link — ATS threads can cover
        # several applications.
        linked_ids = select(ThreadApplication.thread_id).where(
            ThreadApplication.application_id == application_id
        )
        statement = statement.where(
            (Thread.application_id == application_id)
            | Thread.id.in_(linked_ids)
        )
    if unlinked_only:
        any_link = select(ThreadApplication.thread_id)
        statement = statement.where(
            Thread.application_id.is_(None) & ~Thread.id.in_(any_link)
        )
    if review == "pending":
        # Review queue: borderline threads awaiting a verdict. The default
        # view hides pending items and anything labeled junk.
        statement = statement.where(Thread.needs_review.is_(True))
    else:
        statement = statement.where(
            Thread.needs_review.is_(False),
            (Thread.review_verdict.is_(None)) | (Thread.review_verdict == "relevant"),
        )
    threads = list(session.exec(statement).all())
    ids_map = _application_ids(session, threads)
    reads = []
    for t in threads:
        read = ThreadRead.model_validate(t)
        read.application_ids = ids_map.get(t.id, [])
        reads.append(read)
    return reads


def _application_ids(session: Session, threads: list[Thread]) -> dict[int, list[int]]:
    """thread_id → sorted application ids (primary first, then joins)."""
    if not threads:
        return {}
    rows = session.exec(
        select(ThreadApplication).where(
            ThreadApplication.thread_id.in_([t.id for t in threads])
        )
    ).all()
    by_thread: dict[int, set[int]] = {}
    for row in rows:
        by_thread.setdefault(row.thread_id, set()).add(row.application_id)
    result: dict[int, list[int]] = {}
    for t in threads:
        ids = by_thread.get(t.id, set())
        if t.application_id is not None:
            ids.add(t.application_id)
        # Primary first for stable display.
        ordered = ([t.application_id] if t.application_id is not None else []) + [
            i for i in sorted(ids) if i != t.application_id
        ]
        result[t.id] = ordered
    return result


def _thread_read(session: Session, thread: Thread) -> ThreadRead:
    read = ThreadRead.model_validate(thread)
    read.application_ids = _application_ids(session, [thread]).get(thread.id, [])
    return read


@router.get("/{thread_id}", response_model=ThreadRead)
def get_thread(thread_id: int, session: Session = Depends(get_session)) -> ThreadRead:
    thread = session.get(Thread, thread_id)
    if thread is None:
        raise HTTPException(status_code=404, detail="Thread not found")
    read = ThreadRead.model_validate(thread)
    read.application_ids = _application_ids(session, [thread]).get(thread_id, [])
    return read


@router.patch("/{thread_id}", response_model=ThreadRead)
def update_thread(
    thread_id: int,
    payload: ThreadUpdate,
    session: Session = Depends(get_session),
) -> ThreadRead:
    thread = session.get(Thread, thread_id)
    if thread is None:
        raise HTTPException(status_code=404, detail="Thread not found")
    data = payload.model_dump(exclude_unset=True)
    if "application_id" in data:
        new_app_id = data.pop("application_id")
        if new_app_id is not None:
            app = session.get(Application, new_app_id)
            if app is None:
                raise HTTPException(status_code=404, detail="Application not found")
            join = session.exec(
                select(ThreadApplication).where(
                    ThreadApplication.thread_id == thread.id,
                    ThreadApplication.application_id == new_app_id,
                )
            ).first()
            if join is None:
                session.add(
                    ThreadApplication(
                        thread_id=thread.id, application_id=new_app_id
                    )
                )
            thread.application_id = new_app_id
            # Apply any inbound stage signal (e.g., rejection / interview) from
            # the thread's messages when linking it to an application.
            inbound_msgs = session.exec(
                select(Message)
                .where(
                    Message.thread_id == thread.id,
                    Message.direction == MessageDirection.INBOUND,
                )
                .order_by(Message.sent_at.asc())
            ).all()
            if inbound_msgs:
                for msg in inbound_msgs:
                    combined = _clean_mail_text(
                        f"{thread.subject or ''} {thread.snippet or ''} {(msg.body_text or '')[:3000]}"
                    )
                    apply_stage_signal(app, combined)
            else:
                apply_stage_signal(
                    app,
                    _clean_mail_text(f"{thread.subject or ''} {thread.snippet or ''}"),
                )
            session.add(app)
        else:
            # Unlink detaches the thread from every application.
            for row in session.exec(
                select(ThreadApplication).where(
                    ThreadApplication.thread_id == thread.id
                )
            ).all():
                session.delete(row)
            thread.application_id = None
    if "review_verdict" in data:
        verdict = data["review_verdict"]
        if verdict is not None and verdict not in ("relevant", "junk"):
            raise HTTPException(
                status_code=422, detail="review_verdict must be 'relevant' or 'junk'"
            )
        thread.needs_review = False
        thread.reviewed_at = utcnow() if verdict is not None else None
    if (
        "junk_reason" in data
        and data["junk_reason"] is not None
        and data["junk_reason"] not in JUNK_REASONS
    ):
        raise HTTPException(
            status_code=422,
            detail="junk_reason must be one of: " + ", ".join(sorted(JUNK_REASONS)),
        )
    for field, value in data.items():
        setattr(thread, field, value)
    session.add(thread)
    session.commit()
    session.refresh(thread)
    read = ThreadRead.model_validate(thread)
    read.application_ids = _application_ids(session, [thread]).get(thread.id, [])
    return read


@router.get("/{thread_id}/messages", response_model=list[MessageRead])
def list_messages(
    thread_id: int, session: Session = Depends(get_session)
) -> list[Message]:
    thread = session.get(Thread, thread_id)
    if thread is None:
        raise HTTPException(status_code=404, detail="Thread not found")
    statement = (
        select(Message).where(Message.thread_id == thread_id).order_by(Message.sent_at)
    )
    return list(session.exec(statement).all())
