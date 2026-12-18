"""Retrieve past application materials as style/content references for
tailored document generation.

The materials library (application_material) compounds over time:
every uploaded/imported resume or cover letter becomes a voice sample
the generators can learn from. Retrieval prefers real user-written
documents over generated ones, rewards role/company relevance to the
target listing, and always excludes materials generated *for* that
listing so a resume can't reference itself.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone

from sqlmodel import Session, select

from app.models import (
    ApplicationMaterial,
    JobListing,
    MaterialKind,
    MaterialOrigin,
)

_MAX_REFS = 3
_CHARS_PER_REF = 1500
_COVER_LETTER_CHARS_PER_REF = 3600
_MIN_TEXT_CHARS = 200
# Real sent documents outrank generated drafts as voice samples.
_ORIGIN_RANK = {
    MaterialOrigin.UPLOADED: 0,
    MaterialOrigin.IMPORTED: 0,
    MaterialOrigin.GENERATED: 1,
}
_TOKEN_RE = re.compile(r"[a-z0-9]+")
_SALUTATION_RE = re.compile(r"^dear\b", re.IGNORECASE)


def _excerpt_preserving_edges(text: str, max_chars: int = _CHARS_PER_REF) -> str:
    """Return `text` intact when within `max_chars`; otherwise keep the
    opening paragraphs AND the closing/sign-off paragraphs so voice studies
    always see how the author opens AND closes a letter."""
    cleaned = text.strip()
    if len(cleaned) <= max_chars:
        return cleaned
    tail_budget = min(700, max_chars // 4)
    head_budget = max_chars - tail_budget - 12
    head = cleaned[:head_budget]
    # Trim head cleanly at a paragraph or sentence boundary when possible.
    para_break = head.rfind("\n")
    if para_break > head_budget // 2:
        head = head[:para_break].rstrip()
    tail = cleaned[-tail_budget:]
    tail_break = tail.find("\n")
    if 0 < tail_break < tail_budget // 2:
        tail = tail[tail_break + 1 :].lstrip()
    return f"{head}\n[...]\n{tail}"


def _tokens(text: str | None) -> set[str]:
    return {t for t in _TOKEN_RE.findall((text or "").lower()) if len(t) >= 3}


def _looks_like_cover_letter(material: ApplicationMaterial) -> bool:
    """Detect cover letters even if an older upload landed with kind=RESUME."""
    if "cover" in (material.filename or "").lower():
        return True
    non_empty = [l.strip() for l in (material.text or "").splitlines() if l.strip()]
    return any(_SALUTATION_RE.match(line) for line in non_empty[:12])


def _relevance(material: ApplicationMaterial, listing: JobListing | None) -> int:
    if listing is None:
        return 0
    target = _tokens(
        f"{listing.company or ''} {listing.title or ''} {(listing.description or '')[:1200]}"
    )
    if not target:
        return 0
    meta_tokens = _tokens(
        f"{material.role or ''} {material.company or ''} {material.filename or ''}"
    )
    body_tokens = _tokens((material.text or "")[:2000])
    # Weight filename/role/company matches higher than incidental body words.
    return 3 * len(target & meta_tokens) + len(target & body_tokens)


def style_references_with_names(
    session: Session,
    kind: MaterialKind,
    listing: JobListing | None = None,
    limit: int = _MAX_REFS,
) -> tuple[str, list[str]]:
    """Return (formatted prompt block, list of reference filenames) for
    the most relevant past materials of `kind`."""
    rows = session.exec(
        select(ApplicationMaterial).where(ApplicationMaterial.text != "")
    ).all()
    candidates: list[ApplicationMaterial] = []
    for m in rows:
        if len(m.text.strip()) < _MIN_TEXT_CHARS:
            continue
        if listing is not None and listing.id is not None and m.listing_id == listing.id:
            continue
        is_cl = m.kind == MaterialKind.COVER_LETTER or _looks_like_cover_letter(m)
        if kind == MaterialKind.COVER_LETTER:
            if not is_cl:
                continue
        else:
            if m.kind != kind or _looks_like_cover_letter(m):
                continue
        candidates.append(m)

    if not candidates:
        return "", []

    def sort_key(m: ApplicationMaterial):
        created = m.created_at or datetime.min.replace(tzinfo=timezone.utc)
        return (
            -_relevance(m, listing),
            _ORIGIN_RANK.get(m.origin, 2),
            -created.timestamp(),
        )

    top = sorted(candidates, key=sort_key)[:limit]
    label = "resumes" if kind == MaterialKind.RESUME else "cover letters"
    parts: list[str] = [f"Style references ({label}):"]
    names: list[str] = []
    for i, m in enumerate(top, 1):
        names.append(m.filename)
        meta = ", ".join(x for x in (m.role, m.company) if x) or m.filename
        header = f"--- Reference {i} ({meta}) ---"
        excerpt = (
            _excerpt_preserving_edges(m.text, max_chars=_COVER_LETTER_CHARS_PER_REF)
            if kind == MaterialKind.COVER_LETTER
            else m.text.strip()[:_CHARS_PER_REF]
        )
        parts.append(f"{header}\n{excerpt}")
    return "\n\n".join(parts), names


def style_references(
    session: Session,
    kind: MaterialKind,
    listing: JobListing | None = None,
    limit: int = _MAX_REFS,
) -> str:
    """Formatted prompt block of the most relevant past materials, or
    "" when the library has nothing usable yet."""
    text, _names = style_references_with_names(session, kind, listing=listing, limit=limit)
    return text
