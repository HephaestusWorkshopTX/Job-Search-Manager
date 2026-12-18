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
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlmodel import Session, select

from app.db import engine
from app.models import JobListing, MaterialKind, UserProfile
from app.services import material_refs
from app.services.ai import LLMError, LLMNotConfigured, chat
from app.services.ai.analysis import _extract_json
from app.services.ai.prompts import render_prompt
from app.services.ai.tailor import (
    DEFAULT_COVER_LETTER_LENGTH,
    _description,
    _length_limit,
    _resume,
    format_do_not_claim,
    format_linked_profile_context,
)

log = logging.getLogger(__name__)

_MAX_DESC_CHARS = 40_000
_MAX_RESUME_CHARS = 40_000
MAX_DRAFT_HISTORY = 3


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def draft_hash(text: str) -> str:
    """Short stable hash of a cover letter body used to tell whether the
    stored review matches the current draft."""
    return hashlib.sha256(text.strip().encode("utf-8")).hexdigest()[:12]


def push_history(
    letter: dict[str, Any], source: str, notes: str = ""
) -> list[dict[str, Any]]:
    """Snapshot the current draft onto the front of `history`, deduplicating
    identical consecutive bodies and capping at MAX_DRAFT_HISTORY (3)."""
    existing = [
        item for item in (letter.get("history") or []) if isinstance(item, dict)
    ]
    current = (letter.get("markdown") or "").strip()
    if not current:
        return existing[:MAX_DRAFT_HISTORY]
    if existing and (existing[0].get("markdown") or "").strip() == current:
        return existing[:MAX_DRAFT_HISTORY]
    review = letter.get("review") or {}
    score = (
        review.get("overall_score")
        if review.get("status") == "done"
        and review.get("draft_hash") == draft_hash(current)
        else None
    )
    entry: dict[str, Any] = {
        "id": uuid.uuid4().hex[:8],
        "markdown": current,
        "source": source,
        "notes": notes.strip(),
        "score": score,
        "word_count": len(current.split()),
        "created_at": (
            letter.get("edited_at")
            or letter.get("revised_at")
            or letter.get("generated_at")
            or _now()
        ),
    }
    return [entry, *existing][:MAX_DRAFT_HISTORY]


def _set_status(listing: JobListing, payload: dict[str, Any]) -> None:
    listing.cover_letter = payload


def _cover_error(listing: JobListing, message: str) -> None:
    existing_history = (listing.cover_letter or {}).get("history") or []
    payload: dict[str, Any] = {
        "status": "error",
        "error": message,
        "generated_at": _now(),
    }
    if existing_history:
        payload["history"] = existing_history[:MAX_DRAFT_HISTORY]
    _set_status(listing, payload)


def _format_style_rules(rules: list[str] | None) -> str:
    cleaned = [str(r).strip() for r in (rules or []) if str(r).strip()]
    if not cleaned:
        return "(none pinned yet)"
    return "\n".join(f"- {r}" for r in cleaned)


def _format_match_context(listing: JobListing) -> tuple[str, bool]:
    """Summarize the listing's preliminary match score/breakdown (including
    fit flags) and full LLM match report (matched/partial/missing requirements
    and relevant resume items) so the cover letter anchors on verified
    strengths and never claims missing requirements."""
    sections: list[str] = []

    breakdown = listing.match_breakdown if isinstance(listing.match_breakdown, dict) else {}
    score = listing.match_score if listing.match_score is not None else breakdown.get("score")
    if score is not None or breakdown:
        parts: list[str] = []
        if score is not None:
            parts.append(f"overall {float(score):.1f}/100")
        for key, label in (("domain", "domain"), ("semantic", "semantic"), ("keywords", "keywords")):
            val = breakdown.get(key)
            if val is not None:
                parts.append(f"{label} {float(val):.0f}")
        prelim_lines = ["Preliminary match: " + (", ".join(parts) if parts else "scored")]
        fit_flags = breakdown.get("fit_flags") or []
        warn_flags = [
            str(f.get("label") or f.get("code") or "").strip()
            for f in fit_flags
            if isinstance(f, dict) and f.get("tone") != "good"
        ]
        good_flags = [
            str(f.get("label") or f.get("code") or "").strip()
            for f in fit_flags
            if isinstance(f, dict) and f.get("tone") == "good"
        ]
        warn_flags = [x for x in warn_flags if x]
        good_flags = [x for x in good_flags if x]
        if good_flags:
            prelim_lines.append("Positive preliminary signals: " + "; ".join(good_flags))
        if warn_flags:
            prelim_lines.append(
                "Preliminary fit warnings (gaps — DO NOT claim these): "
                + "; ".join(warn_flags)
            )
        sections.append("\n".join(prelim_lines))

    analysis = listing.match_analysis if isinstance(listing.match_analysis, dict) else {}
    used_report = analysis.get("status") == "done"
    if used_report:
        report_lines: list[str] = []
        fit_score = analysis.get("fit_score")
        summary = str(analysis.get("summary") or "").strip()
        header = "Skill Match Report"
        if fit_score is not None:
            header += f" (fit score: {fit_score}/100)"
        report_lines.append(header + ":")
        if summary:
            report_lines.append(f"Summary: {summary}")

        reqs = [r for r in (analysis.get("requirements") or []) if isinstance(r, dict)]
        matched = [r for r in reqs if r.get("verdict") == "matched"]
        partial = [r for r in reqs if r.get("verdict") == "partial"]
        missing = [r for r in reqs if r.get("verdict") == "missing"]

        if matched:
            report_lines.append("Verified matches (anchor the letter on these real strengths):")
            for r in matched[:8]:
                req_text = str(r.get("text") or r.get("requirement") or "").strip()
                ev = str(r.get("evidence") or "").strip()
                if req_text:
                    report_lines.append(f"- {req_text}" + (f" — Evidence: {ev}" if ev else ""))
        if partial:
            report_lines.append(
                "Partial / adjacent matches (frame honestly as transferable — NEVER overstate):"
            )
            for r in partial[:6]:
                req_text = str(r.get("text") or r.get("requirement") or "").strip()
                ev = str(r.get("evidence") or "").strip()
                if req_text:
                    report_lines.append(f"- {req_text}" + (f" — Evidence: {ev}" if ev else ""))
        if missing:
            report_lines.append(
                "Missing requirements (DO NOT claim, imply, or stretch to cover these):"
            )
            for r in missing[:8]:
                req_text = str(r.get("text") or r.get("requirement") or "").strip()
                if req_text:
                    report_lines.append(f"- {req_text}")

        used_items = [
            str(it.get("text") or "").strip()
            for it in (analysis.get("resume_items") or [])
            if isinstance(it, dict) and it.get("verdict") == "used" and str(it.get("text") or "").strip()
        ]
        if used_items:
            report_lines.append("Most relevant resume highlights identified:")
            for item in used_items[:6]:
                report_lines.append(f"- {item}")

        sections.append("\n".join(report_lines))

    if not sections:
        return "(no preliminary match or match report available yet)", False
    return "\n\n".join(sections), used_report


def _letter_context(session: Session, listing: JobListing) -> dict[str, Any]:
    """Gather shared job/resume/style context for cover letter generation,
    review, and revision."""
    description = _description(session, listing)
    resume_text, resume_fp = _resume(session)
    style_text, ref_names = material_refs.style_references_with_names(
        session, MaterialKind.COVER_LETTER, listing=listing
    )
    profile = session.exec(select(UserProfile).order_by(UserProfile.id)).first()
    style_rules = list(profile.cover_letter_style_rules or []) if profile else []
    tailored = listing.tailored_resume or {}
    effective_resume = (
        tailored.get("markdown")
        if tailored.get("status") == "done" and tailored.get("markdown")
        else resume_text
    )
    today = datetime.now(timezone.utc).strftime("%B %d, %Y").replace(" 0", " ")
    match_context, used_match_report = _format_match_context(listing)
    return {
        "description": description,
        "resume_text": resume_text,
        "effective_resume": effective_resume,
        "resume_fp": resume_fp,
        "style_text": style_text,
        "ref_names": ref_names,
        "style_rules": style_rules,
        "style_rules_text": _format_style_rules(style_rules),
        "do_not_claim_text": format_do_not_claim(profile),
        "linked_context": format_linked_profile_context(profile),
        "match_context": match_context,
        "used_match_report": used_match_report,
        "today": today,
        "length_limit": _length_limit(
            session, "cover_letter_length_limit", DEFAULT_COVER_LETTER_LENGTH
        ),
    }


def _extract_voice_profile(style_text: str) -> str:
    """Distill observable voice mechanics from the candidate's past cover
    letters so the writer mirrors their real cadence instead of corporate
    boilerplate."""
    if not style_text.strip():
        return ""
    try:
        return chat(
            [
                {
                    "role": "system",
                    "content": "You are a sharp literary editor studying an author's real writing voice. Output only concise bullet observations.",
                },
                {
                    "role": "user",
                    "content": render_prompt(
                        "cover-letter-voice", style_references=style_text
                    ),
                },
            ],
            temperature=0.2,
            timeout=180.0,
        ).strip()
    except (LLMError, LLMNotConfigured) as exc:
        log.warning("voice profile extraction skipped: %s", exc)
        return ""


def _run(session: Session, listing: JobListing) -> None:
    prior_letter = dict(listing.cover_letter or {})
    history = (
        push_history(
            prior_letter,
            source="revised" if prior_letter.get("revised_at") else "edited" if prior_letter.get("edited_at") else "generated",
            notes=str(prior_letter.get("revision_notes") or ""),
        )
        if prior_letter.get("status") == "done" and prior_letter.get("markdown")
        else [
            item
            for item in (prior_letter.get("history") or [])
            if isinstance(item, dict)
        ][:MAX_DRAFT_HISTORY]
    )

    ctx = _letter_context(session, listing)
    if not ctx["description"]:
        _cover_error(
            listing, "no job description available — fetch descriptions first"
        )
        return
    if not ctx["resume_text"]:
        _cover_error(listing, "no resume uploaded — add one in Profile first")
        return

    voice_profile = ""
    if ctx["style_text"]:
        _set_status(
            listing,
            {
                "status": "running",
                "stage": "studying_voice",
                "started_at": _now(),
                "history": history,
            },
        )
        session.add(listing)
        session.commit()
        voice_profile = _extract_voice_profile(ctx["style_text"])

    _set_status(
        listing,
        {
            "status": "running",
            "stage": "writing",
            "started_at": _now(),
            "history": history,
        },
    )
    session.add(listing)
    session.commit()

    letter = chat(
        [
            {
                "role": "system",
                "content": "You ghostwrite cover letters so they sound unmistakably like the specific candidate in their own writing samples — strictly truthful to their resume, with zero overstatement or invented experience. Output only the letter.",
            },
            {
                "role": "user",
                "content": render_prompt(
                    "cover-letter",
                    role=listing.title or "the open role",
                    company=listing.company or "your team",
                    today=ctx["today"],
                    voice_profile=voice_profile
                    or "(no past letters uploaded yet — write plainly, warmly, and concretely with zero corporate clichés)",
                    style_rules=ctx["style_rules_text"],
                    do_not_claim=ctx["do_not_claim_text"],
                    match_context=ctx["match_context"],
                    job_description=ctx["description"][:_MAX_DESC_CHARS],
                    resume_text=ctx["effective_resume"][:_MAX_RESUME_CHARS],
                    linked_context=ctx["linked_context"],
                    style_references=ctx["style_text"]
                    or "(none yet — this is the first document)",
                    length_limit=ctx["length_limit"],
                ),
            },
        ],
        temperature=0.48,
        timeout=300.0,
    ).strip()

    if not letter:
        _cover_error(listing, "cover letter generation returned empty output")
        return

    payload: dict[str, Any] = {
        "status": "done",
        "markdown": letter,
        "draft_hash": draft_hash(letter),
        "resume_fingerprint": ctx["resume_fp"],
        "references": ctx["ref_names"],
        "voice_profile": voice_profile or None,
        "used_match_report": ctx["used_match_report"],
        "word_count": len(letter.split()),
        "generated_at": _now(),
        "history": history,
    }
    if history:
        payload["previous_markdown"] = history[0]["markdown"]
    _set_status(listing, payload)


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
                    style_rules=ctx["style_rules_text"],
                    do_not_claim=ctx["do_not_claim_text"],
                    match_context=ctx["match_context"],
                    draft_text=draft,
                    job_description=ctx["description"][:_MAX_DESC_CHARS],
                    resume_text=ctx["effective_resume"][:_MAX_RESUME_CHARS],
                    linked_context=ctx["linked_context"],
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
    """Format every actionable critique from the latest draft analysis into a
    strict checklist so AI revisions actually resolve voice, length, flag, gap,
    and paragraph-level issues instead of making cosmetic tweaks."""
    if not review or review.get("status") != "done":
        return "(none)"
    parts: list[str] = []
    score = review.get("overall_score")
    if review.get("summary"):
        prefix = f"Overall verdict ({score}/100): " if score is not None else "Overall verdict: "
        parts.append(f"{prefix}{review['summary']}")
    if review.get("voice_match"):
        parts.append(f"Voice critique to fix: {review['voice_match']}")
    if review.get("length_assessment"):
        parts.append(f"Length & pacing critique to fix: {review['length_assessment']}")
    flags = [str(f).strip() for f in (review.get("cliches_or_flags") or []) if str(f).strip()]
    if flags:
        parts.append(
            "Flags, clichés, or overstatements to ELIMINATE (fix every item):\n"
            + "\n".join(f"{i}. {item}" for i, item in enumerate(flags, 1))
        )
    missed = [str(m).strip() for m in (review.get("missed_priorities") or []) if str(m).strip()]
    if missed:
        parts.append(
            "Missed job priorities to WEAVE IN truthfully (only using resume / linked evidence):\n"
            + "\n".join(f"{i}. {item}" for i, item in enumerate(missed, 1))
        )
    sugs = [s for s in (review.get("suggestions") or []) if isinstance(s, dict)]
    if sugs:
        lines = [
            f"{i}. [{s.get('target', 'Draft')}] Problem: {s.get('issue', '')} | Required change: {s.get('suggestion', '')}"
            for i, s in enumerate(sugs, 1)
        ]
        parts.append("Specific paragraph edits to apply (execute every item):\n" + "\n".join(lines))
    keep = [
        str(x).strip()
        for x in [*(review.get("strengths") or []), *(review.get("covered_priorities") or [])]
        if str(x).strip()
    ]
    if keep:
        parts.append("Already working well (preserve while editing): " + "; ".join(keep))
    return "\n\n".join(parts) or "(none)"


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

    voice_profile = str(letter.get("voice_profile") or "").strip()
    revised = chat(
        [
            {
                "role": "system",
                "content": "You are a sharp, decisive editor revising a candidate's cover letter so every critique item is genuinely resolved while sounding unmistakably like the candidate. Output only the revised letter.",
            },
            {
                "role": "user",
                "content": render_prompt(
                    "cover-letter-revise",
                    role=listing.title or "the open role",
                    company=listing.company or "your team",
                    today=ctx["today"],
                    length_limit=ctx["length_limit"],
                    voice_profile=voice_profile
                    or "(preserve the natural, direct cadence of the candidate's past letters and current draft)",
                    style_rules=ctx["style_rules_text"],
                    do_not_claim=ctx["do_not_claim_text"],
                    match_context=ctx["match_context"],
                    instructions=clean_notes
                    or "Execute every item in the Draft Analysis checklist below cleanly and decisively.",
                    review_feedback=review_ctx,
                    draft_text=draft,
                    job_description=ctx["description"][:_MAX_DESC_CHARS],
                    resume_text=ctx["effective_resume"][:_MAX_RESUME_CHARS],
                    linked_context=ctx["linked_context"],
                    style_references=ctx["style_text"]
                    or "(none uploaded yet — preserve the voice of the current draft)",
                ),
            },
        ],
        temperature=0.4,
        timeout=300.0,
    ).strip()

    if not revised:
        _set_revising(
            listing,
            {"status": "error", "error": "cover letter revision returned empty output", "finished_at": _now()},
        )
        return

    updated = dict(listing.cover_letter or {})
    history = push_history(
        updated,
        source="edited" if updated.get("edited_at") else "revised" if updated.get("revised_at") else "generated",
        notes=str(updated.get("revision_notes") or ""),
    )
    updated["status"] = "done"
    updated["history"] = history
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
