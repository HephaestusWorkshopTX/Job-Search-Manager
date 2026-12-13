"""Hard-requirement detection: required degree vs resume-inferred level."""

import pytest

from app.services.jobsources.requirements import (
    degree_assessment,
    degree_flags,
    fit_flags,
    hard_gaps,
    required_degree,
    resume_degree_level,
)
from app.services.jobsources.scoring import (
    FLAG_PENALTY,
    FLAG_SCORE_FLOOR,
    FLEXIBILITY_BONUS,
    blended_score,
)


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
- Experience with generative AI and foundation models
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

_OR_PATH_JD = """
Data Scientist

Basic Qualifications
- PhD required, or Master's degree plus 5 years of relevant experience
- Strong Python and machine learning skills
"""

_EQUIVALENT_EXPERIENCE_JD = """
Research Scientist

Minimum Qualifications
- Doctorate or equivalent experience in a related field
- 3+ years of lab experience
"""

_FIELD_LIST_JD = """
Scientist

Basic Qualifications
- PhD in Physics, Medical Physics, or a related discipline
- 2+ years of sequencing experience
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

    def test_or_path_is_not_a_hard_requirement(self) -> None:
        assert required_degree(_OR_PATH_JD) is None

    def test_equivalent_experience_is_not_a_hard_requirement(self) -> None:
        assert required_degree(_EQUIVALENT_EXPERIENCE_JD) is None

    def test_field_list_or_does_not_soften_requirement(self) -> None:
        assert required_degree(_FIELD_LIST_JD) == 3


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

    def test_or_path_does_not_gap_but_flags_borderline(self) -> None:
        assert hard_gaps(_OR_PATH_JD, _CANDIDATE_RESUME) == []
        assert degree_flags(_OR_PATH_JD, _CANDIDATE_RESUME) == [
            "degree-paths-borderline"
        ]

    def test_equivalent_experience_flags_borderline(self) -> None:
        assert hard_gaps(_EQUIVALENT_EXPERIENCE_JD, _CANDIDATE_RESUME) == []
        assert degree_flags(_EQUIVALENT_EXPERIENCE_JD, _CANDIDATE_RESUME) == [
            "degree-paths-borderline"
        ]

    def test_hard_gap_has_no_borderline_flag(self) -> None:
        assert degree_flags(_CARIS_STYLE_JD, _CANDIDATE_RESUME) == []

    def test_borderline_resolved_when_held_degree_covers_paths(self) -> None:
        # Conferred PhD meets every alternative path — nothing to check.
        assert degree_flags(_OR_PATH_JD, _CONFERRED_PHD_RESUME) == []


class TestFitFlags:
    def test_degree_gap_is_a_flag_not_a_filter(self) -> None:
        fit = fit_flags(_CARIS_STYLE_JD, _CANDIDATE_RESUME)
        codes = [f["code"] for f in fit["flags"]]
        assert "degree-gap" in codes
        assert fit["flexible"] is False

    def test_or_path_flags_borderline_and_is_flexible(self) -> None:
        fit = fit_flags(_OR_PATH_JD, _CANDIDATE_RESUME)
        codes = [f["code"] for f in fit["flags"]]
        assert codes == ["degree-borderline"]
        # Master's path is satisfied — earns the flexibility bonus.
        assert fit["flexible"] is True

    def test_equivalent_experience_is_borderline_not_flexible(self) -> None:
        fit = fit_flags(_EQUIVALENT_EXPERIENCE_JD, _CANDIDATE_RESUME)
        codes = [f["code"] for f in fit["flags"]]
        assert codes == ["degree-borderline"]
        # "Equivalent experience" can't be verified against a degree —
        # flagged for review but no flexibility bonus.
        assert fit["flexible"] is False

    def test_missing_skill_matches_requirements_window(self) -> None:
        fit = fit_flags(
            _CARIS_STYLE_JD,
            _CANDIDATE_RESUME,
            missing_skills=["molecular sequencing"],
        )
        labels = [f["label"] for f in fit["flags"] if f["code"] == "missing-skill"]
        assert labels == ["molecular sequencing"]

    def test_missing_skill_ignores_preferred_section(self) -> None:
        # "generative AI and foundation models" appears only under
        # Preferred Qualifications — outside every requirements window.
        fit = fit_flags(
            _PREFERRED_ONLY_JD,
            _CANDIDATE_RESUME,
            missing_skills=["generative ai foundation models"],
        )
        assert all(f["code"] != "missing-skill" for f in fit["flags"])

    def test_missing_skill_needs_all_terms(self) -> None:
        fit = fit_flags(
            _CARIS_STYLE_JD,
            _CANDIDATE_RESUME,
            missing_skills=["molecular sequencing cryo electron microscopy"],
        )
        assert all(f["code"] != "missing-skill" for f in fit["flags"])

    def test_skill_covers_requirement_tolerance(self) -> None:
        from app.services.jobsources.requirements import skill_covers_requirement

        assert skill_covers_requirement(
            "US citizen or permanent resident", "US citizenship"
        )
        assert skill_covers_requirement(
            "Kubernetes experience required", "k8s"
        )
        assert not skill_covers_requirement("AWS and GCP", "Azure")
        # A broader saved phrase can't cover a narrower requirement.
        assert not skill_covers_requirement("AWS", "AWS certification")

    def test_missing_skill_three_letter_acronym_matches(self) -> None:
        # "AWS" is 3 chars — must survive tokenization to be flaggable.
        jd = (
            "Software Engineer\n\n"
            "Basic Qualifications\n"
            "- 5+ years Python\n"
            "- Experience with AWS, Docker, and Kubernetes\n"
        )
        fit = fit_flags(jd, _CANDIDATE_RESUME, missing_skills=["AWS"])
        labels = [f["label"] for f in fit["flags"] if f["code"] == "missing-skill"]
        assert labels == ["AWS"]

    def test_missing_skill_alias_and_prefix_tolerance(self) -> None:
        jd = (
            "Software Engineer\n\n"
            "Basic Qualifications\n"
            "- Kubernetes experience required\n"
            "- US citizen or permanent resident\n"
        )
        fit = fit_flags(
            jd, _CANDIDATE_RESUME, missing_skills=["k8s", "citizenship"]
        )
        labels = [f["label"] for f in fit["flags"] if f["code"] == "missing-skill"]
        assert labels == ["k8s", "citizenship"]

    def test_degree_only_phrase_not_double_flagged(self) -> None:
        fit = fit_flags(
            _CARIS_STYLE_JD,
            _CANDIDATE_RESUME,
            missing_skills=["PhD"],
        )
        assert all(f["code"] != "missing-skill" for f in fit["flags"])

    def test_no_flags_for_clean_fit(self) -> None:
        fit = fit_flags(_NO_DEGREE_JD, _CANDIDATE_RESUME)
        assert fit["flags"] == []
        assert fit["flexible"] is False


class TestBlendedScoreFlags:
    def test_degree_gap_penalizes_but_never_caps_or_removes(self) -> None:
        score, breakdown = blended_score(
            _CARIS_STYLE_JD,
            _CANDIDATE_RESUME,
            semantic=100.0,
            role_kw=None,
        )
        assert score is not None
        assert breakdown["uncapped_score"] > score
        assert breakdown["fit_adjustment"] == -FLAG_PENALTY
        codes = [f["code"] for f in breakdown["fit_flags"]]
        assert "degree-gap" in codes
        # Bounded penalty — nowhere near removal; well above the floor.
        assert score == pytest.approx(
            breakdown["uncapped_score"] - FLAG_PENALTY
        )

    def test_flexible_path_bonus_offsets_borderline_flag(self) -> None:
        score, breakdown = blended_score(
            _OR_PATH_JD,
            _CANDIDATE_RESUME,
            semantic=100.0,
            role_kw=None,
        )
        assert score is not None
        assert breakdown["fit_adjustment"] == round(
            -FLAG_PENALTY + FLEXIBILITY_BONUS, 1
        )
        codes = [f["code"] for f in breakdown["fit_flags"]]
        assert codes == ["degree-borderline"]

    def test_missing_skill_adds_penalty(self) -> None:
        _, base = blended_score(
            _CARIS_STYLE_JD, _CANDIDATE_RESUME, semantic=100.0, role_kw=None
        )
        score, breakdown = blended_score(
            _CARIS_STYLE_JD,
            _CANDIDATE_RESUME,
            semantic=100.0,
            role_kw=None,
            missing_skills=["molecular sequencing"],
        )
        assert score is not None
        n_flags = len(breakdown["fit_flags"])
        assert breakdown["fit_adjustment"] == -FLAG_PENALTY * n_flags
        labels = [f["label"] for f in breakdown["fit_flags"]]
        assert "molecular sequencing" in labels

    def test_score_floor_bounds_total_penalty(self) -> None:
        # Requirement lines must sit inside Basic Qualifications — after
        # the Preferred header they'd be invisible to the matcher.
        jd = """
Data Scientist - Innovation

Basic Qualifications
- PhD in Physics, Medical Physics, Biophysics, Biomedical Engineering, or
  a closely related discipline
- 2+ years of experience with molecular sequencing data
- clinical trials required
- regulatory affairs required
- good laboratory practice required

Preferred Qualifications
- Experience with generative AI
"""
        many_skills = [
            "clinical trials",
            "regulatory affairs",
            "good laboratory practice",
        ]
        score, breakdown = blended_score(
            jd,
            _CANDIDATE_RESUME,
            semantic=0.0,
            role_kw=None,
            missing_skills=many_skills,
        )
        assert score is not None
        assert len(breakdown["fit_flags"]) >= 4  # degree-gap + 3 skills
        assert score >= FLAG_SCORE_FLOOR

    def test_no_flags_leaves_score_untouched(self) -> None:
        score, breakdown = blended_score(
            _PREFERRED_ONLY_JD,
            _CANDIDATE_RESUME,
            semantic=100.0,
            role_kw=None,
        )
        assert score is not None
        assert "fit_flags" not in breakdown
        assert "fit_adjustment" not in breakdown
        assert "uncapped_score" not in breakdown
