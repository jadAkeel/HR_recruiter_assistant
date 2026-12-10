"""Matching result objects and their stable serialized payloads."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.services import skill_status
from app.services.esco_service import NormalizedSkill


@dataclass
class SkillMatch:
    """Represents a matched skill with details."""
    skill: str
    normalized: NormalizedSkill | None = None
    match_type: str = "exact"  # exact, synonym, related, cluster
    confidence: float = 1.0
    years: float | None = None
    level: str | None = None
    # From app.services.skill_status: HAS / WEAK / LEARNING, who decided it
    # (rule / llm / default / legacy), and the CV sentence it was based on.
    status: str = skill_status.HAS
    status_source: str | None = None
    evidence: str | None = None
    confidence_cap: float = 1.0

    def to_dict(self) -> dict[str, Any]:
        """
        Serializes the match with its status evidence for reasoning payloads.
        """
        return {
            "skill": self.skill,
            "match_type": self.match_type,
            "confidence": self.confidence,
            "status": self.status,
            "status_source": self.status_source,
            "evidence": self.evidence,
            "confidence_cap": self.confidence_cap,
        }


@dataclass
class SkillMatchResult:
    """Result of skill matching between job and candidate."""
    matched_required: list[SkillMatch] = field(default_factory=list)
    matched_optional: list[SkillMatch] = field(default_factory=list)
    missing_required: list[str] = field(default_factory=list)
    skill_score: float = 0.0
    required_score: float = 0.0
    optional_score: float = 0.0
    esco_coverage: float = 0.0  # % of skills found in ESCO
    rag_matched_count: int = 0
    rag_enriched_skills: list[str] = field(default_factory=list)
    # Skills the CV says the candidate does not have (status NONE), with evidence.
    rejected_by_status: list[dict[str, Any]] = field(default_factory=list)
    # Why each RAG partial credit was granted, and near misses that were refused.
    rag_evidence: dict[str, dict[str, Any]] = field(default_factory=dict)
    rag_rejected: dict[str, dict[str, Any]] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """
        Serializes this object into a plain dictionary.
        """
        return {
            "matched_required": [m.to_dict() for m in self.matched_required],
            "matched_optional": [m.to_dict() for m in self.matched_optional],
            "missing_required": self.missing_required,
            "rejected_by_status": self.rejected_by_status,
            "skill_score": round(self.skill_score, 4),
            "required_score": round(self.required_score, 4),
            "optional_score": round(self.optional_score, 4),
            "esco_coverage": round(self.esco_coverage, 4),
            "rag_matched_count": self.rag_matched_count,
            "rag_enriched_skills": self.rag_enriched_skills,
            "rag_evidence": self.rag_evidence,
        }


@dataclass
class MatchReasoning:
    """Detailed reasoning for a match result."""
    scoring_model: str = "hybrid"
    scoring_formula: str = ""
    score_breakdown: dict[str, float] = field(default_factory=dict)
    score_weights: dict[str, float] = field(default_factory=dict)
    score_contributions: dict[str, float] = field(default_factory=dict)
    score_penalties: dict[str, float] = field(default_factory=dict)
    score_trace: dict[str, Any] = field(default_factory=dict)
    pre_cap_score: float = 0.0
    score_cap: float = 1.0
    score_cap_reason: str = ""
    matched_skills: list[str] = field(default_factory=list)
    missing_skills: list[str] = field(default_factory=list)
    rag_matched_count: int = 0
    rag_enriched_skills: list[str] = field(default_factory=list)
    rag_evidence: dict[str, dict[str, Any]] = field(default_factory=dict)
    strengths: list[str] = field(default_factory=list)
    gaps: list[str] = field(default_factory=list)
    overqualified: bool = False
    seniority_match: str = "unknown"  # exact, under, over
    recommendations: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        """
        Serializes this object into a plain dictionary.
        """
        return {
            "scoring_model": self.scoring_model,
            "scoring_formula": self.scoring_formula,
            "score_breakdown": {k: round(v, 4) for k, v in self.score_breakdown.items()},
            "score_weights": {k: round(v, 4) for k, v in self.score_weights.items()},
            "score_contributions": {k: round(v, 4) for k, v in self.score_contributions.items()},
            "score_penalties": {k: round(v, 4) for k, v in self.score_penalties.items()},
            "score_trace": self.score_trace,
            "pre_cap_score": round(self.pre_cap_score, 4),
            "score_cap": round(self.score_cap, 4),
            "score_cap_reason": self.score_cap_reason,
            "matched_skills": self.matched_skills,
            "missing_skills": self.missing_skills,
            "rag_matched_count": self.rag_matched_count,
            "rag_enriched_skills": self.rag_enriched_skills,
            "rag_evidence": self.rag_evidence,
            "strengths": self.strengths,
            "gaps": self.gaps,
            "overqualified": self.overqualified,
            "seniority_match": self.seniority_match,
            "recommendations": self.recommendations,
        }


@dataclass
class HybridMatchResult:
    """Complete match result from hybrid matching engine."""
    candidate_id: str
    final_score: float
    skill_match: SkillMatchResult
    semantic_score: float
    cross_encoder_score: float | None
    reasoning: MatchReasoning
    estimated_years: float | None = None
    years_score: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        """
        Serializes this object into a plain dictionary.
        """
        sm = self.skill_match
        reas = self.reasoning
        return {
            "candidate_id": self.candidate_id,
            "final_score": round(self.final_score, 4),
            "skill_score": round(sm.skill_score, 4),
            "required_score": round(sm.required_score, 4),
            "optional_score": round(sm.optional_score, 4),
            "matched_required": [m.skill for m in sm.matched_required],
            "missing_required": sm.missing_required,
            "matched_optional": [m.skill for m in sm.matched_optional],
            "cross_encoder_score": round(self.cross_encoder_score, 4) if self.cross_encoder_score is not None else None,
            "semantic_score": round(self.semantic_score, 4),
            "esco_coverage": round(sm.esco_coverage, 4),
            "scoring_model": reas.scoring_model,
            "scoring_formula": reas.scoring_formula,
            "score_breakdown": {k: round(v, 4) for k, v in reas.score_breakdown.items()},
            "score_weights": {k: round(v, 4) for k, v in reas.score_weights.items()},
            "score_contributions": {k: round(v, 4) for k, v in reas.score_contributions.items()},
            "score_penalties": {k: round(v, 4) for k, v in reas.score_penalties.items()},
            "score_trace": reas.score_trace,
            "pre_cap_score": round(reas.pre_cap_score, 4),
            "score_cap": round(reas.score_cap, 4),
            "score_cap_reason": reas.score_cap_reason,
            "matched_skills": reas.matched_skills,
            "missing_skills": reas.missing_skills,
            "rag_matched_count": reas.rag_matched_count,
            "rag_enriched_skills": reas.rag_enriched_skills,
            "rag_evidence": reas.rag_evidence,
            "strengths": reas.strengths,
            "gaps": reas.gaps,
            "overqualified": reas.overqualified,
            "seniority_match": reas.seniority_match,
            "recommendations": reas.recommendations,
            "used_cross_encoder": self.cross_encoder_score is not None,
            "estimated_years": self.estimated_years,
            "years_score": round(self.years_score, 4),
            "rank": 0,
        }
