"""Keyword-coverage match score for job listings vs the user's resume.

Deliberately deterministic and cheap — this ranks Discover listings at
ingest time. The LLM match analysis (services.ai.analysis) remains the
deep per-application dive; this score answers "is it worth a look?".

Raw coverage (fraction of a posting's significant terms found in the
resume) compresses into a narrow band because job descriptions are full
of boilerplate. To spread scores meaningfully we IDF-weight terms by
their document frequency across the listing corpus: terms that appear
in nearly every posting (benefits, EEO language, generic duties) count
for almost nothing, while distinctive skills/domains dominate.

Score = weighted coverage, 0-100. None when either side is missing.
"""

import math
import re
from collections import Counter

from app.services.jobsources.jobtext import core_text
from app.services.jobsources.requirements import fit_flags, requirements_text
from app.services.jobsources.role import RoleFilter

_TOKEN_RE = re.compile(r"[a-z][a-z0-9+#.]{3,}")

_STOPWORDS = {
    "about", "above", "after", "again", "against", "all", "also", "am", "an",
    "and", "any", "are", "as", "at", "be", "because", "been", "before",
    "being", "below", "between", "both", "but", "by", "can", "cannot",
    "could", "did", "do", "does", "doing", "down", "during", "each", "few",
    "for", "from", "further", "had", "has", "have", "having", "he", "her",
    "here", "hers", "him", "himself", "his", "how", "i", "if", "in",
    "into", "is", "it", "its", "itself", "just", "like", "me", "more",
    "most", "my", "myself", "no", "nor", "not", "now", "of", "off", "on",
    "once", "only", "or", "other", "ought", "our", "ours", "ourselves",
    "out", "over", "own", "same", "she", "should", "so", "some", "such",
    "than", "that", "the", "their", "theirs", "them", "themselves", "then",
    "there", "these", "they", "this", "those", "through", "to", "too",
    "under", "until", "up", "very", "was", "we", "were", "what", "when",
    "where", "which", "while", "who", "whom", "why", "will", "with",
    "would", "you", "your", "yours", "yourself", "yourselves",
    # job-posting boilerplate
    "work", "working", "team", "role", "job", "position", "candidate",
    "candidates", "experience", "experienced", "year", "years", "including",
    "include", "includes", "required", "requirements", "preferred",
    "qualifications", "responsibilities", "ability", "able", "strong",
    "excellent", "knowledge", "skills", "skill", "related", "field",
    "degree", "bachelor", "master", "equivalent", "combination",
    "education", "background", "must", "may", "will", "shall", "etc",
}


def significant_terms(text: str | None) -> set[str]:
    """Distinct lowercase terms worth matching on."""
    if not text:
        return set()
    return {
        t for t in _TOKEN_RE.findall(text.lower()) if t not in _STOPWORDS
    }


# Bump when the scoring pipeline changes in a way that invalidates stored
# match_score values (core-text extraction, resume cleaning, similarity
# formula, score scaling). /score only recomputes listings whose
# score_version differs unless force=true.
# v2: resume side now goes through clean_resume_text (contact/header/
# date/org stripping) before embedding or keyword scoring.
# v3: order-independent section-aware core_text (applied to keyword scoring
# too) + less aggressive clean_resume_text preserving domain/skill lines.
# v4: blended score — semantic cosine + keyword coverage + role-domain
# coverage, with per-component breakdown stored in match_breakdown.
# v5: hard-requirement gate — credential gaps (e.g. "PhD required" for a
# candidate) cap the blended score; gaps recorded in match_breakdown.
# v6: fit flags replace the cap — degree gaps, confirmed missing skills,
# and domain mismatch apply a bounded per-flag penalty (nothing is
# filtered out), satisfied flexibility earns a small bonus, and all
# signals are recorded in match_breakdown.fit_flags.
# v7: tier-weighted keyword coverage — terms inside qualifications
# windows count at full IDF weight, terms elsewhere in the posting
# (responsibilities, perks, boilerplate) are discounted.
SCORE_VERSION = 7


def corpus_df(descriptions: list[str | None]) -> dict[str, int]:
    """Document frequency of each significant term across core job text."""
    df: Counter[str] = Counter()
    for text in descriptions:
        df.update(significant_terms(core_text(text)))
    return dict(df)


def _weight(term: str, df: dict[str, int], n_docs: int) -> float:
    """Smoothed IDF: rare terms weigh more, corpus-common terms ~0."""
    freq = df.get(term, 0)
    return math.log((n_docs + 1) / (freq + 1)) + 1.0


# Terms outside qualifications windows still count toward keyword
# coverage but at a discount — responsibilities and perks mention real
# vocabulary without signalling a requirement.
_NON_REQ_WEIGHT = 0.4


def match_score(
    job_text: str | None,
    resume_text: str | None,
    df: dict[str, int] | None = None,
    n_docs: int = 0,
    required_text: str | None = None,
) -> float | None:
    """0-100 weighted keyword coverage of the job description by the resume.

    Without corpus stats (df=None) every term weighs equally — still
    useful, just compressed. Pass df/n_docs from corpus_df() for the
    spread-out IDF-weighted score. When required_text (the qualifications
    windows) is provided, terms found there weigh full value and terms
    elsewhere are discounted by _NON_REQ_WEIGHT.
    """
    core = core_text(job_text)
    job_terms = significant_terms(core)
    resume_terms = significant_terms(resume_text)
    if not job_terms or not resume_terms:
        return None
    required_terms = (
        significant_terms(core_text(required_text)) if required_text else set()
    )

    def weight(term: str) -> float:
        base = _weight(term, df, n_docs) if df else 1.0
        if required_terms and term not in required_terms:
            base *= _NON_REQ_WEIGHT
        return base

    total = sum(weight(t) for t in job_terms)
    covered = sum(weight(t) for t in job_terms & resume_terms)
    if total <= 0:
        return None
    return round(100 * covered / total, 1)


def domain_coverage(
    job_text: str | None, rf: RoleFilter | None
) -> float | None:
    """0-100: share of configured role-domain phrases present in job text.

    A phrase counts when every keyword token has an exact or
    prefix-tolerant match among the job's significant terms — the same
    tolerance as role_match's full-phrase rule, minus edit-distance
    (descriptions have enough surface forms that spelling variants are
    noise, and difflib over hundreds of terms per listing is too slow).
    """
    if rf is None or not rf.phrases or not job_text:
        return None
    terms = significant_terms(core_text(job_text))
    if not terms:
        return None
    by_initial: dict[str, list[str]] = {}
    for t in terms:
        by_initial.setdefault(t[0], []).append(t)

    def term_hit(keyword: str) -> bool:
        if keyword in terms:
            return True
        for t in by_initial.get(keyword[0], ()):
            shorter, longer = sorted((keyword, t), key=len)
            if len(shorter) >= 4 and longer.startswith(shorter):
                return True
        return False

    hits = sum(
        1 for phrase in rf.phrases if all(term_hit(kt) for kt in phrase)
    )
    return round(100 * hits / len(rf.phrases), 1)


# Ensemble weights for the deterministic listing score. Domain coverage
# leads: it has the widest observed spread and measures fit against the
# user's own curated role domains. Semantic cosine is kept but downweighted
# — on real corpora it compresses into a ~10-point band and mostly
# re-ranks the already-obvious.
BLEND_WEIGHTS = {"semantic": 0.30, "keywords": 0.30, "domain": 0.40}

# Fit flags: each detected stretch signal (degree gap, confirmed missing
# skill, domain mismatch) applies a bounded penalty so problem postings
# rank below true fits without being removed from consideration. The
# floor keeps even heavily-flagged listings visible. Satisfied
# flexibility — JDs offering credential paths the candidate meets —
# earns a small bonus. Raw domain coverage below the threshold flags a
# domain mismatch (0-56 observed on the production corpus).
FLAG_PENALTY = 8.0
FLAG_SCORE_FLOOR = 30.0
FLEXIBILITY_BONUS = 5.0
DOMAIN_MISMATCH_THRESHOLD = 10.0

# Outcome feedback (services.jobsources.feedback): cosine similarity to
# past applied/dismissed listings at/above which a signal fires. Near-
# duplicate postings score ~0.95+; same-role-different-employer ~0.85-0.92.
FEEDBACK_SIMILARITY_THRESHOLD = 0.92
# Small bonus for resembling jobs the user actually applied to —
# validates direction without building a filter bubble.
FEEDBACK_APPLIED_BONUS = 3.0

# Per-component calibration ranges (raw score → 0-100), measured over the
# production listing corpus (~245 described postings, Dec 2025). Raw
# components live in very different bands — semantic cosine spans ~52-66,
# keyword coverage ~3-18, domain coverage ~0-56 — so blending raw values
# would let semantic dominate by scale alone. Values outside the range
# clamp to 0/100. Revisit if the corpus or resume changes materially.
COMPONENT_RANGES = {
    "semantic": (53.5, 64.5),
    "keywords": (6.3, 15.3),
    "domain": (0.0, 32.8),
}


def _normalize_component(name: str, value: float) -> float:
    lo, hi = COMPONENT_RANGES.get(name, (0.0, 100.0))
    if hi <= lo:
        return value
    return round(min(100.0, max(0.0, 100 * (value - lo) / (hi - lo))), 1)


def blended_score(
    job_text: str | None,
    resume_text: str | None,
    df: dict[str, int] | None = None,
    n_docs: int = 0,
    *,
    semantic: float | None = None,
    role_kw: RoleFilter | None = None,
    missing_skills: list[str] | None = None,
    feedback: dict[str, float] | None = None,
) -> tuple[float | None, dict]:
    """Blend available components into one 0-100 score + breakdown.

    Each raw component is range-normalized via COMPONENT_RANGES, then
    combined with weights renormalized over the components that exist —
    a missing embedding API degrades to keyword+domain rather than
    nothing. The breakdown stores normalized components (what fed the
    blend), the raw values, the final score, and weights used.
    """
    core = core_text(job_text) or job_text or ""
    req_text = requirements_text(core)
    raw = {
        "semantic": semantic,
        "keywords": match_score(
            core, resume_text, df, n_docs,
            required_text=req_text or None,
        ),
        "domain": domain_coverage(job_text, role_kw),
    }
    present = {k: v for k, v in raw.items() if v is not None}
    if not present:
        return None, {}
    normalized = {
        k: _normalize_component(k, v) for k, v in present.items()
    }
    total_w = sum(BLEND_WEIGHTS[k] for k in present)
    score = round(
        sum(normalized[k] * BLEND_WEIGHTS[k] for k in present) / total_w, 1
    )
    breakdown = dict(normalized)
    breakdown["raw"] = dict(present)
    breakdown["weights"] = {k: BLEND_WEIGHTS[k] for k in present}
    # Fit-flag adjustment: visible stretch signals apply bounded
    # penalties, satisfied flexibility earns a bonus — nothing is
    # filtered, and every signal is recorded for the UI to explain.
    fit = fit_flags(core, resume_text, missing_skills)
    flags = list(fit["flags"])
    if (
        role_kw is not None
        and present.get("domain") is not None
        and present["domain"] < DOMAIN_MISMATCH_THRESHOLD
    ):
        flags.append(
            {
                "code": "domain-mismatch",
                "label": "Weak overlap with your configured role domains",
            }
        )
    if feedback:
        breakdown["feedback"] = feedback
        if feedback.get("dismissed_sim", 0.0) >= FEEDBACK_SIMILARITY_THRESHOLD:
            flags.append(
                {
                    "code": "similar-dismissed",
                    "label": "Very similar to a job you dismissed",
                    "delta": -FLAG_PENALTY,
                    "tone": "warn",
                }
            )
        if feedback.get("applied_sim", 0.0) >= FEEDBACK_SIMILARITY_THRESHOLD:
            flags.append(
                {
                    "code": "similar-applied",
                    "label": "Very similar to a job you applied to",
                    "delta": FEEDBACK_APPLIED_BONUS,
                    "tone": "good",
                }
            )
    # Flags may carry an explicit `delta`; everything else defaults to
    # the standard penalty.
    adjustment = round(
        sum(f.get("delta", -FLAG_PENALTY) for f in flags)
        + (FLEXIBILITY_BONUS if fit["flexible"] else 0.0),
        1,
    )
    if flags or adjustment:
        breakdown["uncapped_score"] = score
        breakdown["fit_adjustment"] = adjustment
        breakdown["fit_flags"] = flags
        score = round(
            min(100.0, max(FLAG_SCORE_FLOOR, score + adjustment)), 1
        )
    breakdown["score"] = score
    return score, breakdown
