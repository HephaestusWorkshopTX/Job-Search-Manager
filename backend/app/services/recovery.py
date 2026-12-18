"""Recover background jobs left in 'running' / 'fetching' state after a
server restart or container redeploy.

FastAPI background threads cannot survive process termination; without
startup recovery, interrupted jobs remain stuck on 'running' forever and
the UI polls endlessly.
"""

from __future__ import annotations

import logging

from sqlmodel import Session, select

from app.db import engine
from app.models import Application, JobListing, UserProfile

log = logging.getLogger(__name__)

_INTERRUPTED_MSG = "Interrupted by server restart — click to retry"


def _interrupted_error(extra: dict | None = None) -> dict:
    payload = {"status": "error", "error": _INTERRUPTED_MSG}
    if extra:
        payload.update(extra)
    return payload


def recover_interrupted_jobs(session: Session | None = None) -> int:
    """Mark any orphaned in-progress job statuses as recoverable errors.

    Returns the number of interrupted jobs/links recovered.
    """
    if session is None:
        with Session(engine) as owned:
            return recover_interrupted_jobs(owned)

    recovered = 0

    for listing in session.exec(select(JobListing)).all():
        changed = False
        if isinstance(listing.match_analysis, dict) and listing.match_analysis.get("status") == "running":
            listing.match_analysis = _interrupted_error()
            recovered += 1
            changed = True

        if isinstance(listing.tailored_resume, dict) and listing.tailored_resume.get("status") == "running":
            listing.tailored_resume = _interrupted_error()
            recovered += 1
            changed = True

        if isinstance(listing.cover_letter, dict):
            cl = dict(listing.cover_letter)
            cl_changed = False
            if cl.get("status") == "running":
                keep = {"history": cl["history"]} if isinstance(cl.get("history"), list) else None
                cl = _interrupted_error(keep)
                recovered += 1
                cl_changed = True
            else:
                if isinstance(cl.get("review"), dict) and cl["review"].get("status") == "running":
                    cl["review"] = _interrupted_error()
                    recovered += 1
                    cl_changed = True
                if isinstance(cl.get("revising"), dict) and cl["revising"].get("status") == "running":
                    cl["revising"] = _interrupted_error()
                    recovered += 1
                    cl_changed = True
            if cl_changed:
                listing.cover_letter = cl
                changed = True

        if changed:
            session.add(listing)

    for app in session.exec(select(Application)).all():
        if isinstance(app.match_analysis, dict) and app.match_analysis.get("status") == "running":
            app.match_analysis = _interrupted_error()
            session.add(app)
            recovered += 1

    for profile in session.exec(select(UserProfile)).all():
        if not isinstance(profile.resume_links, list):
            continue
        links = [dict(item) if isinstance(item, dict) else item for item in profile.resume_links]
        profile_changed = False
        for item in links:
            if isinstance(item, dict) and item.get("status") == "fetching":
                item["status"] = "error"
                item["error"] = "Interrupted by server restart — click Refresh to retry"
                recovered += 1
                profile_changed = True
        if profile_changed:
            profile.resume_links = links
            session.add(profile)

    if recovered:
        session.commit()
        log.warning("Recovered %d interrupted background job(s) after restart", recovered)
    return recovered
