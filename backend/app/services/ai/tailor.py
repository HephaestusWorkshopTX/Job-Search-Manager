"""Tailored resume generation for a job listing — two phases.

Phase 1 (plan): the listing's match_analysis supplies the partial/missing
requirements; an LLM proposes a short list of surgical, truthful changes
("emphasize this bullet", "add Python to skills"). The plan lands on
JobListing.tailored_resume as status="review" for the user to approve,
decline, or edit — Ancestry-style.

Phase 2 (apply): the user-approved change list (possibly hand-edited) is
fed to the writer prompt, which applies ONLY those changes. Result is
status="done" with Markdown; PDF rendering happens at request time
(services.resume_pdf).
"""

import json
import logging
import re
from datetime import datetime, timezone
from typing import Any

from sqlmodel import Session, select

from app.db import engine
from app.models import JobListing, MaterialKind, UserProfile
from app.services import material_refs
from app.services.ai import LLMError, LLMNotConfigured, chat
from app.services.ai.analysis import _extract_json, _run_listing_analysis
from app.services.ai.prompts import render_prompt
from app.services.resume import resume_fingerprint

log = logging.getLogger(__name__)

_MAX_DESC_CHARS = 40_000
_MAX_RESUME_CHARS = 40_000
_MAX_CHANGES = 12

_EMAIL_OR_PHONE_RE = re.compile(r"@|\(\d{3}\)|\d{3}[-. ]\d{3}[-. ]\d{4}")
_CONTACT_LINE_RE = re.compile(r"@|\(\d{3}\)|\d{3}[-. ]\d{3}[-. ]\d{4}")
_SECTION_RE = re.compile(
    r"^\s*(professional summary|summary|experience|work experience|education|"
    r"skills|technical skills|selected publications|publications)\b",
    re.IGNORECASE,
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _set_status(listing: JobListing, payload: dict[str, Any]) -> None:
    listing.tailored_resume = payload


# ─── Contact-info repair ─────────────────────────────────────────────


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


_LINK_LINE_RE = re.compile(
    r"https?://|linkedin\.com|github\.com|[\w-]+\.(?:com|ee|io|dev|me|org)/\S+",
    re.IGNORECASE,
)


def _contact_block(resume_text: str) -> list[str]:
    """The header's contact line plus any trailing link/location lines."""
    header = _header_lines(resume_text)
    for i, line in enumerate(header):
        if _CONTACT_LINE_RE.search(line):
            block = [line]
            for nxt in header[i + 1 :]:
                if len(nxt) <= 60 or (len(nxt) <= 140 and _LINK_LINE_RE.search(nxt)):
                    block.append(nxt)
                else:
                    break
            return block
    return []


def _header_bounds(lines: list[str]) -> int:
    """Index of the first section heading or horizontal rule in Markdown."""
    for i, line in enumerate(lines):
        s = line.strip()
        if (
            s.startswith("##")
            or re.match(r"^ {0,3}([-*_])(\s*\1){2,}\s*$", line)
            or _SECTION_RE.match(s)
        ):
            return i
    return min(len(lines), 6)


def _strip_md_emphasis(line: str) -> str:
    return re.sub(r"[*_`#]", "", line).strip()


def _is_tagline_line(line: str) -> bool:
    """Short non-contact, non-location title/tagline line (e.g.
    'Role A | Role B | Role C' or 'Role A • Role B')."""
    plain = _strip_md_emphasis(line)
    if not plain or len(plain) > 120:
        return False
    if _CONTACT_LINE_RE.search(plain) or _LINK_LINE_RE.search(plain):
        return False
    # Prose sentences (summary paragraphs) end with periods or are long.
    if plain.endswith(".") and len(plain) > 60:
        return False
    return True


def _ensure_contact_info(markdown: str, resume_text: str) -> str:
    """Reinsert missing source contact/link lines in the resume header.

    Models reliably keep the name and tagline but often drop phone,
    email, or portfolio/profile links — or leave only a bare location
    line. Preserves the Name → Tagline → Contact → Links positional
    order so template header styles map to the right lines, and drops
    any standalone location line already contained in the restored
    contact block.
    """
    contact = _contact_block(resume_text)
    if not contact:
        return markdown

    lines = markdown.splitlines()
    if not lines:
        return markdown
    head_end = _header_bounds(lines)
    header_slice = lines[:head_end]
    header_text = "\n".join(header_slice)

    # Determine which contact lines are missing from the Markdown header.
    missing: list[str] = []
    has_email_or_phone = bool(_EMAIL_OR_PHONE_RE.search(header_text))
    for cline in contact:
        if _CONTACT_LINE_RE.search(cline):
            if not has_email_or_phone:
                missing.append(cline)
        elif _LINK_LINE_RE.search(cline):
            # Restore link line if none of its URL/domain tokens appear.
            tokens = _LINK_LINE_RE.findall(cline)
            if not any(tok.lower() in header_text.lower() for tok in tokens):
                missing.append(cline)
        else:
            # Location line — restore only if not already present.
            if cline.lower() not in header_text.lower():
                missing.append(cline)

    if not missing:
        return markdown

    missing_joined = " ".join(missing).lower()
    # Find where to splice inside header_slice: after name (first non-empty
    # line) and any tagline line that matches the source header's tagline.
    new_header: list[str] = []
    inserted = False
    name_seen = False
    src_header = _header_lines(resume_text)
    src_has_tagline = len(src_header) >= 2 and not _CONTACT_LINE_RE.search(
        src_header[1]
    )

    for idx, raw in enumerate(header_slice):
        s = raw.strip()
        if not s:
            if not inserted and name_seen:
                new_header.extend(missing)
                inserted = True
            new_header.append(raw)
            continue
        if not name_seen:
            new_header.append(raw)
            name_seen = True
            continue
        plain = _strip_md_emphasis(s)
        # Drop bare location line if the restored contact lines already include it.
        if plain and plain.lower() in missing_joined and not _CONTACT_LINE_RE.search(plain):
            continue
        if not inserted and src_has_tagline and _is_tagline_line(s):
            new_header.append(raw)
            new_header.extend(missing)
            inserted = True
            continue
        if not inserted:
            new_header.extend(missing)
            inserted = True
        new_header.append(raw)

    if not inserted:
        new_header.extend(missing)

    return "\n".join(new_header + lines[head_end:])


# ─── Shared inputs ───────────────────────────────────────────────────


_XML_ARTIFACT_LINE_RE = re.compile(r"^\s*100000\s*$")


def _strip_extraction_noise(raw_text: str) -> str:
    """Drop stray shape-width lines ('100000') that older docx text
    extracts left in stored resume_text without removing real content."""
    return "\n".join(
        line for line in raw_text.splitlines() if not _XML_ARTIFACT_LINE_RE.match(line)
    ).strip()


def _resume(session: Session) -> tuple[str, str]:
    """(full resume text, canonical fingerprint) — writer prompts need the
    real contact info, employers, dates, and section headings intact
    (clean_resume_text strips those for similarity scoring), while the
    fingerprint MUST use the exact same `resume_fingerprint(profile.resume_text)`
    as UserProfile.resume_fingerprint and match_analysis so generated
    resumes/cover letters never falsely read as stale."""
    profile = session.exec(select(UserProfile)).first()
    source = (profile.resume_text or "") if profile else ""
    raw = _strip_extraction_noise(source)
    return raw, resume_fingerprint(source)


DEFAULT_RESUME_LENGTH = "2 pages"
DEFAULT_COVER_LETTER_LENGTH = "275 words"


def _length_limit(session: Session, field: str, default: str) -> str:
    """Profile-configured generation length target, or the default."""
    profile = session.exec(select(UserProfile)).first()
    value = (getattr(profile, field, None) or "").strip() if profile else ""
    return value or default


def format_do_not_claim(profile: UserProfile | None) -> str:
    """Format `profile.missing_skills` ('Skills you don't have' / 'I didn't do
    this') into a deduplicated hard-constraint list for cover-letter and
    tailored-resume prompts."""
    if profile is None:
        return "(none recorded yet)"
    seen: set[str] = set()
    items: list[str] = []
    for raw in list(profile.missing_skills or []):
        phrase = " ".join(str(raw).split())
        key = phrase.lower()
        if phrase and key not in seen:
            seen.add(key)
            items.append(phrase)
    if not items:
        return "(none recorded yet)"
    return "\n".join(f"- {item}" for item in items)


def format_linked_profile_context(profile: UserProfile | None) -> str:
    """Format enabled fetched resume-link summaries (publications, Linktree,
    GitHub, portfolio) for tailored-resume and cover-letter prompts."""
    if profile is None:
        return "(none extracted yet)"
    from app.services.resume_links import format_linked_context

    return format_linked_context(profile) or "(none extracted yet)"


def _description(session: Session, listing: JobListing) -> str | None:
    """Cleaned listing description, fetching the posting page as a fallback
    and caching the text on the row (same rule as match analysis)."""
    from app.services.jobsources.jobtext import clean_job_description

    if listing.description:
        return clean_job_description(listing.description)[:_MAX_DESC_CHARS]
    if not listing.url:
        return None
    from app.services.jobsources.fetch_page import fetch_posting_text

    fetched = fetch_posting_text(listing.url)
    if not fetched:
        return None
    listing.description = clean_job_description(fetched)[:_MAX_DESC_CHARS]
    session.add(listing)
    session.commit()
    return listing.description


def _gaps(listing: JobListing) -> list[dict[str, Any]]:
    """Partial/missing requirements from a completed match analysis —
    the gaps the plan is allowed to address."""
    analysis = listing.match_analysis or {}
    if analysis.get("status") != "done":
        return []
    return [
        {
            "text": r.get("text"),
            "verdict": r.get("verdict"),
            "category": r.get("category"),
        }
        for r in analysis.get("requirements") or []
        if isinstance(r, dict) and r.get("verdict") in ("partial", "missing")
    ]


def _error(listing: JobListing, message: str) -> None:
    _set_status(
        listing,
        {"status": "error", "error": message, "generated_at": _now()},
    )


# ─── Phase 1: propose changes ────────────────────────────────────────


def _normalize_list(raw: Any, id_prefix: str) -> list[dict[str, str]]:
    """Coerce LLM plan output into stable {id, requirement, action,
    summary, detail} dicts. Drops malformed entries, caps the count."""
    out: list[dict[str, str]] = []
    for i, c in enumerate(raw or []):
        if not isinstance(c, dict):
            continue
        detail = str(c.get("detail") or "").strip()
        summary = str(c.get("summary") or "").strip()
        if not detail and not summary:
            continue
        out.append(
            {
                "id": f"{id_prefix}{i + 1}",
                "requirement": str(c.get("requirement") or "").strip(),
                "action": str(c.get("action") or "other").strip(),
                "summary": summary or detail[:80],
                "detail": detail or summary,
            }
        )
        if len(out) >= _MAX_CHANGES:
            break
    return out


def _run_plan(session: Session, listing: JobListing) -> None:
    description = _description(session, listing)
    resume_text, resume_fp = _resume(session)
    if not description:
        _error(listing, "no job description available — fetch descriptions first")
        return
    if not resume_text:
        _error(listing, "no resume uploaded — add one in Profile first")
        return

    # The plan is gap-driven: make sure match analysis has run.
    if (listing.match_analysis or {}).get("status") != "done":
        _set_status(listing, {"status": "running", "stage": "analyzing", "started_at": _now()})
        session.add(listing)
        session.commit()
        _run_listing_analysis(session, listing)
        session.refresh(listing)
    if (listing.match_analysis or {}).get("status") != "done":
        _error(
            listing,
            "match analysis unavailable — run 'Run match analysis' first",
        )
        return

    gaps = _gaps(listing)
    _set_status(listing, {"status": "running", "stage": "planning", "started_at": _now()})
    session.add(listing)
    session.commit()

    profile = session.exec(select(UserProfile).order_by(UserProfile.id)).first()
    plan_text = chat(
        [
            {
                "role": "system",
                "content": "You output only valid JSON.",
            },
            {
                "role": "user",
                "content": render_prompt(
                    "tailored-plan",
                    job_description=description,
                    resume_text=resume_text[:_MAX_RESUME_CHARS],
                    linked_context=format_linked_profile_context(profile),
                    gaps_json=json.dumps(gaps, indent=2),
                    do_not_claim=format_do_not_claim(profile),
                ),
            },
        ],
        temperature=0.2,
        timeout=300.0,
    )
    parsed = _extract_json(plan_text) or {}
    changes = _normalize_list(parsed.get("changes"), "c")
    structural = _normalize_list(parsed.get("structural"), "s")
    notes = str(parsed.get("notes") or "").strip() if isinstance(parsed, dict) else ""

    _set_status(
        listing,
        {
            "status": "review",
            "plan": {
                "changes": changes,
                "structural": structural,
                "notes": notes,
                "gap_count": len(gaps),
            },
            "resume_fingerprint": resume_fp,
            "generated_at": _now(),
        },
    )


# ─── Phase 2: apply approved changes ─────────────────────────────────


def _sanitize_list(changes: Any, id_prefix: str) -> list[dict[str, str]]:
    """Validate user-submitted changes (possibly hand-edited) before they
    become writer instructions. Keeps the fields the prompt needs."""
    out: list[dict[str, str]] = []
    for c in changes or []:
        if not isinstance(c, dict):
            continue
        detail = str(c.get("detail") or "").strip()
        if not detail:
            continue
        out.append(
            {
                "id": str(c.get("id") or f"{id_prefix}{len(out) + 1}"),
                "requirement": str(c.get("requirement") or "").strip(),
                "action": str(c.get("action") or "other").strip(),
                "summary": str(c.get("summary") or "").strip(),
                "detail": detail,
            }
        )
        if len(out) >= _MAX_CHANGES:
            break
    return out


def _measure_pages(
    session: Session, markdown: str
) -> int | None:
    """Render markdown → .docx → .pdf to measure real page count when a
    .docx master and LibreOffice are available, else None."""
    from app.services import resume_docx, resume_pdf, resume_style

    profile = session.exec(select(UserProfile)).first()
    template = resume_docx.template_path(profile)
    if (
        template is None
        or template.suffix.lower() != ".docx"
        or not resume_pdf.libreoffice_available()
    ):
        return None
    try:
        ruleset = resume_style.ruleset_for(template)
        docx_bytes = resume_docx.markdown_to_docx(
            markdown, template, ruleset=ruleset
        )
        pdf_bytes = resume_pdf.docx_to_pdf(docx_bytes)
        return resume_pdf.pdf_page_count(pdf_bytes)
    except Exception as exc:
        log.warning("Page-count verification skipped: %s", exc)
        return None


def _run_apply(
    session: Session,
    listing: JobListing,
    approved: list[dict[str, str]],
    approved_structural: list[dict[str, str]],
) -> None:
    description = _description(session, listing)
    resume_text, resume_fp = _resume(session)
    if not description:
        _error(listing, "no job description available — fetch descriptions first")
        return
    if not resume_text:
        _error(listing, "no resume uploaded — add one in Profile first")
        return

    _set_status(listing, {"status": "running", "stage": "writing", "started_at": _now()})
    session.add(listing)
    session.commit()

    profile = session.exec(select(UserProfile).order_by(UserProfile.id)).first()
    length_limit = _length_limit(
        session, "resume_length_limit", DEFAULT_RESUME_LENGTH
    )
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
                    linked_context=format_linked_profile_context(profile),
                    job_description=description,
                    approved_changes=json.dumps(approved, indent=2),
                    approved_structural=json.dumps(approved_structural, indent=2),
                    do_not_claim=format_do_not_claim(profile),
                    style_references=material_refs.style_references(
                        session, MaterialKind.RESUME, listing=listing
                    )
                    or "(none yet — this is the first document)",
                    length_limit=length_limit,
                ),
            },
        ],
        temperature=0.3,
        timeout=300.0,
    ).strip()

    if not markdown:
        _error(listing, "resume generation returned empty output")
        return

    markdown = _ensure_contact_info(markdown, resume_text)

    # Verify structural preservation (header contact/links/location and
    # every entry's title, company/org, dates, and location). If any
    # source elements were dropped, run one targeted repair pass.
    from app.services.resume_integrity import check_structural_preservation

    integrity = check_structural_preservation(resume_text, markdown)
    if not integrity.ok:
        log.info(
            "Tailored resume for listing %s dropped %d structural element(s); "
            "running repair pass",
            listing.id,
            len(integrity.missing),
        )
        repaired = chat(
            [
                {
                    "role": "system",
                    "content": "You are an expert resume editor. Output only the repaired resume in Markdown.",
                },
                {
                    "role": "user",
                    "content": (
                        "The tailored resume below dropped required structural "
                        "elements from the original resume. Restore EVERY missing "
                        "element listed below (exact header contact/links/"
                        "location, job titles, companies/schools, date ranges, and "
                        "city/state locations verbatim; a missing header tagline "
                        "may be tailored to fit the target role) while keeping all "
                        "tailored bullet wording intact. Output ONLY the Markdown.\n\n"
                        f"Missing structural elements:\n{integrity.summary()}\n\n"
                        f"Original resume:\n{resume_text[:_MAX_RESUME_CHARS]}\n\n"
                        f"Tailored resume to repair:\n{markdown}"
                    ),
                },
            ],
            temperature=0.2,
            timeout=300.0,
        ).strip()
        if repaired:
            repaired = _ensure_contact_info(repaired, resume_text)
            repaired_integrity = check_structural_preservation(
                resume_text, repaired
            )
            if len(repaired_integrity.missing) <= len(integrity.missing):
                markdown = repaired
                integrity = repaired_integrity

    # Verify rendered page count against the target length limit when a
    # .docx master and LibreOffice are available; if it overflows, run
    # one targeted tightening pass so the finished resume fits without
    # sacrificing structural metadata.
    from app.services.resume_pdf import parse_target_pages

    target_pages = parse_target_pages(length_limit)
    page_count = _measure_pages(session, markdown) if target_pages else None
    if target_pages and page_count is not None and page_count > target_pages:
        log.info(
            "Tailored resume for listing %s rendered to %d pages (target %d); "
            "running tightening pass",
            listing.id,
            page_count,
            target_pages,
        )
        tightened = chat(
            [
                {
                    "role": "system",
                    "content": "You are an expert resume editor. Output only the tightened resume in Markdown.",
                },
                {
                    "role": "user",
                    "content": (
                        f"The tailored resume below rendered to {page_count} pages, "
                        f"which exceeds the {length_limit} limit. Tighten bullet "
                        "phrasing so it fits comfortably within "
                        f"{target_pages} page(s). You MUST keep the exact name, "
                        "contact info, links, section structure, and EVERY entry's "
                        "job title, company/institution, city/state location, and "
                        "date range verbatim. Output ONLY the Markdown.\n\n"
                        f"{markdown}"
                    ),
                },
            ],
            temperature=0.2,
            timeout=300.0,
        ).strip()
        if tightened:
            tightened = _ensure_contact_info(tightened, resume_text)
            tightened_integrity = check_structural_preservation(
                resume_text, tightened
            )
            if len(tightened_integrity.missing) <= len(integrity.missing):
                markdown = tightened
                integrity = tightened_integrity
                page_count = _measure_pages(session, markdown)
            else:
                log.warning(
                    "Tightening pass for listing %s dropped %d structural "
                    "element(s); keeping structurally intact version",
                    listing.id,
                    len(tightened_integrity.missing) - len(integrity.missing),
                )

    payload: dict[str, Any] = {
        "status": "done",
        "markdown": markdown,
        "applied_changes": approved + approved_structural,
        "resume_fingerprint": resume_fp,
        "integrity": integrity.as_dict(),
        "generated_at": _now(),
    }
    if page_count is not None:
        payload["page_count"] = page_count
    _set_status(listing, payload)


# ─── Background entrypoints ──────────────────────────────────────────


def _background(listing_id: int, work) -> None:
    """Owns its session, never raises — shared by both phases."""
    with Session(engine) as session:
        listing = session.get(JobListing, listing_id)
        if listing is None:
            return
        try:
            work(session, listing)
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


def generate_tailored_resume(listing_id: int) -> None:
    """Phase 1 entrypoint — propose changes for review."""
    _background(listing_id, _run_plan)


def apply_tailored_resume(
    listing_id: int,
    changes: list[dict[str, Any]],
    structural: list[dict[str, Any]] | None = None,
) -> None:
    """Phase 2 entrypoint — apply the user-approved change lists."""
    approved = _sanitize_list(changes, "c")
    approved_structural = _sanitize_list(structural, "s")

    def work(session: Session, listing: JobListing) -> None:
        if not approved and not approved_structural:
            _error(listing, "no changes selected — approve at least one")
            return
        _run_apply(session, listing, approved, approved_structural)

    _background(listing_id, work)
