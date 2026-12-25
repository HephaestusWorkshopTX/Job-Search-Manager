"""Sync tests with a fake Gmail client — no network."""

import base64
from datetime import datetime, timezone

from sqlmodel import Session, select

from app.models import (
    Application,
    ApplicationKind,
    ApplicationStage,
    BlockedSender,
    JobSource,
    MailSource,
    Message,
    MessageDirection,
    SyncState,
    Thread,
    ThreadApplication,
    TrackedOrg,
)
from app.services.gmail.client import GmailAPIError
from app.services.gmail.sync import recompute_stored_attention, run_sync


def _b64(text: str) -> str:
    return base64.urlsafe_b64encode(text.encode()).decode().rstrip("=")


def _gmail_message(
    msg_id: str,
    thread_id: str,
    sender: str,
    subject: str,
    body: str = "hello",
    internal_date_ms: int = 1730000000000,
) -> dict:
    return {
        "id": msg_id,
        "threadId": thread_id,
        "snippet": f"{sender}: {subject}",
        "internalDate": str(internal_date_ms),
        "payload": {
            "mimeType": "text/plain",
            "headers": [
                {"name": "From", "value": sender},
                {"name": "Subject", "value": subject},
            ],
            "body": {"data": _b64(body)},
        },
    }


class FakeGmailClient:
    """Implements the surface run_sync uses, without HTTP."""

    def __init__(
        self,
        message_ids: list[str],
        threads: dict[str, dict],
        query_thread_ids: dict[str, list[str]] | None = None,
    ):
        self._message_ids = message_ids
        self._threads = threads
        self._query_thread_ids = query_thread_ids
        self.closed = False
        self.starred_messages: list[str] = []

    def list_thread_ids(self, query: str, max_results: int = 100) -> list[str]:
        if self._query_thread_ids is not None:
            return self._query_thread_ids.get(query, [])
        return list(self._threads)

    def list_history_added(self, start_history_id: str) -> list[str]:
        return self._message_ids

    def get_message(self, message_id: str) -> dict:
        for tid, thread in self._threads.items():
            for m in thread["messages"]:
                if m["id"] == message_id:
                    return {"id": message_id, "threadId": tid}
        raise AssertionError(f"unknown message {message_id}")

    def get_thread(self, thread_id: str) -> dict:
        return self._threads[thread_id]

    def get_profile(self) -> dict:
        return {"historyId": "999", "emailAddress": "me@example.com"}

    def star_message(self, message_id: str) -> None:
        self.starred_messages.append(message_id)

    def close(self) -> None:
        self.closed = True


def _thread(tid: str, *messages: dict) -> dict:
    return {"id": tid, "snippet": messages[-1]["snippet"], "messages": list(messages)}


def test_sync_bootstraps_and_links(session: Session) -> None:
    application = Application(company="Acme Corp", role="Engineer")
    session.add(application)
    session.commit()

    thread = _thread(
        "t1",
        _gmail_message(
            "m1", "t1", "recruiter@acme.com", "Your application to Acme Corp"
        ),
    )
    client = FakeGmailClient(["m1"], {"t1": thread})

    stats = run_sync(session, client=client)

    assert stats.threads_new == 1
    assert stats.messages_new == 1
    assert stats.linked == 1

    stored = session.exec(select(Thread)).one()
    assert stored.provider_thread_id == "t1"
    assert stored.source == MailSource.OTHER  # acme.com is not a known ATS domain
    assert stored.application_id == application.id

    message = session.exec(select(Message)).one()
    assert message.external_id == "m1"
    assert message.direction.value == "inbound"

    state = session.get(SyncState, "gmail")
    assert state is not None and state.cursor == "999"


def test_sync_skips_personal_mail_and_dedupes(session: Session) -> None:
    personal = _thread(
        "t2",
        _gmail_message("m2", "t2", "mom@gmail.com", "dinner friday?", "see you at 7"),
    )
    job = _thread(
        "t3",
        _gmail_message(
            "m3", "t3", "no-reply@acme.greenhouse.io", "Application update", "status"
        ),
    )
    client = FakeGmailClient(["m2", "m3"], {"t2": personal, "t3": job})

    stats = run_sync(session, client=client)

    assert stats.threads_new == 1
    assert stats.skipped_unrelated == 1
    stored = session.exec(select(Thread)).one()
    assert stored.source == MailSource.ATS

    # Re-run with same data → no duplicates.
    client2 = FakeGmailClient(["m2", "m3"], {"t2": personal, "t3": job})
    stats2 = run_sync(session, client=client2)
    assert stats2.threads_new == 0
    assert stats2.messages_new == 0
    assert len(session.exec(select(Thread)).all()) == 1


def test_sync_ingests_tracked_org_mail_without_keywords(session: Session) -> None:
    """A tracked org's mail is ingested even with no job keywords, via the
    per-domain bootstrap query."""
    session.add(TrackedOrg(name="Actalent", domain="actalent.com"))
    session.commit()

    org_thread = _thread(
        "t9",
        _gmail_message(
            "m9", "t9", "Jane Doe <jane.doe@actalent.com>", "Following up",
            "hope your week's going well",
        ),
    )
    # Main bootstrap query returns nothing; only the watched-domain query hits.
    client = FakeGmailClient(
        [],
        {"t9": org_thread},
        query_thread_ids={"from:actalent.com newer_than:180d": ["t9"]},
    )

    stats = run_sync(session, client=client)

    assert stats.threads_new == 1
    stored = session.exec(select(Thread)).one()
    assert stored.provider_thread_id == "t9"
    assert stored.counterpart == "Jane Doe <jane.doe@actalent.com>"


def test_sync_routes_borderline_to_review_and_drops_junk(session: Session) -> None:
    """Score band (0, threshold) from generic senders → needs_review; score 0
    and ATS-digest scores → dropped entirely."""
    borderline = _thread(
        "tb",
        _gmail_message(
            "mb", "tb", "talent@unknown-staffing.io", "Quick follow up",
            "circling back on our conversation",
        ),
    )
    junk = _thread(
        "tj",
        _gmail_message("mj", "tj", "mom@gmail.com", "dinner friday?", "see you at 7"),
    )
    digest = _thread(
        "td",
        _gmail_message(
            "md", "td", "jobs@linkedin.com", "This week on LinkedIn", "top posts"
        ),
    )
    client = FakeGmailClient(
        [],
        {"tb": borderline, "tj": junk, "td": digest},
        query_thread_ids={
            "from:actalent.com newer_than:180d": [],
        },
    )
    # Force the main bootstrap query to return all three thread ids.
    client._query_thread_ids = None

    stats = run_sync(session, client=client)

    assert stats.threads_new == 1
    assert stats.queued_for_review == 1
    assert stats.skipped_unrelated == 2

    stored = session.exec(select(Thread)).one()
    assert stored.provider_thread_id == "tb"
    assert stored.needs_review is True
    assert stored.match_score > 0


def test_sync_skips_low_score_outbound_mail(
    session: Session, monkeypatch
) -> None:
    """Outbound mail from the user is never borderline-review material —
    a low-scoring sent thread is skipped like other unrelated mail."""
    monkeypatch.setattr(
        "app.services.gmail.tokens.account_email", lambda: "me@example.com"
    )
    outbound = _gmail_message(
        "mo", "to", "me@example.com", "Hello", "just saying hi"
    )
    outbound["snippet"] = "me@example.com: following up on your application"
    thread = _thread("to", outbound)
    client = FakeGmailClient([], {"to": thread})

    stats = run_sync(session, client=client)

    assert stats.threads_new == 0
    assert stats.queued_for_review == 0
    assert stats.skipped_unrelated == 1
    assert session.exec(select(Thread)).all() == []


def test_review_verdict_via_api(client) -> None:
    """PATCH review_verdict labels a pending thread and hides it from the
    default inbox; junk verdicts stay hidden, relevant ones reappear."""
    from app.db import engine
    from sqlmodel import Session as _Session

    with _Session(engine) as s:
        pending = Thread(
            source=MailSource.OTHER,
            subject="maybe job?",
            counterpart="talent@unknown.io",
            provider_thread_id="tp",
            needs_review=True,
            match_score=2,
        )
        s.add(pending)
        s.commit()
        pending_id = pending.id

    pending_resp = client.get("/api/threads?review=pending")
    assert pending_resp.status_code == 200
    assert any(t["id"] == pending_id for t in pending_resp.json())
    # Default view hides pending threads.
    default_resp = client.get("/api/threads")
    assert all(t["id"] != pending_id for t in default_resp.json())

    rel = client.patch(
        f"/api/threads/{pending_id}", json={"review_verdict": "relevant"}
    )
    assert rel.status_code == 200
    assert rel.json()["needs_review"] is False
    assert rel.json()["review_verdict"] == "relevant"
    # Relevant verdict → back in the default inbox.
    assert any(t["id"] == pending_id for t in client.get("/api/threads").json())

    junk = client.patch(f"/api/threads/{pending_id}", json={"review_verdict": "junk"})
    assert junk.status_code == 200
    assert all(t["id"] != pending_id for t in client.get("/api/threads").json())


def test_sync_routes_paid_research_to_own_lane(session: Session) -> None:
    """Research-study mail is stored with mail_kind='research' even when its
    score is borderline — it never lands in the job inbox or review queue."""
    research = _thread(
        "tr",
        _gmail_message(
            "mr", "tr", "dhairya.sharma@crossinghurdles.com",
            "Earn $85 | Software Developers: Interview on AI Assistant "
            "Integrations",
            "Share what you shipped in a 30-minute remote interview",
        ),
    )
    outreach = _thread(
        "to",
        _gmail_message(
            "mo", "to", "jane@talent-staffing.co",
            "I came across your profile — contract role",
            "would you be open to a conversation",
        ),
    )
    client = FakeGmailClient([], {"tr": research, "to": outreach})

    stats = run_sync(session, client=client)

    assert stats.threads_new == 2
    assert stats.queued_for_review == 0

    by_pid = {t.provider_thread_id: t for t in session.exec(select(Thread)).all()}
    assert by_pid["tr"].mail_kind == "research"
    assert by_pid["tr"].needs_review is False
    assert by_pid["to"].mail_kind == "outreach"


def test_sync_marks_actionable_outreach_as_priority(session: Session) -> None:
    """Concrete direct recruiter outreach is high attention; opportunity
    digests remain ordinary outreach even when both land in the same lane."""
    strong_body = (
        "I'm a recruiter with Acme Staffing. Your background is a strong "
        "match for a contract opening with a client.\n"
        "Job description: Platform Engineer\n"
        "Location: Remote\n"
        "Duration: 6 month contract\n"
        "If interested, please reply ASAP."
    )
    strong = _thread(
        "tp",
        _gmail_message(
            "mp", "tp", "Alex Rivera <alex@staffing.example>",
            "Contract position opportunity", strong_body,
        ),
    )
    digest = _thread(
        "tdigest",
        _gmail_message(
            "md", "tdigest", "Careers <jobs@staffing.example>",
            "New job opportunities matching your criteria",
            "We found open opportunities that match your job search criteria.",
        ),
    )
    client = FakeGmailClient([], {"tp": strong, "tdigest": digest})

    stats = run_sync(session, client=client)

    assert stats.threads_new == 2
    by_pid = {t.provider_thread_id: t for t in session.exec(select(Thread)).all()}
    assert by_pid["tp"].attention_level == "high"
    assert "concrete_role_details" in (by_pid["tp"].attention_reasons or [])
    assert "response_requested" in (by_pid["tp"].attention_reasons or [])
    assert by_pid["tdigest"].attention_level == "normal"


def test_sync_stars_recent_priority_outreach_when_scope_available(
    session: Session, monkeypatch
) -> None:
    monkeypatch.setattr(
        "app.services.gmail.tokens.has_star_write_scope", lambda: True
    )
    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    thread = _priority_thread("tstar", "mstar", now_ms)
    client = FakeGmailClient([], {"tstar": thread})

    stats = run_sync(session, client=client)

    assert client.starred_messages == ["mstar"]
    assert stats.gmail_starred == 1
    stored = session.exec(select(Thread)).one()
    assert stored.gmail_starred_at is not None


class FailingStarClient(FakeGmailClient):
    def star_message(self, message_id: str) -> None:
        raise GmailAPIError(403, "insufficient permissions")


def _priority_thread(tid: str, mid: str, internal_date_ms: int) -> dict:
    return _thread(
        tid,
        _gmail_message(
            mid, tid, "Alex Rivera <alex@staffing.example>",
            "Contract position opportunity",
            "I'm a recruiter with Acme Staffing. Your background is a strong "
            "match for a contract opening. Location: Remote. Duration: 6 "
            "month contract. If interested, please reply ASAP.",
            internal_date_ms=internal_date_ms,
        ),
    )


def test_sync_does_not_star_stale_priority_outreach(
    session: Session, monkeypatch
) -> None:
    monkeypatch.setattr(
        "app.services.gmail.tokens.has_star_write_scope", lambda: True
    )
    stale = _priority_thread("tstale", "mstale", 1730000000000)
    client = FakeGmailClient([], {"tstale": stale})

    stats = run_sync(session, client=client)

    assert client.starred_messages == []
    assert stats.gmail_starred == 0
    assert stats.gmail_star_deferred == 0
    stored = session.exec(select(Thread)).one()
    assert stored.attention_level == "high"
    assert stored.gmail_starred_at is None


def test_star_failure_is_reported_without_failing_sync(
    session: Session, monkeypatch
) -> None:
    monkeypatch.setattr(
        "app.services.gmail.tokens.has_star_write_scope", lambda: True
    )
    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    thread = _priority_thread("tstarerr", "mstarerr", now_ms)
    client = FailingStarClient([], {"tstarerr": thread})

    stats = run_sync(session, client=client)

    assert stats.threads_new == 1
    assert stats.gmail_starred == 0
    assert any("star thread" in error for error in stats.errors)
    stored = session.exec(select(Thread)).one()
    assert stored.gmail_starred_at is None


def test_actionable_outreach_with_role_title_subject_is_ingested(
    session: Session,
) -> None:
    """Detailed recruiter outreach often has only the role title in the
    subject; strong full-body evidence must not strand it in review."""
    raw = _gmail_message(
        "mtitle", "ttitle", "Alex Rivera <alex@example.net>", "Platform Engineer",
        "I'm a recruiter with Acme Staffing. Your background is a strong "
        "match for a contract opening with a client. Job description: "
        "Platform Engineer. Location: Remote. Duration: 6 month contract. "
        "If interested, please reply ASAP.",
    )
    raw["snippet"] = "I'm a recruiter contacting you about a contract opening..."
    thread_data = _thread("ttitle", raw)
    client = FakeGmailClient([], {"ttitle": thread_data})

    stats = run_sync(session, client=client)

    assert stats.threads_new == 1
    stored = session.exec(select(Thread)).one()
    assert stored.attention_level == "high"
    assert stored.needs_review is False


def test_actionable_outreach_needs_no_subject_or_snippet_keyword(
    session: Session,
) -> None:
    raw = _gmail_message(
        "mfullbody", "tfullbody", "Alex Rivera <alex@example.net>",
        "Platform Engineer",
        "I'm a recruiter with Acme Staffing. Your background is a strong "
        "match for a contract opening with a client. Job description: "
        "Platform Engineer. Location: Remote. Duration: 6 month contract. "
        "If interested, please reply ASAP.",
    )
    thread_data = _thread("tfullbody", raw)
    client = FakeGmailClient([], {"tfullbody": thread_data})

    stats = run_sync(session, client=client)

    assert stats.threads_new == 1
    stored = session.exec(select(Thread)).one()
    assert stored.attention_level == "high"
    assert stored.needs_review is False


def _detailed_role_title_thread(
    thread_id: str, sender: str, subject: str = "Platform Engineer"
) -> dict:
    raw = _gmail_message(
        f"m-{thread_id}", thread_id, sender, subject,
        "I'm a recruiter with Acme Staffing. Your background is a strong "
        "match for a contract opening. Job description: Platform Engineer. "
        "Location: Remote. Duration: 6 month contract. If interested, "
        "please reply ASAP.",
    )
    return _thread(thread_id, raw)


def test_bootstrap_fetches_recruiter_body_candidates(session: Session) -> None:
    """First-run/cursor-expiry discovery must include direct recruiter mail
    whose subject is only a role title, not just subject-keyword matches."""
    thread_data = _detailed_role_title_thread(
        "tbodyquery", "Alex Rivera <alex@example.net>"
    )

    class RecruiterQueryClient(FakeGmailClient):
        def list_thread_ids(self, query: str, max_results: int = 100) -> list[str]:
            return ["tbodyquery"] if "recruiter" in query else []

    client = RecruiterQueryClient([], {"tbodyquery": thread_data})

    stats = run_sync(session, client=client)

    assert stats.threads_new == 1
    stored = session.exec(select(Thread)).one()
    assert stored.attention_level == "high"


def test_priority_override_never_readmits_user_blocked_sender(
    session: Session,
) -> None:
    session.add(BlockedSender(pattern="spammy.example", kind="domain"))
    session.commit()
    thread_data = _detailed_role_title_thread(
        "tblocked", "Alex Rivera <alex@spammy.example>"
    )
    client = FakeGmailClient([], {"tblocked": thread_data})

    stats = run_sync(session, client=client)

    assert stats.threads_new == 0
    assert session.exec(select(Thread)).all() == []


def test_priority_override_never_readmits_non_job_consumer_sender(
    session: Session,
) -> None:
    thread_data = _detailed_role_title_thread(
        "tconsumer", "Alex Rivera <alex@netflix.com>"
    )
    client = FakeGmailClient([], {"tconsumer": thread_data})

    stats = run_sync(session, client=client)

    assert stats.threads_new == 0
    assert session.exec(select(Thread)).all() == []


def test_priority_override_never_readmits_lifecycle_subject(
    session: Session,
) -> None:
    thread_data = _detailed_role_title_thread(
        "tlifecycle", "Alex Rivera <alex@example.net>",
        "Instant Work Offer: Generalist Expert",
    )
    client = FakeGmailClient([], {"tlifecycle": thread_data})

    stats = run_sync(session, client=client)

    assert stats.threads_new == 0
    assert session.exec(select(Thread)).all() == []


def test_sync_defers_gmail_star_without_write_scope(session: Session) -> None:
    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    thread = _priority_thread("tdefer", "mdefer", now_ms)
    client = FakeGmailClient([], {"tdefer": thread})

    stats = run_sync(session, client=client)

    assert client.starred_messages == []
    assert stats.gmail_starred == 0
    assert stats.gmail_star_deferred == 1
    stored = session.exec(select(Thread)).one()
    assert stored.gmail_starred_at is None


def test_attention_uses_latest_inbound_transport_after_user_reply(
    session: Session, monkeypatch
) -> None:
    monkeypatch.setattr(
        "app.services.gmail.tokens.account_email", lambda: "me@example.com"
    )
    inbound = _gmail_message(
        "minbulk", "treplybulk", "jobs@staffing.example",
        "Contract position opening",
        "Our staffing team has a contract opening. Location: Remote. "
        "Duration: 6 month contract. If interested, please reply ASAP.",
    )
    inbound["payload"]["headers"].append(
        {"name": "List-Unsubscribe", "value": "<mailto:leave@staffing.example>"}
    )
    outbound = _gmail_message(
        "moutreply", "treplybulk", "me@example.com",
        "Re: Contract position opening", "Thanks, I will follow up.",
        internal_date_ms=1730000001000,
    )
    thread_data = _thread("treplybulk", inbound, outbound)
    client = FakeGmailClient([], {"treplybulk": thread_data})

    run_sync(session, client=client)

    stored = session.exec(select(Thread)).one()
    assert stored.attention_level == "normal"


def test_sync_backfills_bulk_transport_on_existing_messages(
    session: Session,
) -> None:
    """Rows written before transport persistence can be repaired when Gmail
    later refetches the same message headers."""
    thread = Thread(
        source=MailSource.OTHER,
        subject="Contract position opening",
        counterpart="jobs@staffing.example",
        provider_thread_id="texistingbulk",
        mail_kind="outreach",
        attention_level="high",
    )
    session.add(thread)
    session.flush()
    session.add(
        Message(
            thread_id=thread.id,
            external_id="mexistingbulk",
            direction=MessageDirection.INBOUND,
            sender="jobs@staffing.example",
            is_bulk=False,
            body_text="contract opening",
        )
    )
    session.commit()
    raw = _gmail_message(
        "mexistingbulk", "texistingbulk", "jobs@staffing.example",
        "Contract position opening", "contract opening",
    )
    raw["payload"]["headers"].append(
        {"name": "List-Unsubscribe", "value": "<mailto:leave@staffing.example>"}
    )
    thread_data = _thread("texistingbulk", raw)
    client = FakeGmailClient([], {"texistingbulk": thread_data})

    run_sync(session, client=client)

    stored_message = session.exec(select(Message)).one()
    assert stored_message.is_bulk is True


def test_recompute_stored_attention_preserves_bulk_transport_context(
    session: Session,
) -> None:
    raw = _gmail_message(
        "mbulk", "tbulk", "jobs@staffing.example", "Contract position opening",
        "Our staffing team has a contract opening. Location: Remote. "
        "Duration: 6 month contract. If interested, please reply ASAP.",
    )
    raw["payload"]["headers"].append(
        {"name": "List-Unsubscribe", "value": "<mailto:leave@staffing.example>"}
    )
    thread_data = _thread("tbulk", raw)
    client = FakeGmailClient([], {"tbulk": thread_data})
    run_sync(session, client=client)
    stored = session.exec(select(Thread)).one()
    assert stored.attention_level == "normal"

    recompute_stored_attention(session)

    session.refresh(stored)
    assert stored.attention_level == "normal"


def test_recompute_stored_attention_uses_full_message_body(session: Session) -> None:
    thread = Thread(
        source=MailSource.OTHER,
        subject="Contract position opportunity",
        counterpart="Alex Rivera <alex@staffing.example>",
        provider_thread_id="tbackfill",
        snippet="I have an opening",
        mail_kind="outreach",
    )
    session.add(thread)
    session.flush()
    session.add(
        Message(
            thread_id=thread.id,
            external_id="mbackfill",
            direction=MessageDirection.INBOUND,
            sender="Alex Rivera <alex@staffing.example>",
            body_text=(
                "I'm a recruiter with Acme Staffing. Your background is a "
                "strong match for a contract opening. Location: Remote. "
                "Duration: 6 month contract. If interested, please reply ASAP."
            ),
        )
    )

    updated = recompute_stored_attention(session)

    assert updated == 1
    session.refresh(thread)
    assert thread.attention_level == "high"
    assert "concrete_role_details" in (thread.attention_reasons or [])


def test_recompute_promotes_high_attention_out_of_review_queue(
    session: Session,
) -> None:
    thread = Thread(
        source=MailSource.OTHER,
        subject="Platform Engineer",
        counterpart="Alex Rivera <alex@example.net>",
        provider_thread_id="treviewbackfill",
        snippet="Platform Engineer",
        mail_kind="outreach",
        needs_review=True,
    )
    session.add(thread)
    session.flush()
    session.add(
        Message(
            thread_id=thread.id,
            external_id="mreviewbackfill",
            direction=MessageDirection.INBOUND,
            sender="Alex Rivera <alex@example.net>",
            body_text=(
                "I'm a recruiter with Acme Staffing. Your background is a "
                "strong match for a contract opening. Job description: "
                "Platform Engineer. Location: Remote. Duration: 6 month "
                "contract. If interested, please reply ASAP."
            ),
        )
    )

    recompute_stored_attention(session)

    session.refresh(thread)
    assert thread.attention_level == "high"
    assert thread.needs_review is False


def test_recompute_never_promotes_user_blocked_sender(
    session: Session,
) -> None:
    """Backfill must honor the same user-block boundary as ingest."""
    session.add(BlockedSender(pattern="example.net", kind="domain"))
    thread = Thread(
        source=MailSource.OTHER,
        subject="Platform Engineer",
        counterpart="Alex Rivera <alex@example.net>",
        provider_thread_id="tblockedbackfill",
        snippet="Platform Engineer",
        mail_kind="outreach",
        needs_review=True,
    )
    session.add(thread)
    session.flush()
    session.add(
        Message(
            thread_id=thread.id,
            external_id="mblockedbackfill",
            direction=MessageDirection.INBOUND,
            sender="Alex Rivera <alex@example.net>",
            body_text=(
                "I'm a recruiter with Acme Staffing. Your background is a "
                "strong match for a contract opening. Job description: "
                "Platform Engineer. Location: Remote. Duration: 6 month "
                "contract. If interested, please reply ASAP."
            ),
        )
    )

    recompute_stored_attention(session)

    session.refresh(thread)
    assert thread.needs_review is True


def test_sync_links_staffing_org_threads_to_staffing_pipeline(
    session: Session,
) -> None:
    """Mail from a staffing-flagged tracked org auto-creates a
    kind=staffing Application and links the thread — even when the sender
    domain differs from the org domain (myKelly → kellyservices.com)."""
    session.add(
        TrackedOrg(
            name="myKelly", domain="mykelly.com",
            domain_aliases="kellyservices.com", is_staffing=True,
        )
    )
    session.commit()

    thread = _thread(
        "ts",
        _gmail_message(
            "ms", "ts",
            '"myKelly.com" <noreply_mykelly@kellyservices.com>',
            "You've successfully submitted your credentials",
            "next steps",
        ),
    )
    # kellyservices.com is an alias → its per-domain bootstrap query hits.
    client = FakeGmailClient(
        [], {"ts": thread},
        query_thread_ids={"from:kellyservices.com newer_than:180d": ["ts"]},
    )

    stats = run_sync(session, client=client)

    assert stats.threads_new == 1
    assert stats.linked == 1
    stored = session.exec(select(Thread)).one()
    app = session.get(Application, stored.application_id)
    assert app is not None
    assert app.kind == ApplicationKind.STAFFING
    assert app.company == "myKelly"

    # Employer orgs never create staffing links.
    session.add(TrackedOrg(name="Acme", domain="acme.com"))
    session.commit()
    other = _thread(
        "te",
        _gmail_message("me", "te", "jane@acme.com", "Following up", "hello"),
    )
    # Second sync uses the history cursor → message-id path.
    client2 = FakeGmailClient(["me"], {"te": other})
    run_sync(session, client=client2)
    employer_thread = session.exec(
        select(Thread).where(Thread.provider_thread_id == "te")
    ).one()
    assert employer_thread.application_id is None


def test_sync_confirmation_email_creates_application(session: Session) -> None:
    """An application-confirmation email with no matching app creates a JOB
    pipeline entry and links the thread — applications started outside the
    tracker still get tracked."""
    thread = _thread(
        "tc",
        _gmail_message(
            "mc", "tc",
            "Northstar HR <northstar.hr.dept@msg.clrco.com>",
            "Application received",
            "Dear Alex, Thank you for your interest in the Innovations "
            "Engineer position at Northstar Imaging Group and "
            "for taking the time to submit your application. We have "
            "successfully received it.",
        ),
    )
    client = FakeGmailClient(["mc"], {"tc": thread})

    stats = run_sync(session, client=client)

    assert stats.threads_new == 1
    assert stats.linked == 1
    stored = session.exec(select(Thread)).one()
    app = session.get(Application, stored.application_id)
    assert app is not None
    assert app.kind == ApplicationKind.JOB
    assert app.stage.value == "applied"
    assert app.company == "Northstar Imaging Group"
    assert app.role == "Innovations Engineer"


def test_sync_confirmation_rejection_sets_stage(session: Session) -> None:
    thread = _thread(
        "tr",
        _gmail_message(
            "mr", "tr", "talent@acme.example", "Update on your application",
            "Thank you for your interest in the Data Scientist position at "
            "Acme Labs. Unfortunately, we will not be moving forward with "
            "your application.",
        ),
    )
    client = FakeGmailClient(["mr"], {"tr": thread})
    run_sync(session, client=client)

    stored = session.exec(select(Thread)).one()
    app = session.get(Application, stored.application_id)
    assert app is not None
    assert app.stage.value == "rejected"
    assert app.company == "Acme Labs"


def test_sync_rejection_updates_existing_application(session: Session) -> None:
    """A rejection notice that arrives after the app exists must move the
    stage — confirmation mail links to the existing app but previously
    never re-evaluated stage."""
    app = Application(
        company="State Medical Center",
        role="Research Scientist, Biomedical Optics, Demo Lab",
        source=JobSource.DIRECT,
        stage=ApplicationStage.APPLIED,
    )
    session.add(app)
    session.add(TrackedOrg(name="State Medical", domain="statemed.example.edu"))
    session.commit()

    thread = _thread(
        "ts",
        _gmail_message(
            "ms", "ts",
            "State Medical Talent Acquisition <TalentAcquisition@statemed.example.edu>",
            "Research Scientist, Biomedical Optics, Demo Lab",
            "Hello Alex, Thank you for your interest in the Research "
            "Scientist, Biomedical Optics, Demo Lab position at State "
            "Medical Center and for taking the time to apply. "
            "After careful consideration, we are not moving forward with "
            "your candidacy.",
        ),
    )
    client = FakeGmailClient(["ms"], {"ts": thread})
    run_sync(session, client=client)

    session.refresh(app)
    assert app.stage == ApplicationStage.REJECTED


def test_sync_confirmation_advances_saved_to_applied(session: Session) -> None:
    """A confirmation notice matching an existing SAVED application must
    move it to APPLIED — the app was saved from a listing but the user
    did apply, and the mail is the proof."""
    app = Application(
        company="Meridian Associates",
        role="Senior Scientist / Engineer: Advanced Physical, "
        "Computational & Imaging Systems",
        source=JobSource.DIRECT,
        stage=ApplicationStage.SAVED,
    )
    session.add(app)
    session.commit()

    thread = _thread(
        "tc",
        _gmail_message(
            "mc", "tc",
            "Meridian Associates <no-reply@ats.rippling.com>",
            "Thank you for applying to Meridian Associates LLC",
            "Dear Alex, Thank you for applying for the Senior "
            "Scientist / Engineer: Advanced Physical, Computational & "
            "Imaging Systems position. We have received your application.",
        ),
    )
    client = FakeGmailClient(["mc"], {"tc": thread})
    run_sync(session, client=client)

    session.refresh(app)
    assert app.stage == ApplicationStage.APPLIED


def test_sync_cancelled_position_notice_does_not_create_application(
    session: Session,
) -> None:
    """'Position has been cancelled' mail thanks the candidate for their
    interest — confirmation phrasing alone must not create an app."""
    thread = _thread(
        "tn",
        _gmail_message(
            "mn", "tn", "Apex Talent Acquisition <do-not-reply@candidatecare.com>",
            "APX -3088-UI/UX Developer has been cancelled",
            "Dear Alex: We wanted to update you on the status of the "
            "UI/UX Developer position that you applied for. We have "
            "cancelled the position and will no longer be seeking "
            "candidates to fill it. Thank you for your interest in "
            "employment at Apex Federal, LLC.",
        ),
    )
    client = FakeGmailClient(["mn"], {"tn": thread})
    run_sync(session, client=client)

    assert session.exec(select(Application)).all() == []


def test_sync_marketing_career_blast_does_not_create_application(
    session: Session,
) -> None:
    """Generic 'A career opportunity with' marketing mail must not create
    an app under a stripped-generic company name like 'Opportunities'."""
    thread = _thread(
        "tm",
        _gmail_message(
            "mm", "tm", "Career Opportunities <do-not-reply@candidatecare.com>",
            "A career opportunity with",
            "Dear Alex: Apex Federal, LLC is currently hiring and we "
            "would like to invite you to visit our career center to view "
            "our open employment opportunities. Thank you for your "
            "interest in employment.",
        ),
    )
    client = FakeGmailClient(["mm"], {"tm": thread})
    run_sync(session, client=client)

    assert session.exec(select(Application)).all() == []


def test_sync_confirmation_links_via_signature_company(
    session: Session,
) -> None:
    """ATS mail that names the employer only in a 'X Hiring Team' signature
    and says 'applying to the ROLE' must link to the existing app instead
    of creating a duplicate under the ATS display name."""
    app = Application(
        company="Northstar Imaging Group",
        role="Innovations Engineer",
        source=JobSource.DIRECT,
        stage=ApplicationStage.SAVED,
    )
    session.add(app)
    session.commit()

    thread = _thread(
        "tsig",
        _gmail_message(
            "msig", "tsig",
            "Northstar HR Dept via ClearCompany Talent Management "
            "<northstar.hr.dept@msg.clrco.com>",
            "Application Complete",
            "Hello Alex, Thank you for applying to the Innovations "
            "Engineer. We are currently reviewing applications.\r\n"
            "\r\nNorthstar Imaging Group Hiring Team",
        ),
    )
    client = FakeGmailClient(["msig"], {"tsig": thread})
    run_sync(session, client=client)

    apps = session.exec(select(Application)).all()
    assert len(apps) == 1
    assert apps[0].id == app.id
    session.refresh(app)
    assert app.stage == ApplicationStage.APPLIED


def test_sync_workday_ats_vendor_domain_creates_application(session: Session) -> None:
    """ATS mail from a shared vendor domain (optima@myworkday.com) resolves
    the employer from the sender display name, extracts the role from
    'applying for the role of X', and a later rejection thread flips the
    stage to rejected."""
    confirm = _thread(
        "ta",
        _gmail_message(
            "ma", "ta", "Optima Workday <optima@myworkday.com>",
            "Application Received for Principal Engineer Device Design",
            "Dear Alex Rivera, Thank you for applying for the role of "
            "Principal Engineer Device Design - R-2026-00123. We are "
            "currently processing your application and will be in contact "
            "with you in due course.",
        ),
    )
    reject = _thread(
        "tb",
        _gmail_message(
            "mb", "tb", "Optima Workday <optima@myworkday.com>",
            "Update on Your Job Application",
            "Dear Alex, Thank you for your interest in the Principal "
            "Engineer Device Design position. Regrettably, we must inform "
            "you that your application is no longer being considered for "
            "this position.",
        ),
    )
    client = FakeGmailClient(["ma", "mb"], {"ta": confirm, "tb": reject})
    run_sync(session, client=client)

    apps = session.exec(select(Application)).all()
    assert len(apps) == 1
    app = apps[0]
    assert app.company == "Optima"
    assert app.role == "Principal Engineer Device Design"
    assert app.stage == ApplicationStage.REJECTED
    threads = session.exec(select(Thread)).all()
    assert all(t.application_id == app.id for t in threads)


def test_sync_non_confirmation_does_not_create_application(session: Session) -> None:
    """Job-adjacent mail that isn't a confirmation stays unlinked."""
    thread = _thread(
        "tn",
        _gmail_message(
            "mn", "tn", "recruiter@gmail.com",
            "Software Engineer opportunity",
            "Saw your profile, would love to chat about a role.",
        ),
    )
    client = FakeGmailClient(["mn"], {"tn": thread})
    run_sync(session, client=client)

    stored = session.exec(select(Thread)).one()
    assert stored.application_id is None
    assert session.exec(select(Application)).all() == []


def test_sync_confirmation_dedupes_existing_application(session: Session) -> None:
    """A second confirmation for the same role links the existing app
    instead of creating a duplicate."""
    app = Application(
        company="Northstar Imaging Group",
        role="Innovations Engineer",
    )
    session.add(app)
    session.commit()

    thread = _thread(
        "td",
        _gmail_message(
            "md", "td", "hr@northstar.example", "Application received",
            "Thank you for applying for the Innovations Engineer position "
            "at Northstar Imaging Group.",
        ),
    )
    client = FakeGmailClient(["md"], {"td": thread})
    stats = run_sync(session, client=client)

    assert stats.linked == 1
    assert len(session.exec(select(Application)).all()) == 1
    stored = session.exec(select(Thread)).one()
    assert stored.application_id == app.id


def test_sync_threaded_confirmations_create_separate_applications(
    session: Session,
) -> None:
    """Some employers send one "Application Confirmation" per application and
    Gmail threads them together — every inbound message must be scanned,
    not just the latest, or earlier confirmations never create apps."""
    session.add(TrackedOrg(name="State University", domain="stateu.example.edu"))
    session.commit()

    thread = _thread(
        "tu",
        _gmail_message(
            "mu1", "tu", "jobs@stateu.example.edu", "Application Confirmation",
            "Dear Alex Rivera, Thank you for submitting your application "
            "for Academic Support Specialist – Undergraduate Student "
            "Services. Your application id is APP-000101.",
            internal_date_ms=1730000000000,
        ),
        _gmail_message(
            "mu2", "tu", "jobs@stateu.example.edu", "Application Confirmation",
            "Dear Alex Rivera, Thank you for submitting your application "
            "for Academic Project Manager. Your application id is "
            "APP-000102.",
            internal_date_ms=1730000100000,
        ),
    )
    client = FakeGmailClient(["mu1", "mu2"], {"tu": thread})
    stats = run_sync(session, client=client)

    apps = session.exec(select(Application)).all()
    assert len(apps) == 2
    roles = {a.role for a in apps}
    assert any("Academic Support Specialist" in r for r in roles)
    assert any("Academic Project Manager" in r for r in roles)
    assert all(a.company == "State University" for a in apps)
    # The thread links to the first (oldest) confirmation's app as primary,
    # and the join table records BOTH applications — Gmail merged the
    # confirmations into one thread but each app must see the mail.
    stored = session.exec(select(Thread)).one()
    assert stored.application_id is not None
    linked = session.get(Application, stored.application_id)
    assert "Academic Support Specialist" in linked.role
    join_ids = {
        r.application_id
        for r in session.exec(
            select(ThreadApplication).where(
                ThreadApplication.thread_id == stored.id
            )
        ).all()
    }
    assert join_ids == {a.id for a in apps}
    assert stats.messages_new == 2


def test_sync_rippling_position_label_links_each_application(
    session: Session,
) -> None:
    """Rippling confirmations carry the role under a "**Position:**"
    label. With several same-company applications, role extraction must
    still resolve each message to its own app — previously the label
    format yielded no role and the links were dropped."""
    org = TrackedOrg(name="Meridian Associates", domain="meridian.example")
    app_a = Application(
        company="Meridian Associates",
        role="Scientific and Technical Advisor: Biomedical Engineering",
    )
    app_b = Application(
        company="Meridian Associates",
        role="Senior Scientist / Engineer: Advanced Physical, "
        "Computational & Imaging Systems",
    )
    session.add(org)
    session.add(app_a)
    session.add(app_b)
    session.commit()

    thread = _thread(
        "tr2",
        _gmail_message(
            "mr1", "tr2",
            "Meridian Associates <no-reply@ats.rippling.com>",
            "Thank you for applying to Meridian Associates LLC",
            "Dear Alex, Thank you for applying to Meridian "
            "Associates LLC! We have received your application.\r\n\r\n"
            "**Position:** Scientific and Technical Advisor: "
            "Biomedical Engineering\r\n\r\nThank you,",
            internal_date_ms=1730000000000,
        ),
        _gmail_message(
            "mr2", "tr2",
            "Meridian Associates <no-reply@ats.rippling.com>",
            "Thank you for applying to Meridian Associates LLC",
            "Dear Alex, Thank you for applying to Meridian "
            "Associates LLC! We have received your application.\r\n\r\n"
            "**Position:** Senior Scientist / Engineer: Advanced "
            "Physical, Computational & Imaging Systems\r\n\r\nThank you,",
            internal_date_ms=1730000100000,
        ),
    )
    client = FakeGmailClient(["mr1", "mr2"], {"tr2": thread})
    run_sync(session, client=client)

    stored = session.exec(select(Thread)).one()
    join_ids = {
        r.application_id
        for r in session.exec(
            select(ThreadApplication).where(
                ThreadApplication.thread_id == stored.id
            )
        ).all()
    }
    assert join_ids == {app_a.id, app_b.id}
    # No duplicate applications were created for the confirmations.
    assert len(session.exec(select(Application)).all()) == 2


def test_sync_links_and_rejects_exact_role_among_multiple_org_apps(
    session: Session,
) -> None:
    """When an employer with 2+ active applications sends a polite rejection
    naming one specific role in the body, sync links ONLY that application and
    marks ONLY that application REJECTED."""
    org = TrackedOrg(name="State University", domain="stateu.edu")
    app_keep = Application(
        company="State University",
        role="Academic Project Manager",
        stage=ApplicationStage.APPLIED,
    )
    app_rej = Application(
        company="State University",
        role="Academic Support Specialist – Undergraduate Services",
        stage=ApplicationStage.APPLIED,
    )
    session.add(org)
    session.add(app_keep)
    session.add(app_rej)
    session.commit()
    session.refresh(app_keep)
    session.refresh(app_rej)

    rej_body = (
        "Dear Alex Rivera,\n\n"
        "After careful review and consideration of the applications received "
        "for the position of Academic Support Specialist – Undergraduate Services, "
        "Posting Number S07401P, the hiring department selected candidates whose "
        "qualifications appear to most closely match the requirements of the "
        "position. We wish you future success in fulfilling your personal and "
        "professional goals."
    )
    thread = _thread(
        "t-rej-multi",
        _gmail_message(
            "m-rej-multi",
            "t-rej-multi",
            "jobs@stateu.edu",
            "Your Application with StateU",
            rej_body,
        ),
    )
    client = FakeGmailClient(["m-rej-multi"], {"t-rej-multi": thread})
    stats = run_sync(session, client=client)

    assert stats.linked == 1
    stored = session.exec(select(Thread)).one()
    assert stored.application_id == app_rej.id

    session.refresh(app_keep)
    session.refresh(app_rej)
    assert app_keep.stage == ApplicationStage.APPLIED
    assert app_rej.stage == ApplicationStage.REJECTED


def test_manual_thread_link_applies_rejection_stage_signal(
    client, session: Session
) -> None:
    app = Application(
        company="Sample Labs",
        role="Systems Analyst",
        stage=ApplicationStage.APPLIED,
    )
    thread = Thread(
        source=MailSource.ATS,
        subject="Update on your application",
        counterpart="jobs@samplelabs.example",
        provider_thread_id="t-manual-rej",
        snippet="After careful review...",
    )
    session.add(app)
    session.add(thread)
    session.commit()
    session.refresh(app)
    session.refresh(thread)

    session.add(
        Message(
            thread_id=thread.id,
            external_id="m-manual-rej",
            direction=MessageDirection.INBOUND,
            sender="jobs@samplelabs.example",
            body_text="We wanted to inform you that the position of Systems Analyst has been filled by another candidate.",
        )
    )
    session.commit()

    resp = client.patch(
        f"/api/threads/{thread.id}", json={"application_id": app.id}
    )
    assert resp.status_code == 200
    session.refresh(app)
    assert app.stage == ApplicationStage.REJECTED
