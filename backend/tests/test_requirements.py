"""Hard-requirement detection: required degree vs resume-inferred level."""

from app.services.jobsources.requirements import (
    hard_gaps,
    required_degree,
    resume_degree_level,
)
from app.services.jobsources.scoring import HARD_GAP_SCORE_CAP, blended_score


_CANDIDATE_RESUME = (
    "EDUCATION\n"
    "PhD Candidate Systems Neuroscience, State University\n"
    "MS Applied Cognition & Neuroscience, State University\n"
    "MS Computer Science, Tech Institute\n"
    "BS Biomedical Engineering, Tech Institute\n"
)

_CONFERRED_PHD_RESUME = (
    "EDUCATION\n"
    "PhD Systems Neuroscience, State University\n"
    "MS Computer Science, Tech Institute\n"
)

_BACHELOR_RESUME = (
    "EDUCATION\nBS Biomedical Engineering, Tech Institute\n"
)

_CARIS_STYLE_JD = """
Data Scientist - Innovation

About the role: join our innovation team.

Basic Qualifications
- PhD in Physics, Medical Physics, Biophysics, Biomedical Engineering, or
  a closely related discipline
- 2+ years of experience with molecular sequencing data
- Strong Python and machine learning skills

Additional Qualifications (Preferred)
- Experience with generative AI or foundation models
"""

_PREFERRED_ONLY_JD = """
Data Scientist

Basic Qualifications
- Master's degree in a quantitative field required
- 3+ years of Python experience

Preferred Qualifications
- PhD in a related field
"""

_NO_DEGREE_JD = """
Engineer

What you'll need:
- 5+ years of relevant experience
- Strong communication skills
"""

_MASTER_REQUIRED_JD = """
Analyst

Minimum Qualifications
- Master's degree in engineering or related field required
- 2+ years experience
"""


class TestRequiredDegree:
    def test_phd_in_basic_qualifications_is_required(self) -> None:
        assert required_degree(_CARIS_STYLE_JD) == 3

    def test_preferred_section_mention_does_not_gate(self) -> None:
        assert required_degree(_PREFERRED_ONLY_JD) == 2

    def test_no_qualifications_section_no_requirement(self) -> None:
        assert required_degree(_NO_DEGREE_JD) is None

    def test_master_required_explicit(self) -> None:
        assert required_degree(_MASTER_REQUIRED_JD) == 2

    def test_explicit_required_fallback_without_header(self) -> None:
        assert (
            required_degree("Join us! A PhD is required for this role.") == 3
        )


class TestResumeDegreeLevel:
    def test_phd_candidate_holds_masters_level(self) -> None:
        assert resume_degree_level(_CANDIDATE_RESUME) == 2

    def test_conferred_phd(self) -> None:
        assert resume_degree_level(_CONFERRED_PHD_RESUME) == 3

    def test_bachelor_only(self) -> None:
        assert resume_degree_level(_BACHELOR_RESUME) == 1

    def test_empty_resume(self) -> None:
        assert resume_degree_level(None) == 0
        assert resume_degree_level("") == 0


class TestHardGaps:
    def test_phd_required_gaps_for_candidate(self) -> None:
        assert hard_gaps(_CARIS_STYLE_JD, _CANDIDATE_RESUME) == [
            "degree-phd-required"
        ]

    def test_conferred_phd_has_no_gap(self) -> None:
        assert hard_gaps(_CARIS_STYLE_JD, _CONFERRED_PHD_RESUME) == []

    def test_master_required_gaps_for_bachelor(self) -> None:
        assert hard_gaps(_MASTER_REQUIRED_JD, _BACHELOR_RESUME) == [
            "degree-masters-required"
        ]

    def test_preferred_only_no_gap(self) -> None:
        assert hard_gaps(_PREFERRED_ONLY_JD, _CANDIDATE_RESUME) == []

    def test_no_requirement_no_gap(self) -> None:
        assert hard_gaps(_NO_DEGREE_JD, _CANDIDATE_RESUME) == []


class TestBlendedScoreCap:
    def test_hard_gap_caps_score_and_records_breakdown(self) -> None:
        # Force all components to their max so the blend would top out —
        # the credential gap must still pull it down.
        score, breakdown = blended_score(
            _CARIS_STYLE_JD,
            _CANDIDATE_RESUME,
            semantic=100.0,
            role_kw=None,
        )
        assert score is not None
        assert score <= HARD_GAP_SCORE_CAP
        assert breakdown["hard_gaps"] == ["degree-phd-required"]
        assert breakdown["uncapped_score"] > HARD_GAP_SCORE_CAP

    def test_no_gap_leaves_score_uncapped(self) -> None:
        score, breakdown = blended_score(
            _PREFERRED_ONLY_JD,
            _CANDIDATE_RESUME,
            semantic=100.0,
            role_kw=None,
        )
        assert score is not None
        assert "hard_gaps" not in breakdown
        assert "uncapped_score" not in breakdown
