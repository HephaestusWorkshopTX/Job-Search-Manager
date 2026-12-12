"""Tailored resume generation for a job listing.

Runs as a background task (LLM call takes tens of seconds): feeds the
listing's description plus the user's resume through the tailored-resume
prompt and stores the Markdown result on JobListing.tailored_resume with
the same status protocol as match_analysis. PDF rendering happens at
request time from the stored Markdown (services.resume_pdf).
"""

import logging
import re
from datetime import datetime, timezone
from typing import Any

from sqlmodel import Session, select

from app.db import engine
from app.models import JobListing, UserProfile
from app.services.ai import LLMError, LLMNotConfigured, chat
from app.services.ai.prompts import render_prompt
from app.services.resume import clean_resume_text

log = logging.getLogger(__name__)

_MAX_DESC_CHARS = 40_000
_MAX_RESUME_CHARS = 40_000

_EMAIL_OR_PHONE_RE = re.compile(r"@|\(\d{3}\)|\d{3}[-. ]\d{3}[-. ]\d{4}")
_CONTACT_LINE_RE = re.compile(r"@|\(\d{3}\)|\d{3}[-. ]\d{3}[-. ]\d{4}")
_SECTION_RE = re.compile(
    r"^\s*(professional summary|summary|experience|work experience|education|"
    r"skills|technical skills|selected publications|publications)\b",
    re.IGNORECASE,
)


def _header_lines(resume_text: str) -> list[str]:
    """Non-empty lines before the first section heading — the resume
    header block (name, tagline, contact, location)."""
    lines = resume_text.splitlines()
    end = len(lines)
    for i, line in enumerate(lines):
        if _SECTION_RE.match(line):
            end = i
            break
    return [line.strip() for line in lines[:end] if line.strip()]


def _contact_block(resume_text: str) -> list[str]:
    """The header's contact line plus a trailing location line, if any."""
    header = _header_lines(resume_text)
    for i, line in enumerate(header):
        if _CONTACT_LINE_RE.search(line):
            block = [line]
            # Location usually follows the contact line and carries no
            # contact signal itself — include it when it's short.
            if i + 1 < len(header) and len(header[i + 1]) <= 60:
                block.append(header[i + 1])
            return block
    return []


def _ensure_contact_info(markdown: str, resume_text: str) -> str:
    """Reinsert the source resume's contact block when the LLM dropped it.

    Models reliably keep the name but often lose the phone/email/links
    line. If the output has neither an email nor a phone number, splice
    the header's contact line in right after the name.
    """
    if _EMAIL_OR_PHONE_RE.search(markdown):
        return markdown
    contact = _contact_block(resume_text)
    if not contact:
        return markdown
    parts = markdown.split("\n", 1)
    rest = f"\n{parts[1]}" if len(parts) > 1 else ""
    # Blank line after the spliced block so Markdown keeps the header
    # together and separates it from the tagline/summary that follows.
    return parts[0] + "\n" + "\n".join(contact) + "\n" + rest


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _set_status(listing: JobListing, payload: dict[str, Any]) -> None:
    listing.tailored_resume = payload


def _run_tailor(session: Session, listing: JobListing) -> None:
    if not listing.description:
        _set_status(
            listing,
            {
                "status": "error",
                "error": "no job description — fetch descriptions first",
                "generated_at": _now(),
            },
        )
        return
    profile = session.exec(select(UserProfile)).first()
    resume_text = clean_resume_text(profile.resume_text) if profile else ""
    if not resume_text:
        _set_status(
            listing,
            {
                "status": "error",
                "error": "no resume uploaded — add one in Profile first",
                "generated_at": _now(),
            },
        )
        return

    _set_status(
        listing,
        {"status": "running", "stage": "writing", "started_at": _now()},
    )
    session.add(listing)
    session.commit()

    markdown = chat(
        [
            {
                "role": "system",
                "content": "You are an expert resume writer. Output only the resume in Markdown.",
            },
            {
                "role": "user",
                "content": render_prompt(
                    "tailored-resume",
                    resume_text=resume_text[:_MAX_RESUME_CHARS],
                    job_description=listing.description[:_MAX_DESC_CHARS],
                ),
            },
        ],
        temperature=0.3,
        timeout=300.0,
    ).strip()

    if not markdown:
        _set_status(
            listing,
            {
                "status": "error",
                "error": "resume generation returned empty output",
                "generated_at": _now(),
            },
        )
        return

    markdown = _ensure_contact_info(markdown, resume_text)

    _set_status(
        listing,
        {"status": "done", "markdown": markdown, "generated_at": _now()},
    )


def generate_tailored_resume(listing_id: int) -> None:
    """Background entrypoint — owns its session, never raises."""
    with Session(engine) as session:
        listing = session.get(JobListing, listing_id)
        if listing is None:
            return
        try:
            _run_tailor(session, listing)
        except (LLMNotConfigured, LLMError) as exc:
            log.warning("tailored resume failed for listing %s: %s", listing_id, exc)
            _set_status(
                listing,
                {"status": "error", "error": str(exc), "generated_at": _now()},
            )
        except Exception as exc:  # never leave the UI stuck on "running"
            log.exception("tailored resume crashed for listing %s", listing_id)
            _set_status(
                listing,
                {
                    "status": "error",
                    "error": f"unexpected: {exc}",
                    "generated_at": _now(),
                },
            )
        session.add(listing)
        session.commit()
