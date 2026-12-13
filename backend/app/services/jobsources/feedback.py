"""Outcome feedback: similarity of a listing to past applied/dismissed jobs.

The user's revealed preferences — which postings they applied to and
which they dismissed — are training signal for match scoring. A new
listing very similar to a dismissed one likely shares the mismatch; one
similar to an applied role validates the direction.

Reference vectors come from the listings' cached embeddings, so building
the index costs no embedding API calls. Similarity decisions (threshold,
score deltas) live in scoring.py — this module only measures.
"""

import json
from dataclasses import dataclass, field

import numpy as np
from sqlmodel import Session, select

from app.models import JobListing, ListingStatus


@dataclass
class FeedbackIndex:
    """Normalized reference vectors grouped by outcome.

    Rows are (listing_id, unit vector) so callers can exclude the
    listing being scored — otherwise a dismissed listing rescored later
    would match itself at similarity 1.0.
    """

    dismissed: list[tuple[int, np.ndarray]] = field(default_factory=list)
    applied: list[tuple[int, np.ndarray]] = field(default_factory=list)

    @classmethod
    def load(cls, session: Session) -> "FeedbackIndex":
        rows = session.exec(
            select(JobListing).where(
                JobListing.status.in_(
                    [ListingStatus.DISMISSED, ListingStatus.APPLIED]
                ),
                JobListing.embedding.is_not(None),
            )
        ).all()
        idx = cls()
        dim: int | None = None
        for row in rows:
            vec = _parse_vector(row.embedding)
            if vec is None:
                continue
            if dim is None:
                dim = len(vec)
            elif len(vec) != dim:
                continue  # different embedding model — incomparable
            unit = _unit(vec)
            if unit is None:
                continue
            target = (
                idx.dismissed
                if row.status == ListingStatus.DISMISSED
                else idx.applied
            )
            target.append((row.id, unit))
        return idx

    def similarities(
        self, vec: list[float] | None, exclude_id: int | None = None
    ) -> dict[str, float]:
        """Max cosine vs each outcome group; {} when no vector."""
        unit = _unit(vec) if vec else None
        if unit is None:
            return {}
        out: dict[str, float] = {}
        for name, refs in (("dismissed", self.dismissed), ("applied", self.applied)):
            best = 0.0
            for rid, ref in refs:
                if rid == exclude_id:
                    continue
                sim = float(np.dot(unit, ref))
                if sim > best:
                    best = sim
            out[f"{name}_sim"] = round(best, 3)
        return out


def _parse_vector(raw: str | None) -> list[float] | None:
    if not raw:
        return None
    try:
        vec = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return None
    if not isinstance(vec, list) or not vec:
        return None
    try:
        return [float(x) for x in vec]
    except (TypeError, ValueError):
        return None


def _unit(vec: list[float] | np.ndarray | None) -> np.ndarray | None:
    if vec is None:
        return None
    arr = np.asarray(vec, dtype=np.float64)
    norm = float(np.linalg.norm(arr))
    if norm == 0.0:
        return None
    return arr / norm
