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
_MIN_TEXT_CHARS = 200
# Real sent documents outrank generated drafts as voice samples.
_ORIGIN_RANK = {
    MaterialOrigin.UPLOADED: 0,
    MaterialOrigin.IMPORTED: 0,
    MaterialOrigin.GENERATED: 1,
}
_TOKEN_RE = re.compile(r"[a-z0-9]+")


def _tokens(text: str | None) -> set[str]:
    return {t for t in _TOKEN_RE.findall((text or "").lower()) if len(t) >= 3}


def _relevance(material: ApplicationMaterial, listing: JobListing | None) -> int:
    if listing is None:
        return 0
    target = _tokens(f"{listing.company or ''} {listing.title or ''}")
    if not target:
        return 0
    source = _tokens(f"{material.role or ''} {material.company or ''}")
    return len(target & source)


def style_references(
    session: Session,
    kind: MaterialKind,
    listing: JobListing | None = None,
    limit: int = _MAX_REFS,
) -> str:
    """Formatted prompt block of the most relevant past materials, or
    "" when the library has nothing usable yet."""
    rows = session.exec(
        select(ApplicationMaterial).where(
            ApplicationMaterial.kind == kind,
            ApplicationMaterial.text != "",
        )
    ).all()
    candidates = [
        m
        for m in rows
        if len(m.text.strip()) >= _MIN_TEXT_CHARS
        and not (listing is not None and m.listing_id == listing.id)
    ]
    if not candidates:
        return ""

    def sort_key(m: ApplicationMaterial):
        created = m.created_at or datetime.min.replace(tzinfo=timezone.utc)
        return (
            -_relevance(m, listing),
            _ORIGIN_RANK.get(m.origin, 2),
            -created.timestamp(),
        )

    top = sorted(candidates, key=sort_key)[:limit]
    label = "resumes" if kind == MaterialKind.RESUME else "cover letters"
    parts = [
        "Style references — past "
        f"{label} I actually wrote or sent. Match their voice, phrasing "
        "patterns, and level of detail; reuse accurate project "
        "descriptions where relevant. Do NOT copy content that does "
        "not apply to this job:"
    ]
    for i, m in enumerate(top, 1):
        meta = ", ".join(x for x in (m.role, m.company) if x)
        header = f"--- Reference {i}"
        if meta:
            header += f" ({meta})"
        header += " ---"
        parts.append(f"{header}\n{m.text.strip()[:_CHARS_PER_REF]}")
    return "\n\n".join(parts)
