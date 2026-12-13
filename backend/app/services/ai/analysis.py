"""Resume ↔ job match analysis.

Runs as a background task (LLM calls take tens of seconds on local
models): extract structured requirements from the job description, then
verdict each against the user's resume and tag which resume items are
relevant. Results land in Application.match_analysis as JSON with a
status field the UI polls:

    {"status": "running"|"done"|"error", ...}
"""

import json
import logging
import re
from datetime import datetime, timezone
from typing import Any

from sqlmodel import Session, select

from app.db import engine
from app.models import Application, JobListing, UserProfile
from app.services.ai import LLMError, LLMNotConfigured, chat
from app.services.ai.prompts import render_prompt
from app.services.jobsources.fetch_page import fetch_posting_text

log = logging.getLogger(__name__)

_MAX_DESC_CHARS = 40_000
_MAX_RESUME_CHARS = 40_000


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _extract_json(text: str) -> dict[str, Any] | None:
    """Lenient JSON extraction — models sometimes wrap output in fences."""
    cleaned = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.MULTILINE).strip()
    try:
        data = json.loads(cleaned)
        return data if isinstance(data, dict) else None
    except json.JSONDecodeError:
        pass
    start = cleaned.find("{")
    if start == -1:
        return None
    try:
        data, _ = json.JSONDecoder().raw_decode(cleaned[start:])
        return data if isinstance(data, dict) else None
    except json.JSONDecodeError:
        return None


def _job_description(session: Session, app: Application) -> tuple[str | None, str]:
    """Find the posting text: linked/adopted listing first, then live fetch."""
    listing = session.exec(
        select(JobListing)
        .where(JobListing.application_id == app.id)
        .where(JobListing.description.is_not(None))
    ).first()
    if listing is None and app.url:
        listing = session.exec(
            select(JobListing).where(JobListing.url == app.url)
        ).first()
    if listing is not None and listing.description:
        return listing.description[:_MAX_DESC_CHARS], "listing"
    # Email-created applications have no URL — borrow the description from
    # a discovered listing for the same role at the same company.
    listing = _fuzzy_match_listing(session, app)
    if listing is not None and listing.description:
        if not app.url and listing.url:
            app.url = listing.url
        return listing.description[:_MAX_DESC_CHARS], "listing-match"
    fetched = fetch_posting_text(app.url)
    if fetched:
        return fetched[:_MAX_DESC_CHARS], "fetch"
    return None, "none"


def _token_set(text: str | None) -> set[str]:
    return {
        t for t in re.findall(r"[a-z0-9]+", (text or "").lower()) if len(t) >= 4
    }


def _fuzzy_match_listing(session: Session, app: Application) -> JobListing | None:
    """Best JobListing for an application by company+role token overlap.

    Requires a company-token hit plus role-token overlap (all tokens for
    short roles, ≥2 otherwise) so a same-company different-role listing
    can't supply the wrong description.
    """
    company_tokens = _token_set(app.company)
    role_tokens = _token_set(app.role)
    if not company_tokens or not role_tokens:
        return None
    need = 1 if len(role_tokens) <= 2 else 2
    best: JobListing | None = None
    best_score = 0
    for listing in session.exec(
        select(JobListing).where(JobListing.description.is_not(None))
    ).all():
        if not _token_set(listing.company) & company_tokens:
            continue
        score = len(_token_set(listing.title) & role_tokens)
        if score > best_score:
            best, best_score = listing, score
    return best if best_score >= need else None


def _set_status(app: Application, payload: dict[str, Any]) -> None:
    app.match_analysis = payload


def analyze_application(app_id: int) -> None:
    """Background entrypoint — owns its session, never raises."""
    with Session(engine) as session:
        app = session.get(Application, app_id)
        if app is None:
            return
        try:
            _run_analysis(session, app)
        except (LLMNotConfigured, LLMError) as exc:
            log.warning("match analysis failed for app %s: %s", app_id, exc)
            _set_status(app, {"status": "error", "error": str(exc), "analyzed_at": _now()})
        except Exception as exc:  # never leave the UI stuck on "running"
            log.exception("match analysis crashed for app %s", app_id)
            _set_status(app, {"status": "error", "error": f"unexpected: {exc}", "analyzed_at": _now()})
        session.add(app)
        session.commit()


class _AnalysisError(Exception):
    """Analysis ran but produced unusable output (e.g. no requirements)."""


def _llm_analysis(
    description: str,
    resume_text: str,
    progress,
) -> dict[str, Any]:
    """Two-pass LLM analysis → done-payload fields.

    `progress(stage)` is invoked before each pass so pollers see which
    step is running. Raises LLM errors through; raises _AnalysisError
    for empty/unparseable output.
    """
    progress("extracting")
    requirements_text = chat(
        [
            {"role": "system", "content": "You output only valid JSON."},
            {
                "role": "user",
                "content": render_prompt("job-requirements", job_description=description),
            },
        ],
        temperature=0.1,
        timeout=300.0,
    )
    extracted = _extract_json(requirements_text)
    requirements = (extracted or {}).get("requirements") or []
    if not requirements:
        raise _AnalysisError("requirement extraction returned no requirements")

    progress("matching")
    match_text = chat(
        [
            {"role": "system", "content": "You output only valid JSON."},
            {
                "role": "user",
                "content": render_prompt(
                    "resume-match",
                    resume_text=resume_text[:_MAX_RESUME_CHARS],
                    requirements_json=json.dumps(requirements),
                ),
            },
        ],
        temperature=0.1,
        timeout=300.0,
    )
    matched = _extract_json(match_text) or {}

    # Merge verdicts onto requirements by index; tolerate LLM index drift.
    verdicts = {m.get("index"): m for m in matched.get("matches") or [] if isinstance(m, dict)}
    for i, req in enumerate(requirements):
        verdict = verdicts.get(i) or {}
        req["verdict"] = verdict.get("verdict", "missing")
        req["evidence"] = verdict.get("evidence", "")

    return {
        "requirements": requirements,
        "resume_items": matched.get("resume_items") or [],
        # Deterministic verdict rollup is the displayed report score;
        # the LLM's holistic number is kept for comparison only.
        "fit_score": report_score(requirements),
        "llm_fit_score": _fit_score(matched.get("fit_score")),
        "summary": matched.get("summary", ""),
    }


# Report score: deterministic rollup of the requirement verdicts, so the
# number is stable and explainable — the LLM's own fit_score is kept
# alongside as llm_fit_score but never drives the displayed score.
# Weights: must-haves count 3x nice-to-haves/responsibilities; matched
# counts full, partial half, missing zero — except a partial verdict on
# a *responsibility*, which counts full: duties are what the job IS,
# not qualifications you must hold, and "partial" there mostly measures
# how verbatim your resume mirrors the duty statement, not a real gap.
_KIND_WEIGHTS = {"must_have": 3.0, "nice_to_have": 1.0, "responsibility": 1.0}
_VERDICT_VALUES = {"matched": 1.0, "partial": 0.5, "missing": 0.0}


def report_score(requirements: list[dict[str, Any]]) -> int | None:
    """0-100 score derived from requirement verdicts.

    100 * sum(kind_weight * verdict_value) / sum(kind_weight) over
    requirements with a recognized verdict. None when nothing scored.
    """
    earned = 0.0
    possible = 0.0
    for req in requirements or []:
        value = _VERDICT_VALUES.get(req.get("verdict"))
        if value is None:
            continue
        kind = req.get("kind")
        weight = _KIND_WEIGHTS.get(kind, 1.0)
        if kind == "responsibility" and req.get("verdict") == "partial":
            value = 1.0
        earned += weight * value
        possible += weight
    if possible <= 0:
        return None
    return round(100 * earned / possible)


def _fit_score(value: Any) -> int | None:
    """Clamp the LLM's holistic fit score to 0-100; None when absent/bad."""
    try:
        return max(0, min(100, int(float(value))))
    except (TypeError, ValueError):
        return None


def _execute_analysis(
    session: Session,
    obj: Application | JobListing,
    description: str,
    resume_text: str,
    resume_fp: str,
    desc_source: str,
) -> None:
    """Run the LLM passes and write the final status onto obj.match_analysis.

    Works for both Application and JobListing — both carry a
    match_analysis JSON column with the same status protocol. LLM
    provider errors propagate to the caller's handler.
    """
    started_at = (obj.match_analysis or {}).get("started_at") or _now()

    def progress(stage: str) -> None:
        obj.match_analysis = {
            "status": "running",
            "stage": stage,
            "started_at": started_at,
        }
        session.add(obj)
        session.commit()

    try:
        result = _llm_analysis(description, resume_text, progress)
    except _AnalysisError as exc:
        obj.match_analysis = {
            "status": "error",
            "error": str(exc),
            "analyzed_at": _now(),
        }
    else:
        obj.match_analysis = {
            "status": "done",
            **result,
            "description_source": desc_source,
            # Hash of the cleaned resume text this report consumed — the
            # UI compares it to the profile's current fingerprint to flag
            # reports generated before the latest resume upload.
            "resume_fingerprint": resume_fp,
            "analyzed_at": _now(),
        }
    session.add(obj)
    session.commit()


def _profile_resume(session: Session) -> tuple[str, str]:
    """(cleaned resume text, fingerprint) — the fingerprint hashes the
    same cleaned text the LLM consumes, so it only changes when the
    analysis input actually changes."""
    profile = session.exec(select(UserProfile)).first()
    from app.services.resume import (
        augment_resume_text,
        clean_resume_text,
        fingerprint_resume_text,
    )

    cleaned = clean_resume_text(profile.resume_text) if profile else ""
    # Match analyst sees held-but-not-resume-visible qualifications;
    # the fingerprint stays on the cleaned resume only so report
    # staleness keeps tracking resume uploads, not profile edits.
    matching = augment_resume_text(
        cleaned,
        profile.work_authorization if profile else None,
        profile.confirmed_skills if profile else None,
    )
    return matching, fingerprint_resume_text(cleaned)


def _run_analysis(session: Session, app: Application) -> None:
    resume_text, resume_fp = _profile_resume(session)
    description, desc_source = _job_description(session, app)

    if not description:
        _set_status(
            app,
            {
                "status": "error",
                "error": "no job description available (posting URL missing or unfetchable)",
                "analyzed_at": _now(),
            },
        )
        return
    if not resume_text:
        _set_status(
            app,
            {
                "status": "error",
                "error": "no resume uploaded — add one in Profile first",
                "analyzed_at": _now(),
            },
        )
        return

    _execute_analysis(session, app, description, resume_text, resume_fp, desc_source)


def _run_listing_analysis(session: Session, listing: JobListing) -> None:
    resume_text, resume_fp = _profile_resume(session)
    description = listing.description
    desc_source = "listing"
    if not description and listing.url:
        # Listings scraped without a body can still be analyzed — fetch
        # the posting page live and cache the text on the row.
        fetched = fetch_posting_text(listing.url)
        if fetched:
            description = fetched[:_MAX_DESC_CHARS]
            listing.description = description
            session.add(listing)
            desc_source = "fetch"
    if not description:
        listing.match_analysis = {
            "status": "error",
            "error": "no job description available — fetch descriptions first",
            "analyzed_at": _now(),
        }
        session.add(listing)
        session.commit()
        return
    if not resume_text:
        listing.match_analysis = {
            "status": "error",
            "error": "no resume uploaded — add one in Profile first",
            "analyzed_at": _now(),
        }
        session.add(listing)
        session.commit()
        return

    _execute_analysis(session, listing, description, resume_text, resume_fp, desc_source)


def analyze_listing(listing_id: int) -> None:
    """Background entrypoint for listing analysis — owns its session."""
    with Session(engine) as session:
        listing = session.get(JobListing, listing_id)
        if listing is None:
            return
        try:
            _run_listing_analysis(session, listing)
        except (LLMNotConfigured, LLMError) as exc:
            log.warning("listing analysis failed for %s: %s", listing_id, exc)
            listing.match_analysis = {
                "status": "error",
                "error": str(exc),
                "analyzed_at": _now(),
            }
        except Exception as exc:  # never leave the UI stuck on "running"
            log.exception("listing analysis crashed for %s", listing_id)
            listing.match_analysis = {
                "status": "error",
                "error": f"unexpected: {exc}",
                "analyzed_at": _now(),
            }
        session.add(listing)
        session.commit()
