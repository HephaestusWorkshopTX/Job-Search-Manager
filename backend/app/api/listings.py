"""Job listings API — read feed, status actions, manual poll/score."""

import json
import logging
import threading
from datetime import datetime

import httpx
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Response
from sqlalchemy.orm.exc import StaleDataError
from sqlmodel import Session, select

from app.db import get_session
from app.models import (
    Application,
    ApplicationKind,
    ApplicationStage,
    CoverLetterRestoreIn,
    CoverLetterReviewIn,
    CoverLetterReviseIn,
    JobListing,
    JobListingRead,
    JobSource,
    ListingStatus,
    ListingUpdate,
    ResumeApplyIn,
    ResumeMarkdownIn,
    ThreadApplication,
    TrackedOrg,
    UserProfile,
    utcnow,
)
from app.services.ai import llm_available
from app.services.ai.analysis import analyze_listing
from app.services.ai.embeddings import similarity_scores
from app.services.ai.coverletter import (
    MAX_DRAFT_HISTORY,
    draft_hash,
    generate_cover_letter,
    push_history,
    review_cover_letter,
    revise_cover_letter,
)
from app.services.ai.tailor import apply_tailored_resume, generate_tailored_resume
from app.services.jobsources.base import JobPosting, make_client
from app.services.jobsources.feedback import FeedbackIndex
from app.services.jobsources.fetch_page import fetch_posting_text
from app.services.jobsources.jobtext import clean_job_description, core_text
from app.services.jobsources.poller import (
    PollStats,
    poll_all,
    sync_application_score,
)
from app.services.jobsources.registry import detect_adapter
from app.services.jobsources.salary import extract_salary
from app.services.jobsources.role import parse_role_keywords
from app.services.jobsources.scoring import (
    SCORE_VERSION,
    blended_score,
    corpus_df,
)
from app.services.text import clean_title

router = APIRouter(prefix="/listings", tags=["listings"])
log = logging.getLogger(__name__)

# A "running" status older than this means the background task died
# (e.g. container restart) — allow a fresh run instead of an endless
# spinner. Same window the applications endpoint uses.
_STALE_SECONDS = 15 * 60


def _stale_running(payload: dict | None) -> bool:
    if not payload or payload.get("status") != "running":
        return False
    started = payload.get("started_at")
    try:
        age = (utcnow() - datetime.fromisoformat(str(started))).total_seconds()
    except (TypeError, ValueError):
        return True
    return age >= _STALE_SECONDS


def _embed_listings(
    session: Session, listings: list[JobListing]
) -> list[list[float]] | None:
    """Cached embedding vectors for each listing's core text.

    Reuses stored vectors when the description is unchanged — paid
    embedding APIs bill per token, so rescoring must not re-embed
    identical text. Persists fresh vectors for changed descriptions.
    Returns None when embeddings are unavailable.
    """
    from app.services.ai.embeddings import embed_texts_cached

    core_texts = [core_text(l.description) for l in listings]
    vectors, refreshed, keys = embed_texts_cached(
        core_texts,
        [l.embedding_hash for l in listings],
        [l.embedding for l in listings],
    )
    for i in refreshed:
        listing = listings[i]
        listing.embedding = json.dumps(vectors[i])
        listing.embedding_hash = keys[i]
        session.add(listing)
    return vectors

# In-memory state for the background description-enrichment job.
_enrich_state: dict = {"running": False, "done": 0, "total": 0, "errors": 0}
_enrich_lock = threading.Lock()


def _norm_key(value: str | None) -> str:
    return " ".join((value or "").lower().split())


def _tracked_app_index(
    session: Session,
) -> tuple[dict[str, int], dict[tuple[str, str], int]]:
    """Maps for duplicate detection: normalized URL → app id and
    (company, role) → app id, first application wins."""
    url_map: dict[str, int] = {}
    pair_map: dict[tuple[str, str], int] = {}
    for app in session.exec(select(Application)).all():
        if app.id is None:
            continue
        if app.url:
            url_map.setdefault(_norm_key(app.url), app.id)
        pair_map.setdefault(
            (_norm_key(app.company), _norm_key(app.role)), app.id
        )
    return url_map, pair_map


def _already_in_pipeline(
    listing: JobListing,
    url_map: dict[str, int],
    pair_map: dict[tuple[str, str], int],
) -> bool:
    """True when a different application already tracks this job — same
    posting URL or same company+title. The listing's own linked app is
    excluded so a saved listing doesn't flag itself."""
    own = listing.application_id
    candidates = (
        url_map.get(_norm_key(listing.url)),
        pair_map.get((_norm_key(listing.company), _norm_key(listing.title))),
    )
    return any(app_id is not None and app_id != own for app_id in candidates)


def _listing_read(
    listing: JobListing,
    url_map: dict[str, int],
    pair_map: dict[tuple[str, str], int],
) -> JobListingRead:
    read = JobListingRead.model_validate(listing)
    if read.description:
        read.description = clean_job_description(read.description)
    read.already_in_pipeline = _already_in_pipeline(listing, url_map, pair_map)
    return read


@router.get("", response_model=list[JobListingRead])
def list_listings(
    status: ListingStatus | None = None,
    source: str | None = None,
    q: str | None = None,
    session: Session = Depends(get_session),
) -> list[JobListing]:
    # Best match first; unscored listings sink to the bottom.
    statement = select(JobListing).order_by(
        JobListing.match_score.desc().nulls_last(),
        JobListing.last_seen_at.desc(),
    )
    if status is not None:
        statement = statement.where(JobListing.status == status)
    if source is not None:
        statement = statement.where(JobListing.source == source)
    if q:
        like = f"%{q}%"
        statement = statement.where(
            JobListing.title.ilike(like)
            | JobListing.company.ilike(like)
            | JobListing.location.ilike(like)
        )
    listings = list(session.exec(statement).all())
    url_map, pair_map = _tracked_app_index(session)
    return [_listing_read(l, url_map, pair_map) for l in listings]


@router.post("/poll")
def poll_now(session: Session = Depends(get_session)) -> dict:
    """Poll all watched orgs' career sites immediately."""
    stats: PollStats = poll_all(session)
    return stats.as_dict()


@router.post("/score")
def score_listings(
    force: bool = False, session: Session = Depends(get_session)
) -> dict:
    """(Re)compute match scores for listings with a description.

    Default rescoring is stale-only: listings scored under an older
    SCORE_VERSION (or never scored) are recomputed; current-version rows
    are skipped — paid embedding APIs bill per token, so unchanged work
    must not re-spend. `force=true` rescores everything. Embedding
    vectors are cached per description, so even a forced rescore only
    pays for new/changed text.

    Retries once on StaleDataError: a listing deleted mid-run (e.g. a
    bulk cleanup in another session) must not 500 the whole rescore.
    """
    for attempt in range(2):
        try:
            return _score_listings(session, force=force)
        except StaleDataError:
            session.rollback()
            if attempt:
                raise
            # Expunged objects are stale; detach everything and reload.
            session.expunge_all()


# Cap on inline description fetches per rescore — tracked jobs beyond
# this wait for the enrich worker rather than stalling the request.
_MAX_APP_DESCRIBE = 20


def _ensure_application_listings(session: Session) -> int:
    """Give every JOB application with a URL a backing JobListing.

    Tracked jobs flow through the same match-score pipeline as
    discovered listings: an existing listing with the same URL is
    linked, otherwise a new one is created (status=applied so it stays
    out of Discover's new feed). Descriptions are fetched best-effort
    so most app-backed listings are scorable in the same run; the
    enrich worker picks up any that fail.
    """
    apps = session.exec(
        select(Application).where(Application.kind == ApplicationKind.JOB)
    ).all()
    linked_app_ids = {
        row
        for row in session.exec(
            select(JobListing.application_id).where(
                JobListing.application_id.is_not(None)
            )
        ).all()
    }
    new_ids: list[int] = []
    relinked = 0
    for app in apps:
        if app.id in linked_app_ids or not app.url:
            continue
        listing = session.exec(
            select(JobListing).where(JobListing.url == app.url)
        ).first()
        if listing is not None:
            if listing.application_id is None:
                listing.application_id = app.id
                session.add(listing)
                sync_application_score(session, listing)
                relinked += 1
            continue
        listing = JobListing(
            source=app.source.value,
            title=clean_title(app.role),
            company=app.company,
            url=app.url,
            location=app.location,
            status=ListingStatus.APPLIED,
            application_id=app.id,
            first_seen_at=app.created_at,
            last_seen_at=utcnow(),
        )
        session.add(listing)
        session.flush()
        linked_app_ids.add(app.id)
        new_ids.append(listing.id)
    if not new_ids:
        if relinked:
            session.commit()
        return 0
    session.commit()
    for listing in session.exec(
        select(JobListing).where(JobListing.id.in_(new_ids))
    ).all()[:_MAX_APP_DESCRIBE]:
        try:
            text = fetch_posting_text(listing.url)
        except Exception:
            text = None
        if text:
            listing.description = text[:20000]
            session.add(listing)
    session.commit()
    return len(new_ids)


def _score_listings(session: Session, *, force: bool) -> dict:
    profile = session.exec(select(UserProfile)).first()
    from app.services.resume import augment_resume_text, clean_resume_text
    from app.services.resume_links import format_linked_context

    cleaned = clean_resume_text(profile.resume_text) if profile else ""
    resume_text = (
        augment_resume_text(
            cleaned,
            profile.work_authorization if profile else None,
            profile.confirmed_skills if profile else None,
            format_linked_context(profile) if profile else None,
        )
        or None
    )
    role_kw = parse_role_keywords(profile.role_domains if profile else None)
    # Tracked jobs get the same pipeline: ensure each application has a
    # backing listing before computing what needs rescoring.
    apps_linked = _ensure_application_listings(session)
    # Score everything with a description — filtered rows keep correct
    # scores so a Restore shows the right number.
    listings = session.exec(
        select(JobListing).where(JobListing.description.is_not(None))
    ).all()
    from app.services.ai.client import llm_providers

    has_embeddings = bool(llm_providers())
    stale = [
        l
        for l in listings
        if force
        or l.match_score is None
        or l.score_version != SCORE_VERSION
        # Enrich-added listings can land scored-but-unembedded; keep them
        # stale until a vector exists when an embedding provider is configured.
        or (has_embeddings and l.embedding is None)
    ]
    if not stale:
        return {
            "scored": 0,
            "total": len(listings),
            "stale": 0,
            "applications_linked": apps_linked,
            "method": "cached",
        }
    vectors = None
    try:
        vectors = _embed_listings(session, stale)
    except Exception as exc:
        log.warning("embeddings unavailable, keyword+domain only: %s", exc)
    semantic = None
    if resume_text and vectors is not None:
        try:
            from app.services.ai.embeddings import cosine, embed_texts

            ref_vec = embed_texts([resume_text[:8000]])[0]
            semantic = [round(100 * cosine(ref_vec, v), 1) for v in vectors]
        except Exception as exc:
            log.warning("resume embedding failed: %s", exc)
            semantic = None
    feedback_idx = FeedbackIndex.load(session)
    df = corpus_df([l.description for l in stale])
    scored = 0
    for i, listing in enumerate(stale):
        feedback = (
            feedback_idx.similarities(vectors[i], listing.id)
            if vectors is not None
            else {}
        )
        score, breakdown = blended_score(
            listing.description,
            resume_text,
            df,
            len(stale),
            semantic=semantic[i] if semantic is not None else None,
            role_kw=role_kw,
            missing_skills=profile.missing_skills if profile else None,
            feedback=feedback or None,
        )
        if score is not None and score != listing.match_score:
            listing.match_score = score
        listing.match_breakdown = breakdown or None
        if listing.score_version != SCORE_VERSION:
            listing.score_version = SCORE_VERSION
        session.add(listing)
        sync_application_score(session, listing)
        scored += 1
    session.commit()
    return {
        "scored": scored,
        "total": len(listings),
        "stale": len(stale),
        "applications_linked": apps_linked,
        "method": "blend" if semantic is not None else "blend-keyword",
    }


@router.post("/enrich")
def enrich_listings() -> dict:
    """Fetch descriptions + scores for listings missing them, in background."""
    with _enrich_lock:
        if _enrich_state["running"]:
            return {"started": False, "reason": "already running", **_enrich_state}
        _enrich_state.update(running=True, done=0, total=0, errors=0)
    threading.Thread(target=_enrich_worker, daemon=True).start()
    return {"started": True}


@router.get("/enrich/status")
def enrich_status() -> dict:
    return dict(_enrich_state)


def _describe_listing(
    listing: JobListing, orgs: dict[int, TrackedOrg], client: httpx.Client
) -> str | None:
    """Prefer the source adapter's structured describe; fall back to page fetch."""
    org = orgs.get(listing.tracked_org_id) if listing.tracked_org_id else None
    careers_url = getattr(org, "careers_url", None)
    if careers_url and listing.external_id:
        adapter = detect_adapter(careers_url)
        describe = getattr(adapter, "describe", None)
        if describe is not None:
            posting = JobPosting(
                external_id=listing.external_id,
                title=listing.title,
                url=listing.url,
            )
            try:
                text = describe(careers_url, posting, client=client)
                if text:
                    return text
            except Exception:
                pass  # fall through to generic page fetch
    return fetch_posting_text(listing.url)


def _enrich_worker() -> None:
    from app.db import engine

    try:
        with Session(engine) as session:
            profile = session.exec(select(UserProfile)).first()
            from app.services.resume import augment_resume_text, clean_resume_text
            from app.services.resume_links import format_linked_context

            _cleaned = clean_resume_text(profile.resume_text) if profile else ""
            resume_text = (
                augment_resume_text(
                    _cleaned,
                    profile.work_authorization if profile else None,
                    profile.confirmed_skills if profile else None,
                    format_linked_context(profile) if profile else None,
                )
                or None
            )
            role_kw = parse_role_keywords(
                profile.role_domains if profile else None
            )
            missing_skills = profile.missing_skills if profile else None
            orgs = {o.id: o for o in session.exec(select(TrackedOrg)).all()}
            listings = session.exec(
                select(JobListing).where(
                    JobListing.description.is_(None),
                    JobListing.url.is_not(None),
                    JobListing.status != ListingStatus.FILTERED,
                )
            ).all()
            _enrich_state["total"] = len(listings)
            all_descriptions = session.exec(
                select(JobListing.description)
            ).all()
            df = corpus_df(list(all_descriptions))
            n_docs = len(all_descriptions)
            client = make_client()
            try:
                for listing in listings:
                    try:
                        text = _describe_listing(listing, orgs, client)
                        if text:
                            listing.description = clean_job_description(text)[:20000]
                            if listing.salary_min is None:
                                sal = extract_salary(text)
                                if sal is not None:
                                    listing.salary_min = sal.min
                                    listing.salary_max = sal.max
                                    listing.salary_text = sal.text
                        if text and resume_text:
                            score, breakdown = blended_score(
                                text, resume_text, df, n_docs, role_kw=role_kw,
                                missing_skills=missing_skills,
                            )
                            if score is not None:
                                listing.match_score = score
                            listing.match_breakdown = breakdown or None
                            sync_application_score(session, listing)
                        listing.score_version = SCORE_VERSION
                        session.add(listing)
                    except Exception:
                        _enrich_state["errors"] += 1
                    _enrich_state["done"] += 1
                    if _enrich_state["done"] % 10 == 0:
                        session.commit()
            finally:
                client.close()
            # Upgrade keyword scores to embedding similarity where possible.
            if resume_text:
                described = [l for l in listings if l.description]
                try:
                    semantic = _semantic_scores(session, described, resume_text)
                except Exception as exc:
                    log.warning("enrich semantic upgrade failed: %s", exc)
                    semantic = None
                if semantic is not None:
                    for listing, sem in zip(described, semantic):
                        score, breakdown = blended_score(
                            listing.description,
                            resume_text,
                            df,
                            n_docs,
                            semantic=sem,
                            role_kw=role_kw,
                            missing_skills=missing_skills,
                        )
                        if score is not None:
                            listing.match_score = score
                        listing.match_breakdown = breakdown or None
                        listing.score_version = SCORE_VERSION
                        session.add(listing)
                        sync_application_score(session, listing)
            session.commit()
    finally:
        with _enrich_lock:
            _enrich_state["running"] = False


@router.get("/{listing_id}", response_model=JobListingRead)
def get_listing(
    listing_id: int, session: Session = Depends(get_session)
) -> JobListingRead:
    listing = session.get(JobListing, listing_id)
    if listing is None:
        raise HTTPException(status_code=404, detail="Listing not found")
    url_map, pair_map = _tracked_app_index(session)
    return _listing_read(listing, url_map, pair_map)


@router.patch("/{listing_id}", response_model=JobListingRead)
def update_listing(
    listing_id: int,
    payload: ListingUpdate,
    session: Session = Depends(get_session),
) -> JobListing:
    """Hand-edit a listing's title/company/url/location — scraped values
    are occasionally wrong or truncated and can't be fixed at the source."""
    listing = session.get(JobListing, listing_id)
    if listing is None:
        raise HTTPException(status_code=404, detail="Listing not found")
    changes = {
        k: (v.strip() if isinstance(v, str) else v)
        for k, v in payload.model_dump(exclude_unset=True).items()
    }
    if "url" in changes and not changes["url"]:
        raise HTTPException(status_code=422, detail="url cannot be blank")
    if "url" in changes:
        clash = session.exec(
            select(JobListing).where(
                JobListing.url == changes["url"],
                JobListing.id != listing_id,
            )
        ).first()
        if clash is not None:
            raise HTTPException(
                status_code=409, detail="another listing already uses this URL"
            )
    for field, value in changes.items():
        setattr(listing, field, value)
    session.add(listing)
    session.commit()
    session.refresh(listing)
    return listing


@router.post("/{listing_id}/analyze", response_model=JobListingRead)
def analyze_listing_match(
    listing_id: int,
    background_tasks: BackgroundTasks,
    force: bool = False,
    session: Session = Depends(get_session),
) -> JobListing:
    """Kick off requirements-vs-resume analysis for this listing.

    Same background + poll protocol as application match analysis:
    returns immediately with match_analysis.status="running"; the UI
    refetches the listing until status settles.
    """
    listing = session.get(JobListing, listing_id)
    if listing is None:
        raise HTTPException(status_code=404, detail="Listing not found")
    if not llm_available():
        raise HTTPException(status_code=503, detail="no LLM provider configured")
    existing = listing.match_analysis or {}
    if existing.get("status") == "running" and not _stale_running(existing) and not force:
        return listing
    listing.match_analysis = {"status": "running", "started_at": utcnow().isoformat()}
    session.add(listing)
    session.commit()
    session.refresh(listing)
    background_tasks.add_task(analyze_listing, listing_id)
    return listing


@router.post("/{listing_id}/resume", response_model=JobListingRead)
def tailor_listing_resume(
    listing_id: int,
    background_tasks: BackgroundTasks,
    force: bool = False,
    session: Session = Depends(get_session),
) -> JobListing:
    """Phase 1: propose tailored-resume changes for user review.

    Runs match analysis first if needed, then asks the LLM for a list of
    surgical changes targeting partial/missing requirements. The result
    lands as tailored_resume.status="review" — nothing is written to a
    resume until the user approves changes via /resume/apply.
    """
    listing = session.get(JobListing, listing_id)
    if listing is None:
        raise HTTPException(status_code=404, detail="Listing not found")
    if not llm_available():
        raise HTTPException(status_code=503, detail="no LLM provider configured")
    existing = listing.tailored_resume or {}
    if existing.get("status") == "running" and not _stale_running(existing) and not force:
        return listing
    listing.tailored_resume = {"status": "running", "started_at": utcnow().isoformat()}
    session.add(listing)
    session.commit()
    session.refresh(listing)
    background_tasks.add_task(generate_tailored_resume, listing_id)
    return listing


@router.post("/{listing_id}/resume/apply", response_model=JobListingRead)
def apply_listing_resume(
    listing_id: int,
    payload: ResumeApplyIn,
    background_tasks: BackgroundTasks,
    session: Session = Depends(get_session),
) -> JobListing:
    """Phase 2: apply the user-approved (possibly edited) change list.

    The client sends the full change objects — approved subset with any
    hand edits — which become the writer's only instructions.
    """
    listing = session.get(JobListing, listing_id)
    if listing is None:
        raise HTTPException(status_code=404, detail="Listing not found")
    if not llm_available():
        raise HTTPException(status_code=503, detail="no LLM provider configured")
    existing = listing.tailored_resume or {}
    if existing.get("status") == "running" and not _stale_running(existing):
        return listing
    listing.tailored_resume = {"status": "running", "started_at": utcnow().isoformat()}
    session.add(listing)
    session.commit()
    session.refresh(listing)
    background_tasks.add_task(
        apply_tailored_resume, listing_id, payload.changes, payload.structural
    )
    return listing


@router.put("/{listing_id}/resume", response_model=JobListingRead)
def update_listing_resume(
    listing_id: int,
    payload: ResumeMarkdownIn,
    session: Session = Depends(get_session),
) -> JobListing:
    """Persist hand edits to a generated tailored resume.

    Generated markdown is editable in-app; saving writes it back onto
    listing.tailored_resume so the PDF/markdown exports reflect edits.
    """
    listing = session.get(JobListing, listing_id)
    if listing is None:
        raise HTTPException(status_code=404, detail="Listing not found")
    tailored = dict(listing.tailored_resume or {})
    if tailored.get("status") != "done":
        raise HTTPException(status_code=409, detail="no tailored resume to edit")
    tailored["markdown"] = payload.markdown
    tailored["edited_at"] = utcnow().isoformat()
    listing.tailored_resume = tailored
    session.add(listing)
    session.commit()
    session.refresh(listing)
    return listing


@router.post("/{listing_id}/cover-letter", response_model=JobListingRead)
def generate_listing_cover_letter(
    listing_id: int,
    background_tasks: BackgroundTasks,
    force: bool = False,
    session: Session = Depends(get_session),
) -> JobListing:
    """Kick off cover-letter generation for this listing.

    Same background + poll protocol as match analysis and resume
    tailoring: returns immediately with cover_letter.status="running";
    the UI refetches the listing until status settles.
    """
    listing = session.get(JobListing, listing_id)
    if listing is None:
        raise HTTPException(status_code=404, detail="Listing not found")
    if not llm_available():
        raise HTTPException(status_code=503, detail="no LLM provider configured")
    existing = dict(listing.cover_letter or {})
    if existing.get("status") == "running" and not _stale_running(existing) and not force:
        return listing
    history = (
        push_history(
            existing,
            source="edited" if existing.get("edited_at") else "revised" if existing.get("revised_at") else "generated",
            notes=str(existing.get("revision_notes") or ""),
        )
        if existing.get("status") == "done" and existing.get("markdown")
        else [
            item
            for item in (existing.get("history") or [])
            if isinstance(item, dict)
        ][:MAX_DRAFT_HISTORY]
    )
    listing.cover_letter = {
        "status": "running",
        "started_at": utcnow().isoformat(),
        "history": history,
    }
    session.add(listing)
    session.commit()
    session.refresh(listing)
    background_tasks.add_task(generate_cover_letter, listing_id)
    return listing


@router.put("/{listing_id}/cover-letter", response_model=JobListingRead)
def update_listing_cover_letter(
    listing_id: int,
    payload: ResumeMarkdownIn,
    session: Session = Depends(get_session),
) -> JobListing:
    """Persist hand edits to a generated cover letter, keeping up to 3 prior
    draft snapshots in `history`."""
    listing = session.get(JobListing, listing_id)
    if listing is None:
        raise HTTPException(status_code=404, detail="Listing not found")
    letter = dict(listing.cover_letter or {})
    if letter.get("status") != "done":
        raise HTTPException(status_code=409, detail="no cover letter to edit")
    prev_text = (letter.get("markdown") or "").strip()
    if prev_text and prev_text != payload.markdown.strip():
        history = push_history(
            letter,
            source="edited" if letter.get("edited_at") else "revised" if letter.get("revised_at") else "generated",
            notes=str(letter.get("revision_notes") or ""),
        )
        letter["history"] = history
        if history:
            letter["previous_markdown"] = history[0]["markdown"]
    letter["markdown"] = payload.markdown
    letter["draft_hash"] = draft_hash(payload.markdown)
    letter["word_count"] = len(payload.markdown.split())
    letter["edited_at"] = utcnow().isoformat()
    listing.cover_letter = letter
    session.add(listing)
    session.commit()
    session.refresh(listing)
    return listing


@router.post("/{listing_id}/cover-letter/restore", response_model=JobListingRead)
def restore_listing_cover_letter(
    listing_id: int,
    payload: CoverLetterRestoreIn,
    session: Session = Depends(get_session),
) -> JobListing:
    """Restore one of the stored recent drafts by `draft_id`, archiving the
    current draft into the 3-slot history first."""
    listing = session.get(JobListing, listing_id)
    if listing is None:
        raise HTTPException(status_code=404, detail="Listing not found")
    letter = dict(listing.cover_letter or {})
    history = [
        item for item in (letter.get("history") or []) if isinstance(item, dict)
    ]
    target = next((h for h in history if h.get("id") == payload.draft_id), None)
    if target is None or not target.get("markdown"):
        raise HTTPException(status_code=404, detail="draft snapshot not found")
    restored_text = str(target["markdown"])
    updated_history = push_history(
        letter,
        source="edited" if letter.get("edited_at") else "revised" if letter.get("revised_at") else "generated",
        notes=str(letter.get("revision_notes") or ""),
    )
    letter["status"] = "done"
    letter["markdown"] = restored_text
    letter["draft_hash"] = draft_hash(restored_text)
    letter["word_count"] = len(restored_text.split())
    letter["edited_at"] = utcnow().isoformat()
    letter["history"] = updated_history
    if updated_history:
        letter["previous_markdown"] = updated_history[0]["markdown"]
    listing.cover_letter = letter
    session.add(listing)
    session.commit()
    session.refresh(listing)
    return listing


@router.post("/{listing_id}/cover-letter/review", response_model=JobListingRead)
def review_listing_cover_letter(
    listing_id: int,
    background_tasks: BackgroundTasks,
    payload: CoverLetterReviewIn | None = None,
    force: bool = False,
    session: Session = Depends(get_session),
) -> JobListing:
    """Analyze the current (possibly hand-edited) cover letter draft against
    the job posting, resume, and uploaded style references — non-destructive."""
    listing = session.get(JobListing, listing_id)
    if listing is None:
        raise HTTPException(status_code=404, detail="Listing not found")
    if not llm_available():
        raise HTTPException(status_code=503, detail="no LLM provider configured")
    letter = dict(listing.cover_letter or {})
    incoming = (payload.markdown if payload and payload.markdown is not None else None)
    if incoming is not None and incoming.strip():
        prev_text = (letter.get("markdown") or "").strip()
        if prev_text and prev_text != incoming.strip():
            history = push_history(
                letter,
                source="edited" if letter.get("edited_at") else "revised" if letter.get("revised_at") else "generated",
                notes=str(letter.get("revision_notes") or ""),
            )
            letter["history"] = history
            if history:
                letter["previous_markdown"] = history[0]["markdown"]
        letter["status"] = "done"
        letter["markdown"] = incoming
        letter["draft_hash"] = draft_hash(incoming)
        letter["word_count"] = len(incoming.split())
        letter["edited_at"] = utcnow().isoformat()
    if letter.get("status") != "done" or not (letter.get("markdown") or "").strip():
        raise HTTPException(status_code=409, detail="no cover letter to analyze")
    existing_review = letter.get("review") or {}
    if (
        existing_review.get("status") == "running"
        and not _stale_running(existing_review)
        and not force
    ):
        return listing
    letter["review"] = {"status": "running", "started_at": utcnow().isoformat()}
    listing.cover_letter = letter
    session.add(listing)
    session.commit()
    session.refresh(listing)
    background_tasks.add_task(review_cover_letter, listing_id)
    return listing


@router.post("/{listing_id}/cover-letter/revise", response_model=JobListingRead)
def revise_listing_cover_letter(
    listing_id: int,
    payload: CoverLetterReviseIn,
    background_tasks: BackgroundTasks,
    force: bool = False,
    session: Session = Depends(get_session),
) -> JobListing:
    """Revise the current cover letter draft using optional user notes and/or
    the latest review feedback, preserving the prior draft for diff & revert."""
    listing = session.get(JobListing, listing_id)
    if listing is None:
        raise HTTPException(status_code=404, detail="Listing not found")
    if not llm_available():
        raise HTTPException(status_code=503, detail="no LLM provider configured")
    letter = dict(listing.cover_letter or {})
    if payload.markdown is not None and payload.markdown.strip():
        prev_text = (letter.get("markdown") or "").strip()
        if prev_text and prev_text != payload.markdown.strip():
            history = push_history(
                letter,
                source="edited" if letter.get("edited_at") else "revised" if letter.get("revised_at") else "generated",
                notes=str(letter.get("revision_notes") or ""),
            )
            letter["history"] = history
            if history:
                letter["previous_markdown"] = history[0]["markdown"]
        letter["status"] = "done"
        letter["markdown"] = payload.markdown
        letter["draft_hash"] = draft_hash(payload.markdown)
        letter["word_count"] = len(payload.markdown.split())
        letter["edited_at"] = utcnow().isoformat()
    if letter.get("status") != "done" or not (letter.get("markdown") or "").strip():
        raise HTTPException(status_code=409, detail="no cover letter to revise")
    existing_rev = letter.get("revising") or {}
    if (
        existing_rev.get("status") == "running"
        and not _stale_running(existing_rev)
        and not force
    ):
        return listing
    letter["revising"] = {
        "status": "running",
        "started_at": utcnow().isoformat(),
        "instructions": payload.instructions.strip(),
    }
    listing.cover_letter = letter
    session.add(listing)
    session.commit()
    session.refresh(listing)
    background_tasks.add_task(
        revise_cover_letter,
        listing_id,
        payload.instructions,
        payload.use_review,
    )
    return listing


def _resume_target_pages(profile: UserProfile | None) -> int | None:
    from app.services.ai.tailor import DEFAULT_RESUME_LENGTH
    from app.services.resume_pdf import parse_target_pages

    limit = (profile.resume_length_limit if profile else None) or DEFAULT_RESUME_LENGTH
    return parse_target_pages(limit)


def _export_resume_markdown(markdown_text: str, profile: UserProfile | None) -> str:
    """Restore any dropped source contact/link lines before export so
    already-generated and newly-generated tailored resumes both keep the
    profile's full contact header."""
    raw = (profile.resume_text if profile else "") or ""
    if not raw.strip():
        return markdown_text
    from app.services.ai.tailor import _ensure_contact_info

    return _ensure_contact_info(markdown_text, raw)


@router.get("/{listing_id}/resume.pdf")
def listing_resume_pdf(
    listing_id: int, session: Session = Depends(get_session)
) -> Response:
    """Render the stored tailored-resume Markdown to PDF on demand.

    When a .docx master template exists and LibreOffice is installed,
    renders the tailored .docx first and converts THAT exact .docx to
    PDF so both exports share identical fonts, columns, spacing, and
    page fit. Falls back to the fpdf2 renderer only when no .docx master
    exists or LibreOffice is absent.
    """
    listing = session.get(JobListing, listing_id)
    if listing is None:
        raise HTTPException(status_code=404, detail="Listing not found")
    tailored = listing.tailored_resume or {}
    markdown_text = tailored.get("markdown")
    if tailored.get("status") != "done" or not markdown_text:
        raise HTTPException(status_code=409, detail="no tailored resume yet")
    from app.services import resume_docx, resume_pdf, resume_style

    profile = session.exec(select(UserProfile)).first()
    markdown_text = _export_resume_markdown(markdown_text, profile)
    template = resume_docx.template_path(profile)
    pdf_bytes: bytes | None = None
    if template is not None and template.suffix.lower() == ".docx":
        target_pages = _resume_target_pages(profile)
        try:
            _docx_bytes, pdf_bytes = resume_pdf.render_tailored_bundle(
                markdown_text, template, target_pages=target_pages
            )
        except Exception as exc:
            log.exception(
                "DOCX→PDF conversion failed for listing %s", listing_id
            )
            raise HTTPException(
                status_code=500, detail=f"pdf export failed: {exc}"
            ) from exc
        if pdf_bytes is None:
            log.warning(
                "LibreOffice unavailable — falling back to fpdf2 renderer "
                "for listing %s",
                listing_id,
            )
            pdf_bytes = resume_pdf.markdown_to_pdf(
                markdown_text, resume_style.ruleset_for(template)
            )
    else:
        pdf_bytes = resume_pdf.markdown_to_pdf(markdown_text, None)

    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": 'inline; filename="tailored-resume.pdf"'},
    )


@router.get("/{listing_id}/resume.docx")
def listing_resume_docx(
    listing_id: int, session: Session = Depends(get_session)
) -> Response:
    """Render the stored tailored-resume Markdown to .docx, styled by
    the uploaded master resume. Requires the master resume to be .docx —
    pdf/txt/md uploads can't donate formatting."""
    listing = session.get(JobListing, listing_id)
    if listing is None:
        raise HTTPException(status_code=404, detail="Listing not found")
    tailored = listing.tailored_resume or {}
    markdown_text = tailored.get("markdown")
    if tailored.get("status") != "done" or not markdown_text:
        raise HTTPException(status_code=409, detail="no tailored resume yet")

    from app.services import resume_docx, resume_pdf

    profile = session.exec(select(UserProfile)).first()
    markdown_text = _export_resume_markdown(markdown_text, profile)
    template = resume_docx.template_path(profile)
    if template is None:
        raise HTTPException(
            status_code=409,
            detail=(
                "Formatted .docx export requires a .docx master resume — "
                "upload one on the Profile page"
            ),
        )
    try:
        target_pages = _resume_target_pages(profile)
        data, _pdf = resume_pdf.render_tailored_bundle(
            markdown_text, template, target_pages=target_pages
        )
    except Exception as exc:
        raise HTTPException(
            status_code=500, detail=f"docx export failed: {exc}"
        ) from exc

    return Response(
        content=data,
        media_type=resume_docx.DOCX_MIME,
        headers={
            "Content-Disposition": 'inline; filename="tailored-resume.docx"'
        },
    )


@router.get("/{listing_id}/cover-letter.pdf")
def listing_cover_letter_pdf(
    listing_id: int, session: Session = Depends(get_session)
) -> Response:
    """Render the stored cover letter to PDF on demand — uses the master
    resume letterhead (.docx → LibreOffice PDF) when available."""
    listing = session.get(JobListing, listing_id)
    if listing is None:
        raise HTTPException(status_code=404, detail="Listing not found")
    letter = listing.cover_letter or {}
    markdown_text = letter.get("markdown")
    if letter.get("status") != "done" or not markdown_text:
        raise HTTPException(status_code=409, detail="no cover letter yet")

    from app.services import cover_letter_docx, resume_docx, resume_pdf

    profile = session.exec(select(UserProfile)).first()
    template = resume_docx.template_path(profile)
    source_resume = (profile.resume_text if profile else "") or ""
    pdf_bytes: bytes | None = None
    if template is not None and template.suffix.lower() == ".docx":
        try:
            _docx, pdf_bytes = cover_letter_docx.render_cover_letter_bundle(
                markdown_text, template, source_resume_text=source_resume, target_pages=1
            )
        except Exception as exc:
            log.exception("Cover letter PDF conversion failed for listing %s", listing_id)
            raise HTTPException(
                status_code=500, detail=f"cover letter pdf export failed: {exc}"
            ) from exc
    if pdf_bytes is None:
        pdf_bytes = resume_pdf.markdown_to_pdf(markdown_text, None)

    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": 'inline; filename="cover-letter.pdf"'},
    )


@router.get("/{listing_id}/cover-letter.docx")
def listing_cover_letter_docx(
    listing_id: int, session: Session = Depends(get_session)
) -> Response:
    """Render the stored cover letter to .docx styled with the master
    resume's matching letterhead."""
    listing = session.get(JobListing, listing_id)
    if listing is None:
        raise HTTPException(status_code=404, detail="Listing not found")
    letter = listing.cover_letter or {}
    markdown_text = letter.get("markdown")
    if letter.get("status") != "done" or not markdown_text:
        raise HTTPException(status_code=409, detail="no cover letter yet")

    from app.services import cover_letter_docx, resume_docx

    profile = session.exec(select(UserProfile)).first()
    template = resume_docx.template_path(profile)
    if template is None:
        raise HTTPException(
            status_code=409,
            detail=(
                "Formatted .docx export requires a .docx master resume — "
                "upload one on the Profile page"
            ),
        )
    source_resume = (profile.resume_text if profile else "") or ""
    try:
        data, _pdf = cover_letter_docx.render_cover_letter_bundle(
            markdown_text, template, source_resume_text=source_resume, target_pages=1
        )
    except Exception as exc:
        raise HTTPException(
            status_code=500, detail=f"cover letter docx export failed: {exc}"
        ) from exc

    return Response(
        content=data,
        media_type=resume_docx.DOCX_MIME,
        headers={
            "Content-Disposition": 'inline; filename="cover-letter.docx"'
        },
    )


@router.post("/{listing_id}/save", response_model=Application, status_code=201)
def save_listing(
    listing_id: int, session: Session = Depends(get_session)
) -> Application:
    """Save a discovered listing into the Tracked pipeline."""
    listing = session.get(JobListing, listing_id)
    if listing is None:
        raise HTTPException(status_code=404, detail="Listing not found")
    if listing.application_id is not None:
        existing = session.get(Application, listing.application_id)
        if existing is not None:
            if listing.status == ListingStatus.NEW:
                listing.status = ListingStatus.SAVED
                listing.last_seen_at = utcnow()
                session.add(listing)
                session.commit()
            return existing
    # The same job can arrive as a second listing (different board, reposted
    # URL) — refuse to create a duplicate pipeline entry.
    url_map, pair_map = _tracked_app_index(session)
    if _already_in_pipeline(listing, url_map, pair_map):
        raise HTTPException(
            status_code=409,
            detail="this job is already in the pipeline",
        )
    application = Application(
        company=listing.company,
        role=listing.title,
        source=JobSource.DIRECT,
        kind=ApplicationKind.JOB,
        stage=ApplicationStage.SAVED,
        url=listing.url,
        location=listing.location,
        match_score=listing.match_score,
    )
    session.add(application)
    session.flush()
    listing.application_id = application.id
    listing.status = ListingStatus.SAVED
    listing.last_seen_at = utcnow()
    session.add(listing)
    session.commit()
    session.refresh(application)
    return application


@router.post("/{listing_id}/unsave", response_model=JobListingRead)
def unsave_listing(
    listing_id: int, session: Session = Depends(get_session)
) -> JobListing:
    """Remove a saved listing from the pipeline.

    Only allowed while the linked application is still at stage ``saved`` —
    once it has progressed (applied, interviewing, …) the pipeline entry is
    real history and must be managed from the Tracked board instead. The
    listing returns to the new pile.
    """
    listing = session.get(JobListing, listing_id)
    if listing is None:
        raise HTTPException(status_code=404, detail="Listing not found")
    if listing.status != ListingStatus.SAVED or listing.application_id is None:
        raise HTTPException(status_code=409, detail="listing is not in the pipeline")
    application = session.get(Application, listing.application_id)
    if application is not None and application.stage != ApplicationStage.SAVED:
        raise HTTPException(
            status_code=409,
            detail="application has progressed — manage it from the pipeline",
        )
    if application is not None:
        for link in session.exec(
            select(ThreadApplication).where(
                ThreadApplication.application_id == application.id
            )
        ).all():
            session.delete(link)
        session.delete(application)
    listing.application_id = None
    listing.status = ListingStatus.NEW
    listing.last_seen_at = utcnow()
    session.add(listing)
    session.commit()
    session.refresh(listing)
    return listing


@router.post("/{listing_id}/restore", response_model=JobListingRead)
def restore_listing(
    listing_id: int, session: Session = Depends(get_session)
) -> JobListing:
    """Return a filtered/dismissed listing to the new pile."""
    listing = session.get(JobListing, listing_id)
    if listing is None:
        raise HTTPException(status_code=404, detail="Listing not found")
    if listing.status in (ListingStatus.FILTERED, ListingStatus.DISMISSED):
        listing.status = ListingStatus.NEW
        listing.last_seen_at = utcnow()
        session.add(listing)
        session.commit()
        session.refresh(listing)
    return listing


@router.post("/{listing_id}/dismiss", response_model=JobListingRead)
def dismiss_listing(
    listing_id: int, session: Session = Depends(get_session)
) -> JobListing:
    listing = session.get(JobListing, listing_id)
    if listing is None:
        raise HTTPException(status_code=404, detail="Listing not found")
    listing.status = ListingStatus.DISMISSED
    listing.last_seen_at = utcnow()
    session.add(listing)
    session.commit()
    session.refresh(listing)
    return listing
