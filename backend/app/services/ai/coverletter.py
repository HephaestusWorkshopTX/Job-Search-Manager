"""Cover letter generation, review/critique, and guided revision for a listing.

Single-phase generation writes `JobListing.cover_letter` (`status="done"`,
`markdown`, `references`, `word_count`). Review (`review_cover_letter`) and
guided revision (`revise_cover_letter`) run as non-destructive background
tasks on the current (possibly hand-edited) draft: review stores structured
feedback under `cover_letter["review"]`, and revision stores the pre-revision
snapshot in `cover_letter["previous_markdown"]` so the UI can show a word-level
diff and revert cleanly.
"""

import hashlib
import logging
from datetime import datetime, timezone
from typing import Any

from sqlmodel import Session

from app.db import engine
from app.models import JobListing, MaterialKind
from app.services import material_refs
from app.services.ai import LLMError, LLMNotConfigured, chat
from app.services.ai.analysis import _extract_json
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


def draft_hash(text: str) -> str:
    """Short stable hash of a cover letter body used to tell whether the
    stored review matches the current draft."""
    return hashlib.sha256(text.strip().encode("utf-8")).hexdigest()[:12]


def _set_status(listing: JobListing, payload: dict[str, Any]) -> None:
    listing.cover_letter = payload


def _cover_error(listing: JobListing, message: str) -> None:
    _set_status(
        listing,
        {"status": "error", "error": message, "generated_at": _now()},
    )


def _letter_context(session: Session, listing: JobListing) -> dict[str, Any]:
    """Gather shared job/resume/style context for cover letter generation,
    review, and revision."""
    description = _description(session, listing)
    resume_text, resume_fp = _resume(session)
    style_text, ref_names = material_refs.style_references_with_names(
        session, MaterialKind.COVER_LETTER, listing=listing
    )
    tailored = listing.tailored_resume or {}
    effective_resume = (
        tailored.get("markdown")
        if tailored.get("status") == "done" and tailored.get("markdown")
        else resume_text
    )
    today = datetime.now(timezone.utc).strftime("%B %d, %Y").replace(" 0", " ")
    return {
        "description": description,
        "resume_text": resume_text,
        "effective_resume": effective_resume,
        "resume_fp": resume_fp,
        "style_text": style_text,
        "ref_names": ref_names,
        "today": today,
        "length_limit": _length_limit(
            session, "cover_letter_length_limit", DEFAULT_COVER_LETTER_LENGTH
        ),
    }


def _run(session: Session, listing: JobListing) -> None:
    ctx = _letter_context(session, listing)
    if not ctx["description"]:
        _cover_error(
            listing, "no job description available — fetch descriptions first"
        )
        return
    if not ctx["resume_text"]:
        _cover_error(listing, "no resume uploaded — add one in Profile first")
        return

    _set_status(listing, {"status": "running", "stage": "writing", "started_at": _now()})
    session.add(listing)
    session.commit()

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
                    today=ctx["today"],
                    job_description=ctx["description"][:_MAX_DESC_CHARS],
                    resume_text=ctx["effective_resume"][:_MAX_RESUME_CHARS],
                    style_references=ctx["style_text"]
                    or "(none yet — this is the first document)",
                    length_limit=ctx["length_limit"],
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
            "draft_hash": draft_hash(letter),
            "resume_fingerprint": ctx["resume_fp"],
            "references": ctx["ref_names"],
            "word_count": len(letter.split()),
            "generated_at": _now(),
        },
    )


def _str_list(val: Any) -> list[str]:
    if not isinstance(val, list):
        return []
    return [str(item).strip() for item in val if str(item).strip()]


def _normalize_review(raw: dict[str, Any]) -> dict[str, Any]:
    """Coerce LLM review JSON into a safe, predictable schema."""
    score_val = raw.get("overall_score")
    try:
        score = max(0, min(100, int(round(float(score_val)))))
    except (TypeError, ValueError):
        score = 0

    raw_sugs = raw.get("suggestions")
    suggestions: list[dict[str, str]] = []
    if isinstance(raw_sugs, list):
        for item in raw_sugs:
            if not isinstance(item, dict):
                continue
            target = str(item.get("target") or "Draft").strip()
            issue = str(item.get("issue") or "").strip()
            suggestion = str(item.get("suggestion") or "").strip()
            if issue or suggestion:
                suggestions.append(
                    {"target": target, "issue": issue, "suggestion": suggestion}
                )

    return {
        "overall_score": score,
        "summary": str(raw.get("summary") or "").strip(),
        "voice_match": str(raw.get("voice_match") or "").strip(),
        "length_assessment": str(raw.get("length_assessment") or "").strip(),
        "strengths": _str_list(raw.get("strengths")),
        "covered_priorities": _str_list(raw.get("covered_priorities")),
        "missed_priorities": _str_list(raw.get("missed_priorities")),
        "cliches_or_flags": _str_list(raw.get("cliches_or_flags")),
        "suggestions": suggestions,
    }


def _set_review(listing: JobListing, review_payload: dict[str, Any]) -> None:
    letter = dict(listing.cover_letter or {})
    letter["review"] = review_payload
    listing.cover_letter = letter


def _set_revising(listing: JobListing, revising_payload: dict[str, Any]) -> None:
    letter = dict(listing.cover_letter or {})
    letter["revising"] = revising_payload
    listing.cover_letter = letter


def _run_review(session: Session, listing: JobListing) -> None:
    letter = dict(listing.cover_letter or {})
    draft = (letter.get("markdown") or "").strip()
    if not draft:
        _set_review(
            listing,
            {"status": "error", "error": "no cover letter draft to analyze", "analyzed_at": _now()},
        )
        return
    ctx = _letter_context(session, listing)
    if not ctx["description"]:
        _set_review(
            listing,
            {"status": "error", "error": "no job description available — fetch descriptions first", "analyzed_at": _now()},
        )
        return
    if not ctx["resume_text"]:
        _set_review(
            listing,
            {"status": "error", "error": "no resume uploaded — add one in Profile first", "analyzed_at": _now()},
        )
        return

    _set_review(listing, {"status": "running", "started_at": _now()})
    session.add(listing)
    session.commit()

    raw_reply = chat(
        [
            {
                "role": "system",
                "content": "You are a candid hiring manager and writing coach. Return ONLY valid JSON.",
            },
            {
                "role": "user",
                "content": render_prompt(
                    "cover-letter-review",
                    role=listing.title or "the open role",
                    company=listing.company or "the employer",
                    word_count=str(len(draft.split())),
                    length_limit=ctx["length_limit"],
                    draft_text=draft,
                    job_description=ctx["description"][:_MAX_DESC_CHARS],
                    resume_text=ctx["effective_resume"][:_MAX_RESUME_CHARS],
                    style_references=ctx["style_text"]
                    or "(none uploaded yet — evaluate general authenticity and directness)",
                ),
            },
        ],
        temperature=0.2,
        timeout=240.0,
    )

    parsed = _extract_json(raw_reply)
    if parsed is None:
        _set_review(
            listing,
            {
                "status": "error",
                "error": "cover letter review returned unreadable output — try again",
                "analyzed_at": _now(),
            },
        )
        return

    normalized = _normalize_review(parsed)
    normalized.update(
        {
            "status": "done",
            "draft_hash": draft_hash(draft),
            "analyzed_at": _now(),
            "references": ctx["ref_names"],
        }
    )
    _set_review(listing, normalized)


def _format_review_for_revision(review: dict[str, Any] | None) -> str:
    if not review or review.get("status") != "done":
        return "(none)"
    parts: list[str] = []
    if review.get("summary"):
        parts.append(f"Summary: {review['summary']}")
    if review.get("missed_priorities"):
        parts.append("Missed priorities: " + "; ".join(review["missed_priorities"]))
    if review.get("cliches_or_flags"):
        parts.append("Flags/cliches to fix: " + "; ".join(review["cliches_or_flags"]))
    sugs = review.get("suggestions") or []
    if sugs:
        lines = [
            f"- [{s.get('target', 'Draft')}] {s.get('issue', '')} -> {s.get('suggestion', '')}"
            for s in sugs
        ]
        parts.append("Specific suggestions:\n" + "\n".join(lines))
    return "\n".join(parts) or "(none)"


def _run_revise(
    session: Session,
    listing: JobListing,
    instructions: str = "",
    use_review: bool = True,
) -> None:
    letter = dict(listing.cover_letter or {})
    draft = (letter.get("markdown") or "").strip()
    if not draft:
        _set_revising(
            listing,
            {"status": "error", "error": "no cover letter draft to revise", "finished_at": _now()},
        )
        return
    ctx = _letter_context(session, listing)
    if not ctx["description"]:
        _set_revising(
            listing,
            {"status": "error", "error": "no job description available — fetch descriptions first", "finished_at": _now()},
        )
        return
    if not ctx["resume_text"]:
        _set_revising(
            listing,
            {"status": "error", "error": "no resume uploaded — add one in Profile first", "finished_at": _now()},
        )
        return

    clean_notes = instructions.strip()
    review_ctx = _format_review_for_revision(letter.get("review")) if use_review else "(none)"
    _set_revising(
        listing,
        {"status": "running", "started_at": _now(), "instructions": clean_notes},
    )
    session.add(listing)
    session.commit()

    revised = chat(
        [
            {
                "role": "system",
                "content": "You are an expert editor polishing a candidate's cover letter while preserving their authentic voice and hand edits. Output only the revised letter.",
            },
            {
                "role": "user",
                "content": render_prompt(
                    "cover-letter-revise",
                    role=listing.title or "the open role",
                    company=listing.company or "your team",
                    today=ctx["today"],
                    length_limit=ctx["length_limit"],
                    instructions=clean_notes
                    or "Incorporate the review feedback while keeping the candidate's voice and tightening any weak phrasing.",
                    review_feedback=review_ctx,
                    draft_text=draft,
                    job_description=ctx["description"][:_MAX_DESC_CHARS],
                    resume_text=ctx["effective_resume"][:_MAX_RESUME_CHARS],
                    style_references=ctx["style_text"]
                    or "(none uploaded yet — preserve the voice of the current draft)",
                ),
            },
        ],
        temperature=0.35,
        timeout=300.0,
    ).strip()

    if not revised:
        _set_revising(
            listing,
            {"status": "error", "error": "cover letter revision returned empty output", "finished_at": _now()},
        )
        return

    updated = dict(listing.cover_letter or {})
    updated["status"] = "done"
    updated["previous_markdown"] = draft
    updated["markdown"] = revised
    updated["draft_hash"] = draft_hash(revised)
    updated["word_count"] = len(revised.split())
    updated["references"] = ctx["ref_names"]
    updated["revised_at"] = _now()
    updated["revision_notes"] = clean_notes
    updated["revising"] = {"status": "done", "finished_at": _now()}
    listing.cover_letter = updated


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


def review_cover_letter(listing_id: int) -> None:
    """Background entrypoint for non-destructive cover letter review."""
    with Session(engine) as session:
        listing = session.get(JobListing, listing_id)
        if listing is None:
            return
        try:
            _run_review(session, listing)
        except (LLMNotConfigured, LLMError) as exc:
            log.warning("cover letter review failed for listing %s: %s", listing_id, exc)
            _set_review(
                listing,
                {"status": "error", "error": str(exc), "analyzed_at": _now()},
            )
        except Exception as exc:
            log.exception("cover letter review crashed for listing %s", listing_id)
            _set_review(
                listing,
                {"status": "error", "error": f"unexpected: {exc}", "analyzed_at": _now()},
            )
        session.add(listing)
        session.commit()


def revise_cover_letter(
    listing_id: int, instructions: str = "", use_review: bool = True
) -> None:
    """Background entrypoint for guided cover letter revision (preserves
    previous draft for diff + revert)."""
    with Session(engine) as session:
        listing = session.get(JobListing, listing_id)
        if listing is None:
            return
        try:
            _run_revise(session, listing, instructions=instructions, use_review=use_review)
        except (LLMNotConfigured, LLMError) as exc:
            log.warning("cover letter revision failed for listing %s: %s", listing_id, exc)
            _set_revising(
                listing,
                {"status": "error", "error": str(exc), "finished_at": _now()},
            )
        except Exception as exc:
            log.exception("cover letter revision crashed for listing %s", listing_id)
            _set_revising(
                listing,
                {"status": "error", "error": f"unexpected: {exc}", "finished_at": _now()},
            )
        session.add(listing)
        session.commit()
