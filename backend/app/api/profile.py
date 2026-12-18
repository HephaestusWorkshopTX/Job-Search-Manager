"""User profile — job-search targeting criteria tied to the Gmail account."""

import os
import re
from pathlib import Path

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    HTTPException,
    Response,
    UploadFile,
)
from sqlmodel import Session, select

from app.db import DATA_DIR, engine, get_session
from app.models import (
    JobListing,
    ListingStatus,
    LLMProviderEntry,
    LLMSettingsRead,
    LLMSettingsUpdate,
    MissingSkillIn,
    NormalizeIn,
    ProfileRead,
    ProfileUpdate,
    ResumeLinkAddIn,
    ResumeLinkRefreshIn,
    ResumeLinkUpdateIn,
    ResumeMarkdownIn,
    ResumeRead,
    StyleRuleIn,
    UserProfile,
    utcnow,
)
from app.services import resume_links as link_svc
from app.services.ai.analysis import restamp_fit_scores
from app.services.gmail import tokens
from app.services.jobsources.role import is_excluded_title, parse_excluded_keywords
from app.services.resume import extract_resume_text

router = APIRouter(prefix="/profile", tags=["profile"])

_RESUME_DIR = DATA_DIR / "resumes"
_MAX_RESUME_BYTES = 10 * 1024 * 1024
_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9._-]+")
_BACKUP_NAME = "resume-backup.docx"
_ORIGINAL_NAME = "resume-original.docx"


def _backup_path() -> Path:
    return _RESUME_DIR / _BACKUP_NAME


def _original_path() -> Path:
    return _RESUME_DIR / _ORIGINAL_NAME


def _backup_master(template: Path) -> None:
    """Rolling backup of the master .docx before any destructive
    overwrite (upload/normalize/regenerate) — the previous file stays
    restorable via /resume/restore."""
    try:
        _backup_path().write_bytes(template.read_bytes())
    except OSError:
        pass


def _profile_or_404(session: Session) -> UserProfile:
    profile = session.exec(select(UserProfile).order_by(UserProfile.id)).first()
    if profile is None:
        raise HTTPException(status_code=404, detail="No profile yet")
    return profile


def _profile_for_write(session: Session) -> UserProfile:
    gmail_email = tokens.account_email()
    profile = session.exec(select(UserProfile).order_by(UserProfile.id)).first()
    if profile is not None:
        if gmail_email and profile.email == "local":
            other = session.exec(
                select(UserProfile).where(UserProfile.email == gmail_email)
            ).first()
            if other is None:
                profile.email = gmail_email
                session.add(profile)
                session.flush()
        return profile
    profile = UserProfile(email=gmail_email or "local")
    session.add(profile)
    session.flush()
    return profile


@router.get("", response_model=ProfileRead | None)
def get_profile(session: Session = Depends(get_session)) -> UserProfile | None:
    return session.exec(select(UserProfile).order_by(UserProfile.id)).first()


@router.put("", response_model=ProfileRead)
def upsert_profile(
    payload: ProfileUpdate, session: Session = Depends(get_session)
) -> UserProfile:
    explicit_email = (payload.email or "").strip()
    gmail_email = tokens.account_email() or ""
    profile = (
        session.exec(select(UserProfile).where(UserProfile.email == explicit_email)).first()
        if explicit_email
        else session.exec(select(UserProfile).order_by(UserProfile.id)).first()
    )
    if profile is None:
        profile = UserProfile(email=explicit_email or gmail_email or "local")
        session.add(profile)
    elif explicit_email:
        profile.email = explicit_email
    elif gmail_email and profile.email == "local":
        profile.email = gmail_email
    data = payload.model_dump(exclude_unset=True, exclude={"email"})
    for field, value in data.items():
        setattr(profile, field, value)
    if "excluded_keywords" in data:
        excluded_kw = parse_excluded_keywords(profile.excluded_keywords)
        if excluded_kw:
            new_listings = session.exec(
                select(JobListing).where(JobListing.status == ListingStatus.NEW)
            ).all()
            for listing in new_listings:
                if is_excluded_title(listing.title, excluded_kw):
                    listing.status = ListingStatus.FILTERED
                    session.add(listing)
    if (
        "missing_skills" in data
        or "confirmed_skills" in data
        or "work_authorization" in data
        or "resume_text" in data
    ):
        _mark_scores_stale(session)
    profile.updated_at = utcnow()
    session.commit()
    if "missing_skills" in data or "confirmed_skills" in data:
        restamp_fit_scores(session)
    session.refresh(profile)
    return profile


def _mark_scores_stale(session: Session) -> None:
    """Missing skills change every listing's fit flags — null score_version
    so the next /score run recomputes all of them."""
    for listing in session.exec(select(JobListing)).all():
        listing.score_version = None
        session.add(listing)


@router.post("/missing-skills")
def add_missing_skill(
    payload: MissingSkillIn, session: Session = Depends(get_session)
) -> dict:
    """Confirm a skill the user lacks — saved to the profile and applied
    to all future (and stale-marked current) listing scores."""
    profile = _profile_for_write(session)
    phrase = " ".join(payload.phrase.split())
    if len(phrase) < 3:
        raise HTTPException(status_code=422, detail="phrase too short")
    skills = [str(s) for s in (profile.missing_skills or [])]
    if not any(s.strip().lower() == phrase.lower() for s in skills):
        skills.append(phrase)
        profile.missing_skills = skills
        profile.updated_at = utcnow()
        _mark_scores_stale(session)
        session.commit()
        restamp_fit_scores(session)
        session.refresh(profile)
    return {"missing_skills": profile.missing_skills or []}


@router.delete("/missing-skills")
def remove_missing_skill(
    payload: MissingSkillIn, session: Session = Depends(get_session)
) -> dict:
    profile = _profile_or_404(session)
    phrase = payload.phrase.strip().lower()
    skills = [
        s
        for s in (profile.missing_skills or [])
        if str(s).strip().lower() != phrase
    ]
    if len(skills) != len(profile.missing_skills or []):
        profile.missing_skills = skills or None
        profile.updated_at = utcnow()
        _mark_scores_stale(session)
        session.commit()
        restamp_fit_scores(session)
        session.refresh(profile)
    return {"missing_skills": profile.missing_skills or []}


@router.post("/confirmed-skills")
def add_confirmed_skill(
    payload: MissingSkillIn, session: Session = Depends(get_session)
) -> dict:
    """Confirm a qualification the user HAS that isn't resume-worthy —
    appended to the resume text the scorer and match analyst see."""
    profile = _profile_for_write(session)
    phrase = " ".join(payload.phrase.split())
    if len(phrase) < 3:
        raise HTTPException(status_code=422, detail="phrase too short")
    skills = [str(s) for s in (profile.confirmed_skills or [])]
    if not any(s.strip().lower() == phrase.lower() for s in skills):
        skills.append(phrase)
        profile.confirmed_skills = skills
        profile.updated_at = utcnow()
        _mark_scores_stale(session)
        session.commit()
        restamp_fit_scores(session)
        session.refresh(profile)
    return {"confirmed_skills": profile.confirmed_skills or []}


@router.delete("/confirmed-skills")
def remove_confirmed_skill(
    payload: MissingSkillIn, session: Session = Depends(get_session)
) -> dict:
    profile = _profile_or_404(session)
    phrase = payload.phrase.strip().lower()
    skills = [
        s
        for s in (profile.confirmed_skills or [])
        if str(s).strip().lower() != phrase
    ]
    if len(skills) != len(profile.confirmed_skills or []):
        profile.confirmed_skills = skills or None
        profile.updated_at = utcnow()
        _mark_scores_stale(session)
        session.commit()
        restamp_fit_scores(session)
        session.refresh(profile)
    return {"confirmed_skills": profile.confirmed_skills or []}


@router.post("/cover-letter-rules")
def add_cover_letter_rule(
    payload: StyleRuleIn, session: Session = Depends(get_session)
) -> dict:
    """Pin a standing cover-letter writing preference on the user's profile
    so every future cover letter generation, review, and revision honors it."""
    profile = _profile_for_write(session)
    rule = " ".join(payload.rule.split())
    if len(rule) < 3:
        raise HTTPException(status_code=422, detail="style rule too short")
    rules = [str(r) for r in (profile.cover_letter_style_rules or [])]
    if not any(r.strip().lower() == rule.lower() for r in rules):
        rules.append(rule)
        profile.cover_letter_style_rules = rules
        profile.updated_at = utcnow()
        session.commit()
        session.refresh(profile)
    return {"cover_letter_style_rules": profile.cover_letter_style_rules or []}


@router.delete("/cover-letter-rules")
def remove_cover_letter_rule(
    payload: StyleRuleIn, session: Session = Depends(get_session)
) -> dict:
    profile = _profile_or_404(session)
    target = payload.rule.strip().lower()
    rules = [
        r
        for r in (profile.cover_letter_style_rules or [])
        if str(r).strip().lower() != target
    ]
    if len(rules) != len(profile.cover_letter_style_rules or []):
        profile.cover_letter_style_rules = rules or None
        profile.updated_at = utcnow()
        session.commit()
        session.refresh(profile)
    return {"cover_letter_style_rules": profile.cover_letter_style_rules or []}


def _fetch_links_worker(
    target_urls: list[str] | None = None, *, reset_summary: bool = False
) -> None:
    """Background worker: fetch enabled resume links and store extracted context."""
    target_keys = (
        {link_svc._url_key(u) for u in target_urls if u}
        if target_urls is not None
        else None
    )
    with Session(engine) as session:
        profile = session.exec(select(UserProfile).order_by(UserProfile.id)).first()
        if profile is None or not profile.resume_links:
            return
        items = [dict(x) for x in profile.resume_links if isinstance(x, dict)]
        to_fetch: list[tuple[int, dict]] = []
        for idx, item in enumerate(items):
            url = str(item.get("url") or "")
            if not url:
                continue
            if target_keys is not None:
                if link_svc._url_key(url) not in target_keys:
                    continue
            elif not item.get("enabled", True):
                continue
            elif item.get("status") == "skipped":
                continue
            if reset_summary:
                item["user_edited"] = False
            to_fetch.append((idx, dict(item)))

    if not to_fetch:
        return

    # Fetch outside the DB session so SQLite isn't locked during network I/O.
    fetched_by_key: dict[str, dict] = {}
    for _, item in to_fetch:
        result = link_svc.fetch_link_entry(item)
        fetched_by_key[link_svc._url_key(str(result.get("url") or ""))] = result

    with Session(engine) as session:
        profile = session.exec(select(UserProfile).order_by(UserProfile.id)).first()
        if profile is None or not profile.resume_links:
            return
        updated: list[dict] = []
        context_changed = False
        for existing in profile.resume_links:
            if not isinstance(existing, dict):
                continue
            key = link_svc._url_key(str(existing.get("url") or ""))
            if key in fetched_by_key:
                new_item = fetched_by_key[key]
                # Preserve any toggle/edit made while the fetch was in flight.
                new_item["enabled"] = existing.get("enabled", True)
                if existing.get("user_edited") and not reset_summary:
                    new_item["summary"] = existing.get("summary", "")
                    new_item["user_edited"] = True
                if str(new_item.get("summary") or "") != str(existing.get("summary") or ""):
                    context_changed = True
                updated.append(new_item)
            else:
                updated.append(dict(existing))
        profile.resume_links = updated
        profile.updated_at = utcnow()
        session.add(profile)
        if context_changed:
            _mark_scores_stale(session)
        session.commit()


def _extract_and_queue_links(
    profile: UserProfile,
    filename: str | None,
    data: bytes | None,
    text: str | None,
    background_tasks: BackgroundTasks,
    *,
    force_refresh: bool = False,
) -> list[str]:
    """Extract links from resume + profile URLs, merge into profile.resume_links,
    auto-fill empty linkedin_url/portfolio_url, and queue background fetch."""
    extracted = link_svc.extract_resume_links(filename, data, text)
    extra: list[tuple[str, str]] = []
    if profile.portfolio_url:
        extra.append((profile.portfolio_url, "Portfolio"))
    if profile.linkedin_url:
        extra.append((profile.linkedin_url, "LinkedIn"))

    merged = link_svc.merge_resume_links(profile.resume_links, extracted, extra_urls=extra)
    link_svc.populate_profile_urls(profile, merged)

    pending_urls: list[str] = []
    for item in merged:
        if not item.get("enabled", True):
            continue
        if item.get("status") == "skipped":
            continue
        if force_refresh or item.get("status") in ("pending", "error", None):
            item["status"] = "fetching"
            item["error"] = None
            pending_urls.append(str(item["url"]))

    profile.resume_links = merged
    if pending_urls:
        background_tasks.add_task(_fetch_links_worker, pending_urls)
    return pending_urls


@router.post("/resume", response_model=ProfileRead)
async def upload_resume(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    session: Session = Depends(get_session),
) -> UserProfile:
    data = await file.read()
    if len(data) > _MAX_RESUME_BYTES:
        raise HTTPException(status_code=413, detail="Resume exceeds 10 MB limit")
    filename = file.filename or "resume"
    try:
        text = extract_resume_text(filename, data)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    profile = _profile_for_write(session)
    old_resume_text = profile.resume_text
    from app.services import resume_docx

    old_template = resume_docx.template_path(profile)
    if old_template is not None and old_template.exists():
        _backup_master(old_template)
    _RESUME_DIR.mkdir(parents=True, exist_ok=True)
    safe_name = _SAFE_NAME_RE.sub("_", filename)[:120] or "resume"
    (_RESUME_DIR / safe_name).write_bytes(data)
    if filename.lower().endswith(".docx"):
        # Pristine-upload snapshot — /resume/restore always rolls back
        # to this, no matter how many regenerations happened since.
        try:
            _original_path().write_bytes(data)
        except OSError:
            pass

    profile.resume_filename = filename
    profile.resume_text = text
    profile.resume_uploaded_at = utcnow()
    profile.updated_at = utcnow()
    _extract_and_queue_links(profile, filename, data, text, background_tasks)
    session.add(profile)

    # A changed resume invalidates cached match scores — mark scored
    # listings stale (score_version=None) so the next Rescore recomputes
    # against the new text instead of skipping them as current-version.
    if text != old_resume_text:
        for listing in session.exec(select(JobListing)).all():
            if listing.score_version is not None:
                listing.score_version = None
                session.add(listing)

    session.commit()
    session.refresh(profile)
    return profile


@router.get("/resume", response_model=ResumeRead)
def get_resume(session: Session = Depends(get_session)) -> ResumeRead:
    profile = _profile_or_404(session)
    return ResumeRead(
        filename=profile.resume_filename,
        uploaded_at=profile.resume_uploaded_at,
        text=profile.resume_text,
    )


@router.get("/resume/download")
def download_resume(session: Session = Depends(get_session)) -> Response:
    """Serve the stored master-resume file in its original format —
    the same bytes that were uploaded (docx/pdf/txt/md)."""
    profile = _profile_or_404(session)
    filename = profile.resume_filename or "resume"
    safe = _SAFE_NAME_RE.sub("_", filename)[:120] or "resume"
    path = _RESUME_DIR / safe
    if not path.is_file():
        raise HTTPException(status_code=404, detail="resume file not found")
    ext = Path(filename).suffix.lower() or ".bin"
    media_types = {
        ".pdf": "application/pdf",
        ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ".txt": "text/plain",
        ".md": "text/markdown",
    }
    return Response(
        content=path.read_bytes(),
        media_type=media_types.get(ext, "application/octet-stream"),
        headers={
            "Content-Disposition": (
                f'inline; filename="{filename}"'
            ),
            "Cache-Control": "no-store",
        },
    )


@router.get("/resume/backup/download")
def download_resume_backup(
    session: Session = Depends(get_session),
) -> Response:
    """Serve the rolling backup of the previous master .docx — the
    file as it was before the last upload/normalize/regenerate."""
    _profile_or_404(session)
    path = _backup_path()
    if not path.is_file():
        raise HTTPException(status_code=404, detail="no backup exists")
    return Response(
        content=path.read_bytes(),
        media_type=(
            "application/vnd.openxmlformats-officedocument"
            ".wordprocessingml.document"
        ),
        headers={
            "Content-Disposition": (
                'inline; filename="resume-backup.docx"'
            ),
            "Cache-Control": "no-store",
        },
    )


@router.post("/resume/restore", response_model=ProfileRead)
def restore_resume_backup(
    background_tasks: BackgroundTasks,
    session: Session = Depends(get_session),
) -> UserProfile:
    """Roll the master .docx back to the original uploaded version
    (falling back to the rolling pre-overwrite backup) and re-extract
    resume_text so matching sees the restored content."""
    profile = _profile_for_write(session)
    from app.services import resume_docx

    template = resume_docx.template_path(profile)
    backup = _backup_path()
    # Prefer the pristine upload snapshot; fall back to the rolling
    # backup for resumes uploaded before snapshots existed.
    source = _original_path() if _original_path().is_file() else backup
    if template is None or not source.is_file():
        raise HTTPException(
            status_code=409, detail="no restorable backup exists"
        )
    backup_bytes = source.read_bytes()
    _backup_master(template)  # keep the current file as the new backup
    template.write_bytes(backup_bytes)
    old_text = profile.resume_text
    try:
        profile.resume_text = extract_resume_text(
            profile.resume_filename or "resume.docx",
            backup_bytes,
        )
    except ValueError:
        pass
    _extract_and_queue_links(
        profile,
        profile.resume_filename or "resume.docx",
        backup_bytes,
        profile.resume_text,
        background_tasks,
    )
    profile.updated_at = utcnow()
    if profile.resume_text != old_text:
        _mark_scores_stale(session)
    session.add(profile)
    session.commit()
    session.refresh(profile)
    return profile


@router.delete("/resume", response_model=ProfileRead)
def delete_resume(session: Session = Depends(get_session)) -> UserProfile:
    """Remove the stored master resume — file, extracted text, and
    filename — and mark scored listings stale since the match inputs
    changed. Idempotent: deleting with no resume is a no-op."""
    profile = _profile_for_write(session)
    filename = profile.resume_filename or ""
    profile.resume_filename = None
    profile.resume_text = None
    profile.resume_uploaded_at = None
    profile.updated_at = utcnow()
    if filename:
        safe = _SAFE_NAME_RE.sub("_", filename)[:120] or "resume"
        for path in (
            (_RESUME_DIR / safe),
            _backup_path(),
            _original_path(),
        ):
            try:
                path.unlink()
            except FileNotFoundError:
                pass
    for listing in session.exec(select(JobListing)).all():
        if listing.score_version is not None:
            listing.score_version = None
            session.add(listing)
    session.add(profile)
    session.commit()
    session.refresh(profile)
    return profile


@router.post("/links/extract", response_model=ProfileRead)
def extract_profile_links(
    background_tasks: BackgroundTasks,
    force: bool = False,
    session: Session = Depends(get_session),
) -> UserProfile:
    """Scan the currently uploaded resume (plus profile URLs) for links,
    save them on the profile, and fetch their public context in the background."""
    profile = _profile_for_write(session)
    filename = profile.resume_filename
    data: bytes | None = None
    if filename:
        safe = _SAFE_NAME_RE.sub("_", filename)[:120] or "resume"
        path = _RESUME_DIR / safe
        if path.is_file():
            try:
                data = path.read_bytes()
            except OSError:
                data = None
    _extract_and_queue_links(
        profile,
        filename,
        data,
        profile.resume_text,
        background_tasks,
        force_refresh=force,
    )
    profile.updated_at = utcnow()
    session.add(profile)
    session.commit()
    session.refresh(profile)
    return profile


@router.post("/links/refresh", response_model=ProfileRead)
def refresh_profile_links(
    background_tasks: BackgroundTasks,
    payload: ResumeLinkRefreshIn | None = None,
    session: Session = Depends(get_session),
) -> UserProfile:
    """Re-fetch public context for one saved link or all enabled links."""
    profile = _profile_for_write(session)
    items = [dict(x) for x in (profile.resume_links or []) if isinstance(x, dict)]
    target_key = (
        link_svc._url_key(link_svc.normalize_url(payload.url) or payload.url)
        if payload and payload.url
        else None
    )
    reset_summary = bool(payload and payload.reset_summary)

    pending: list[str] = []
    for item in items:
        url = str(item.get("url") or "")
        if not url:
            continue
        if target_key is not None:
            if link_svc._url_key(url) != target_key:
                continue
        elif not item.get("enabled", True):
            continue
        if link_svc._is_auth_walled(url):
            item["status"] = "skipped"
            continue
        item["status"] = "fetching"
        item["error"] = None
        if reset_summary:
            item["user_edited"] = False
        pending.append(url)

    profile.resume_links = items
    profile.updated_at = utcnow()
    session.add(profile)
    session.commit()
    session.refresh(profile)
    if pending:
        background_tasks.add_task(
            _fetch_links_worker, pending, reset_summary=reset_summary
        )
    return profile


@router.post("/links", response_model=ProfileRead)
def add_profile_link(
    payload: ResumeLinkAddIn,
    background_tasks: BackgroundTasks,
    session: Session = Depends(get_session),
) -> UserProfile:
    """Manually add a portfolio, Linktree, publication, or GitHub URL."""
    norm = link_svc.normalize_url(payload.url)
    if not norm:
        raise HTTPException(status_code=422, detail="Enter a valid http(s) URL")
    profile = _profile_for_write(session)
    merged = link_svc.merge_resume_links(
        profile.resume_links,
        [],
        extra_urls=[(norm, payload.label or "")],
    )
    target_key = link_svc._url_key(norm)
    pending: list[str] = []
    for item in merged:
        if link_svc._url_key(str(item.get("url") or "")) == target_key:
            item["source"] = "manual"
            if payload.label and payload.label.strip():
                item["label"] = payload.label.strip()[:80]
            if not link_svc._is_auth_walled(norm):
                item["status"] = "fetching"
                item["error"] = None
                pending.append(norm)
            break
    link_svc.populate_profile_urls(profile, merged)
    profile.resume_links = merged
    profile.updated_at = utcnow()
    session.add(profile)
    session.commit()
    session.refresh(profile)
    if pending:
        background_tasks.add_task(_fetch_links_worker, pending)
    return profile


@router.patch("/links", response_model=ProfileRead)
def update_profile_link(
    payload: ResumeLinkUpdateIn,
    session: Session = Depends(get_session),
) -> UserProfile:
    """Toggle whether a link feeds into matching/writing, or edit its label/summary."""
    profile = _profile_for_write(session)
    target_key = link_svc._url_key(link_svc.normalize_url(payload.url) or payload.url)
    items = [dict(x) for x in (profile.resume_links or []) if isinstance(x, dict)]
    matched = False
    for item in items:
        if link_svc._url_key(str(item.get("url") or "")) != target_key:
            continue
        matched = True
        if payload.enabled is not None:
            item["enabled"] = bool(payload.enabled)
        if payload.label is not None and payload.label.strip():
            item["label"] = payload.label.strip()[:80]
        if payload.summary is not None:
            item["summary"] = payload.summary.strip()[:3000]
            item["user_edited"] = True
            if item["summary"] and item.get("status") in ("error", "pending", "skipped"):
                item["status"] = "done"
                item["error"] = None
        break
    if not matched:
        raise HTTPException(status_code=404, detail="link not found on profile")
    profile.resume_links = items
    profile.updated_at = utcnow()
    _mark_scores_stale(session)
    session.add(profile)
    session.commit()
    session.refresh(profile)
    return profile


@router.delete("/links", response_model=ProfileRead)
def delete_profile_link(
    url: str,
    session: Session = Depends(get_session),
) -> UserProfile:
    """Remove a saved link from the profile."""
    profile = _profile_for_write(session)
    target_key = link_svc._url_key(link_svc.normalize_url(url) or url)
    items = [
        dict(x)
        for x in (profile.resume_links or [])
        if isinstance(x, dict)
        and link_svc._url_key(str(x.get("url") or "")) != target_key
    ]
    profile.resume_links = items
    profile.updated_at = utcnow()
    _mark_scores_stale(session)
    session.add(profile)
    session.commit()
    session.refresh(profile)
    return profile


@router.get("/resume/format-report")
def resume_format_report(session: Session = Depends(get_session)) -> dict:
    """Formatting inconsistency findings for the master .docx resume —
    deterministic role-grouped style/format comparison, no LLM."""
    profile = _profile_or_404(session)
    from app.services import resume_docx, resume_format

    template = resume_docx.template_path(profile)
    if template is None:
        raise HTTPException(
            status_code=409,
            detail=(
                "Formatting check requires a .docx master resume — "
                "upload one on the Profile page"
            ),
        )
    try:
        findings = resume_format.analyze_docx(template)
    except Exception as exc:
        raise HTTPException(
            status_code=500, detail=f"format analysis failed: {exc}"
        ) from exc
    return {"is_docx": True, "findings": findings}


@router.post("/resume/normalize")
def normalize_resume(
    payload: NormalizeIn, session: Session = Depends(get_session)
) -> dict:
    """Apply selected formatting findings to the master .docx, then
    re-extract resume text (bullet-prefix strips can alter it)."""
    profile = _profile_for_write(session)
    from app.services import resume_docx, resume_format

    template = resume_docx.template_path(profile)
    if template is None:
        raise HTTPException(
            status_code=409,
            detail=(
                "Formatting fixes require a .docx master resume — "
                "upload one on the Profile page"
            ),
        )
    try:
        data, applied = resume_format.apply_fixes(
            template, payload.fix_ids
        )
    except Exception as exc:
        raise HTTPException(
            status_code=500, detail=f"normalize failed: {exc}"
        ) from exc
    if applied == 0:
        raise HTTPException(
            status_code=422, detail="no matching formatting fixes"
        )

    _backup_master(template)
    template.write_bytes(data)
    old_text = profile.resume_text
    try:
        profile.resume_text = extract_resume_text(
            profile.resume_filename or "resume.docx", data
        )
    except ValueError:
        pass  # keep prior extracted text if re-parse fails
    profile.updated_at = utcnow()
    if profile.resume_text != old_text:
        _mark_scores_stale(session)
    session.add(profile)
    session.commit()

    findings = resume_format.analyze_docx(template)
    return {"applied": applied, "findings": findings}


@router.get("/resume/preview.docx")
def resume_preview_docx(session: Session = Depends(get_session)) -> Response:
    """Render-optimized copy of the master .docx for the in-profile
    page preview — section/page-break semantics the browser renderer
    can't express are stripped; the stored file is unchanged."""
    profile = _profile_or_404(session)
    from app.services import resume_docx

    template = resume_docx.template_path(profile)
    if template is None:
        raise HTTPException(
            status_code=409,
            detail=(
                "Preview requires a .docx master resume — "
                "upload one on the Profile page"
            ),
        )
    try:
        data = resume_docx.preview_bytes(template)
    except Exception as exc:
        raise HTTPException(
            status_code=500, detail=f"preview render failed: {exc}"
        ) from exc
    return Response(
        content=data,
        media_type=resume_docx.DOCX_MIME,
        headers={
            "Content-Disposition": 'inline; filename="resume-preview.docx"',
            "Cache-Control": "no-store",
        },
    )


_LETTER_PREVIEW_SAMPLE = """Dear Hiring Team,

This clean letter preview shows how your cover letters inherit the letterhead, contact strip, accent divider, and body typography from your master resume.

When you generate or edit a cover letter for a specific listing, the exporter applies this same layout automatically and keeps the final PDF and Word document formatted to a single page.

Any formatting tweaks you save to your master resume immediately carry over here so your resume and cover letter stay visually paired.

Sincerely,
{name}"""


@router.get("/resume/letter-preview.docx")
def resume_letter_preview_docx(
    session: Session = Depends(get_session),
) -> Response:
    """Render a clean sample cover letter styled with the master .docx
    resume's letterhead and typography for the in-profile Letter preview tab."""
    profile = _profile_or_404(session)
    from app.services import cover_letter_docx, resume_docx
    from app.services.resume_integrity import extract_header_elements

    template = resume_docx.template_path(profile)
    if template is None:
        raise HTTPException(
            status_code=409,
            detail=(
                "Letter preview requires a .docx master resume — "
                "upload one on the Profile page"
            ),
        )
    source_resume = profile.resume_text or ""
    hdr = extract_header_elements(source_resume) if source_resume else None
    candidate_name = (
        (hdr.name if hdr and hdr.name else "")
        or (profile.full_name or "").strip()
        or "Your Name"
    )
    sample_text = _LETTER_PREVIEW_SAMPLE.format(name=candidate_name)
    try:
        data = cover_letter_docx.cover_letter_to_docx(
            sample_text, template, source_resume_text=source_resume
        )
    except Exception as exc:
        raise HTTPException(
            status_code=500, detail=f"letter preview render failed: {exc}"
        ) from exc
    return Response(
        content=data,
        media_type=resume_docx.DOCX_MIME,
        headers={
            "Content-Disposition": 'inline; filename="letter-preview.docx"',
            "Cache-Control": "no-store",
        },
    )


@router.get("/resume/markdown")
def resume_markdown(session: Session = Depends(get_session)) -> dict:
    """The master .docx serialized to editable markdown — the profile
    page's resume editor round-trips through this."""
    profile = _profile_or_404(session)
    from app.services import resume_docx

    template = resume_docx.template_path(profile)
    if template is None:
        raise HTTPException(
            status_code=409,
            detail=(
                "Markdown editing requires a .docx master resume — "
                "upload one on the Profile page"
            ),
        )
    try:
        markdown = resume_docx.docx_to_markdown(template)
    except Exception as exc:
        raise HTTPException(
            status_code=500, detail=f"markdown export failed: {exc}"
        ) from exc
    return {"markdown": markdown}


@router.post("/resume/regenerate", response_model=ProfileRead)
def regenerate_resume(
    payload: ResumeMarkdownIn, session: Session = Depends(get_session)
) -> UserProfile:
    """Rebuild the master .docx from hand-edited markdown (styled by the
    current file's own donors), then re-extract resume_text so matching
    sees the new content."""
    profile = _profile_for_write(session)
    from app.services import resume_docx

    markdown = payload.markdown.strip()
    if not markdown:
        raise HTTPException(status_code=422, detail="markdown is empty")
    if len(markdown) > 200_000:
        raise HTTPException(status_code=422, detail="markdown too large")
    template = resume_docx.template_path(profile)
    if template is None:
        raise HTTPException(
            status_code=409,
            detail=(
                "Regeneration requires a .docx master resume — "
                "upload one on the Profile page"
            ),
        )
    try:
        data = resume_docx.markdown_to_docx(
            markdown, template, neutral_donors=True
        )
    except Exception as exc:
        raise HTTPException(
            status_code=500, detail=f"docx regeneration failed: {exc}"
        ) from exc

    _backup_master(template)
    template.write_bytes(data)
    old_text = profile.resume_text
    try:
        profile.resume_text = extract_resume_text(
            profile.resume_filename or "resume.docx", data
        )
    except ValueError:
        pass  # keep prior extracted text if re-parse fails
    profile.updated_at = utcnow()
    if profile.resume_text != old_text:
        _mark_scores_stale(session)
    session.add(profile)
    session.commit()
    session.refresh(profile)
    return profile


def _mask_key(key: str) -> str:
    if not key:
        return ""
    return f"{key[:6]}…{key[-4:]}" if len(key) > 14 else "•••"


def _public_provider(p: dict) -> dict:
    key = str(p.get("api_key") or "")
    return {
        "name": p.get("name", ""),
        "base_url": p.get("base_url", ""),
        "model": p.get("model", ""),
        "embedding_model": p.get("embedding_model", ""),
        "embedding_batch": bool(p.get("embedding_batch") or False),
        "api_key": _mask_key(key),
        "key_set": bool(key),
    }


def _llm_settings(session: Session) -> LLMSettingsRead:
    profile = session.exec(select(UserProfile).order_by(UserProfile.id)).first()
    custom = (profile.llm_providers if profile else None) or []
    if custom:
        return LLMSettingsRead(
            source="custom", providers=[_public_provider(p) for p in custom]
        )
    from app.services.ai import llm_providers

    return LLMSettingsRead(
        source="env", providers=[_public_provider(vars(p)) for p in llm_providers()]
    )


@router.get("/llm", response_model=LLMSettingsRead)
def get_llm_settings(session: Session = Depends(get_session)) -> LLMSettingsRead:
    return _llm_settings(session)


@router.put("/llm", response_model=LLMSettingsRead)
def save_llm_settings(
    payload: LLMSettingsUpdate, session: Session = Depends(get_session)
) -> LLMSettingsRead:
    for entry in payload.providers:
        if not entry.name.strip() or not entry.base_url.strip() or not entry.model.strip():
            raise HTTPException(
                status_code=422,
                detail="each provider needs name, base_url, and model",
            )

    profile = session.exec(select(UserProfile).order_by(UserProfile.id)).first()
    if profile is None:
        profile = UserProfile(email=tokens.account_email() or "local")
        session.add(profile)

    # Inherit keys when the client echoes back the masked value or leaves
    # the field empty: stored custom key first, then same-named env
    # provider (covers the first save of an env-sourced chain).
    from app.services.ai.client import _providers_from_env

    stored = {
        str(p.get("name")): str(p.get("api_key") or "")
        for p in (profile.llm_providers or [])
        if isinstance(p, dict)
    }
    env_keys = {p.name: p.api_key for p in _providers_from_env()}
    providers = []
    for entry in payload.providers:
        key = entry.api_key.strip()
        stored_key = stored.get(entry.name.strip(), "")
        if not key or (stored_key and key == _mask_key(stored_key)):
            key = stored_key or env_keys.get(entry.name.strip(), "")
        providers.append(
            {
                "name": entry.name.strip(),
                "base_url": entry.base_url.strip().rstrip("/"),
                "api_key": key,
                "model": entry.model.strip(),
                "embedding_model": entry.embedding_model.strip(),
                "embedding_batch": entry.embedding_batch,
            }
        )

    # Empty list = clear override, fall back to env config.
    profile.llm_providers = providers or None
    profile.updated_at = utcnow()
    session.add(profile)
    session.commit()
    return _llm_settings(session)
