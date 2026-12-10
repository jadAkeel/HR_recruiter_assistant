"""Deterministic match scoring, caps and saved-score compatibility.

This module has no database or model dependencies. Keep its public helpers
available through hybrid_matcher for existing reports and interview consumers.
"""
from __future__ import annotations

from typing import Any


BASE_SCORE_KEYS = (
    "skill_required",
    "skill_optional",
    "semantic",
    "experience",
    "seniority_match",
)

CURRENT_SCORING_MODEL = "hybrid_v2"
CURRENT_CROSS_ENCODER_SCORING_MODEL = "hybrid_v2_cross_encoder_adjusted"
CURRENT_SCORING_MODELS = {
    CURRENT_SCORING_MODEL,
    CURRENT_CROSS_ENCODER_SCORING_MODEL,
}
SCORING_VERSION = "2026-05-19"
# Keep the LLM reranker advisory: current regression data uses it only as a
# bounded score adjustment, not as a replacement for deterministic skill fit.
CROSS_ENCODER_MAX_ADJUSTMENT = 0.05

# Score weights for hybrid matching. Base weights intentionally sum to 1.0 so
# the final score is directly explainable as weighted evidence.
DEFAULT_WEIGHTS = {
    "skill_required": 0.55,
    "skill_optional": 0.20,
    "semantic": 0.15,
    "experience": 0.05,
    "seniority_match": 0.05,
    "cross_encoder": 0.25,  # Optional reranker; it should not dominate skills.
}

BASE_SCORING_FORMULA = (
    "0.55 required skills + 0.20 optional skills + 0.15 semantic fit "
    "+ 0.05 experience + 0.05 seniority; then capped by required-skill coverage"
)
CROSS_ENCODER_SCORING_FORMULA = (
    f"{BASE_SCORING_FORMULA}; optional LLM rerank applies only a bounded "
    f"+/-{CROSS_ENCODER_MAX_ADJUSTMENT * 100:.0f} point adjustment"
)


def clamp_score(value: float | int | None) -> float:
    """
    Bounds a score-like value to the 0.0 to 1.0 range.
    """
    try:
        parsed = float(value if value is not None else 0.0)
    except (TypeError, ValueError):
        parsed = 0.0
    return max(0.0, min(1.0, parsed))


def normalized_base_score_weights(weights: dict[str, float] | None = None) -> dict[str, float]:
    """
    Normalizes the base matching weights so scoring contributions add up cleanly.
    """
    source = {**DEFAULT_WEIGHTS, **(weights or {})}
    raw = {key: max(0.0, float(source.get(key, 0.0))) for key in BASE_SCORE_KEYS}
    total = sum(raw.values())
    if total <= 0.0:
        raw = {key: DEFAULT_WEIGHTS[key] for key in BASE_SCORE_KEYS}
        total = sum(raw.values())
    return {key: raw[key] / total for key in BASE_SCORE_KEYS}


def required_skill_score_cap_from_coverage(required_score: float, has_required_skills: bool) -> float:
    """
    Chooses the maximum allowed score from required-skill coverage.
    """
    required_score = clamp_score(required_score)
    if not has_required_skills:
        return 1.0
    return 0.3 + 0.7 * required_score


def required_skill_score_cap_reason_from_coverage(required_score: float, has_required_skills: bool) -> str:
    """
    Explains why a required-skill coverage cap was applied.
    """
    required_score = clamp_score(required_score)
    if not has_required_skills:
        return "No required skills were defined for this job."
    if required_score >= 1.0:
        return "Required-skill coverage is complete, so no required-skill cap was applied."
    cap_pct = round((0.3 + 0.7 * required_score) * 100)
    req_pct = round(required_score * 100)
    return f"Required-skill coverage is {req_pct}%, so the overall score is capped at {cap_pct}%."


def is_interview_blended_reasoning(reasoning: dict[str, Any] | None) -> bool:
    """
    Checks whether saved match reasoning already includes interview blending.
    """
    if not isinstance(reasoning, dict):
        return False
    return (
        reasoning.get("interview_analysis_status") == "ready"
        and reasoning.get("interview_score") is not None
    )


def is_current_scoring_reasoning(reasoning: dict[str, Any] | None) -> bool:
    """
    Checks whether saved match reasoning matches the current scoring model and weights.
    """
    if not isinstance(reasoning, dict):
        return False
    if is_interview_blended_reasoning(reasoning):
        return True
    if reasoning.get("scoring_model") not in CURRENT_SCORING_MODELS:
        return False

    weights = reasoning.get("score_weights")
    if not isinstance(weights, dict):
        return False

    expected = normalized_base_score_weights(DEFAULT_WEIGHTS)
    for key, expected_value in expected.items():
        try:
            actual = float(weights.get(key))
        except (TypeError, ValueError):
            return False
        if abs(actual - expected_value) > 0.0001:
            return False
    return True


def semantic_score_from_reasoning(reasoning: dict[str, Any] | None) -> float | None:
    """
    Reads the semantic similarity score from old or current reasoning payloads.
    """
    if not isinstance(reasoning, dict):
        return None
    for key in ("semantic_score", "similarity"):
        if reasoning.get(key) is not None:
            return clamp_score(reasoning[key])
    score_breakdown = reasoning.get("score_breakdown")
    if isinstance(score_breakdown, dict) and score_breakdown.get("semantic") is not None:
        return clamp_score(score_breakdown["semantic"])
    return None


def compute_cross_encoder_adjusted_score(
    *,
    base_score: float,
    cross_score: float,
    score_cap: float,
    cross_weight: float | None = None,
) -> dict[str, float]:
    """
    Applies a small bounded cross-encoder adjustment to the base match score.
    """
    safe_base = clamp_score(base_score)
    safe_cross = clamp_score(cross_score)
    safe_cap = clamp_score(score_cap)
    weight = clamp_score(cross_weight if cross_weight is not None else DEFAULT_WEIGHTS["cross_encoder"])
    weighted_delta = weight * (safe_cross - safe_base)
    adjustment = max(-CROSS_ENCODER_MAX_ADJUSTMENT, min(CROSS_ENCODER_MAX_ADJUSTMENT, weighted_delta))
    pre_cap_score = max(0.0, min(1.0, safe_base + adjustment))
    final_score = min(pre_cap_score, safe_cap)
    return {
        "base_score": round(safe_base, 4),
        "cross_encoder_score": round(safe_cross, 4),
        "cross_encoder_weight": round(weight, 4),
        "cross_encoder_weighted_delta": round(weighted_delta, 4),
        "cross_encoder_adjustment": round(adjustment, 4),
        "cross_encoder_max_adjustment": CROSS_ENCODER_MAX_ADJUSTMENT,
        "pre_cap_score": round(pre_cap_score, 4),
        "score_cap": round(safe_cap, 4),
        "final_score": round(final_score, 4),
    }


def compute_seniority_score(job_seniority: str | None, candidate_years: float | None) -> float:
    """
    Scores how well candidate experience fits the job seniority level.
    """
    job_seniority = (job_seniority or "").lower()
    if not job_seniority:
        return 0.5
    if candidate_years is None:
        return 0.5

    expected_range = SENIORITY_YEARS.get(job_seniority, (0, 10))
    min_years, max_years = expected_range

    if min_years <= candidate_years <= max_years:
        return 1.0
    if candidate_years < min_years:
        ratio = candidate_years / min_years if min_years > 0 else 0.5
        return max(0.0, min(0.5, ratio * 0.5))

    excess = candidate_years - max_years
    penalty = min(0.15, excess * 0.05)
    return max(0.5, 1.0 - penalty)


def compute_explainable_score(
    *,
    required_score: float,
    optional_score: float,
    semantic_score: float,
    years_score: float,
    seniority_score: float,
    has_required_skills: bool,
    weights: dict[str, float] | None = None,
) -> dict[str, Any]:
    """
    Combines skill, semantic, experience, and seniority signals into an explainable
    score.
    """
    normalized_weights = normalized_base_score_weights(weights)
    raw_scores = {
        "skill_required": clamp_score(required_score),
        "skill_optional": clamp_score(optional_score),
        "semantic": clamp_score(semantic_score),
        "experience": clamp_score(years_score),
        "seniority_match": clamp_score(seniority_score),
    }
    contributions = {
        key: normalized_weights[key] * raw_scores[key]
        for key in BASE_SCORE_KEYS
    }
    pre_cap_score = sum(contributions.values())
    cap = required_skill_score_cap_from_coverage(raw_scores["skill_required"], has_required_skills)
    final_score = min(pre_cap_score, cap)
    return {
        "final_score": round(final_score, 4),
        "pre_cap_score": round(pre_cap_score, 4),
        "score_cap": round(cap, 4),
        "score_cap_reason": required_skill_score_cap_reason_from_coverage(
            raw_scores["skill_required"], has_required_skills
        ),
        "score_weights": {key: round(value, 4) for key, value in normalized_weights.items()},
        "score_contributions": {key: round(value, 4) for key, value in contributions.items()},
        "score_penalties": {},
        "score_trace": {
            "scoring_model": CURRENT_SCORING_MODEL,
            "scoring_version": SCORING_VERSION,
            "raw_scores": {key: round(value, 4) for key, value in raw_scores.items()},
            "weights_total": round(sum(normalized_weights.values()), 4),
            "pre_cap_score": round(pre_cap_score, 4),
            "score_cap": round(cap, 4),
            "cap_applied": pre_cap_score > cap,
            "final_score": round(final_score, 4),
            "rounding": "Scores are rounded to 4 decimals before API serialization.",
        },
    }

# Seniority level to years mapping
SENIORITY_YEARS = {
    "junior": (0, 2),
    "mid": (2, 5),
    "senior": (5, 10),
    "lead": (8, 15),
    "principal": (10, 20),
    "staff": (10, 20),
}
