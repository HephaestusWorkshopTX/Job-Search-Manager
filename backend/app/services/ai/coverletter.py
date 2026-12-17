"""Cover letter generation for a job listing.

Single-phase counterpart to tailored resumes: the listing's description,
the master resume, and past cover letters (style references) go to the
writer prompt; the letter lands on JobListing.cover_letter as
status="done" with plain-text/markdown body. Same running/error polling
protocol as match analysis and resume tailoring.
"""

import logging
from datetime import datetime, timezone
from typing import Any

from sqlmodel import Session

from app.db import engine
from app.models import JobListing, MaterialKind
from app.services import material_refs
from app.services.ai import LLMError, LLMNotConfigured, chat
from app.services.ai.prompts import render_prompt
from app.services.ai.tailor import (
    DEFAULT_COVER_LETTER_LENGTH,
    _description,
    _length_limit,
    _resume,
)

log = logging.getLogger(__name__)

_MAX_DESC_CHARS = 40_000
_MAX_RESUME_CHARS = 40_000


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _set_status(listing: JobListing, payload: dict[str, Any]) -> None:
    listing.cover_letter = payload


def _cover_error(listing: JobListing, message: str) -> None:
    _set_status(
        listing,
        {"status": "error", "error": message, "generated_at": _now()},
    )


def _run(session: Session, listing: JobListing) -> None:
    description = _description(session, listing)
    resume_text, resume_fp = _resume(session)
    if not description:
        _cover_error(
            listing, "no job description available — fetch descriptions first"
        )
        return
    if not resume_text:
        _cover_error(listing, "no resume uploaded — add one in Profile first")
        return

    _set_status(listing, {"status": "running", "stage": "writing", "started_at": _now()})
    session.add(listing)
    session.commit()

    style_text, ref_names = material_refs.style_references_with_names(
        session, MaterialKind.COVER_LETTER, listing=listing
    )
    # Prefer the listing's tailored resume text if already generated so
    # the cover letter aligns with the tailored framing; keep full master
    # resume text alongside if needed.
    tailored = listing.tailored_resume or {}
    effective_resume = (
        tailored.get("markdown")
        if tailored.get("status") == "done" and tailored.get("markdown")
        else resume_text
    )
    today = datetime.now(timezone.utc).strftime("%B %d, %Y").replace(" 0", " ")

    letter = chat(
        [
            {
                "role": "system",
                "content": "You are an expert cover letter writer matching the candidate's authentic voice. Output only the letter.",
            },
            {
                "role": "user",
                "content": render_prompt(
                    "cover-letter",
                    role=listing.title or "the open role",
                    company=listing.company or "your team",
                    today=today,
                    job_description=description[:_MAX_DESC_CHARS],
                    resume_text=effective_resume[:_MAX_RESUME_CHARS],
                    style_references=style_text
                    or "(none yet — this is the first document)",
                    length_limit=_length_limit(
                        session,
                        "cover_letter_length_limit",
                        DEFAULT_COVER_LETTER_LENGTH,
                    ),
                ),
            },
        ],
        temperature=0.4,
        timeout=300.0,
    ).strip()

    if not letter:
        _cover_error(listing, "cover letter generation returned empty output")
        return

    _set_status(
        listing,
        {
            "status": "done",
            "markdown": letter,
            "resume_fingerprint": resume_fp,
            "references": ref_names,
            "word_count": len(letter.split()),
            "generated_at": _now(),
        },
    )


def generate_cover_letter(listing_id: int) -> None:
    """Background entrypoint — owns its session, never raises."""
    with Session(engine) as session:
        listing = session.get(JobListing, listing_id)
        if listing is None:
            return
        try:
            _run(session, listing)
        except (LLMNotConfigured, LLMError) as exc:
            log.warning("cover letter failed for listing %s: %s", listing_id, exc)
            _cover_error(listing, str(exc))
        except Exception as exc:  # never leave the UI stuck on "running"
            log.exception("cover letter crashed for listing %s", listing_id)
            _cover_error(listing, f"unexpected: {exc}")
        session.add(listing)
        session.commit()
