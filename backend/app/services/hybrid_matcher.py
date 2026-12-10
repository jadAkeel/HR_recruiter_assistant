"""
Hybrid Matching Engine for CV-to-Job matching.

Coordinates skill evidence, semantic similarity and bounded scoring:
- ESCO-based skill matching with semantic understanding
- Vector embeddings for semantic similarity
- Structured scoring (experience, education, seniority)
- Cross-encoder re-ranking for top candidates
"""
from __future__ import annotations

import asyncio
import logging

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.candidate import Candidate
from app.models.job import Job
from app.services.candidate_text import build_candidate_embedding_text_from_candidate
from app.services.esco_service import ESCOSkillService, get_esco_service
from app.services.embedding import (
    EmbeddingProvider,
    embedding_metadata_for_text,
    get_embedding_service,
    is_embedding_quality_text,
    is_hash_fallback_vector,
    validate_embedding_vector,
)
from app.services import skill_status
from app.services.project_semantic import (
    compute_junior_evidence_year_credit,
    compute_junior_project_semantic_bonus,
    is_junior_job,
)
from app.services.vector_store import VectorStore

from app.services.matching_scoring import (
    BASE_SCORE_KEYS as BASE_SCORE_KEYS,
    CURRENT_SCORING_MODEL as CURRENT_SCORING_MODEL,
    CURRENT_CROSS_ENCODER_SCORING_MODEL as CURRENT_CROSS_ENCODER_SCORING_MODEL,
    CURRENT_SCORING_MODELS as CURRENT_SCORING_MODELS,
    SCORING_VERSION as SCORING_VERSION,
    CROSS_ENCODER_MAX_ADJUSTMENT as CROSS_ENCODER_MAX_ADJUSTMENT,
    DEFAULT_WEIGHTS as DEFAULT_WEIGHTS,
    BASE_SCORING_FORMULA as BASE_SCORING_FORMULA,
    CROSS_ENCODER_SCORING_FORMULA as CROSS_ENCODER_SCORING_FORMULA,
    clamp_score as clamp_score,
    normalized_base_score_weights as normalized_base_score_weights,
    required_skill_score_cap_from_coverage as required_skill_score_cap_from_coverage,
    required_skill_score_cap_reason_from_coverage as required_skill_score_cap_reason_from_coverage,
    is_interview_blended_reasoning as is_interview_blended_reasoning,
    is_current_scoring_reasoning as is_current_scoring_reasoning,
    semantic_score_from_reasoning as semantic_score_from_reasoning,
    compute_cross_encoder_adjusted_score as compute_cross_encoder_adjusted_score,
    compute_seniority_score as compute_seniority_score,
    compute_explainable_score as compute_explainable_score,
    SENIORITY_YEARS as SENIORITY_YEARS,
)

# Re-export result types for existing API, report and benchmark imports.
from app.services.matching_types import (
    HybridMatchResult as HybridMatchResult,
    MatchReasoning as MatchReasoning,
    SkillMatch as SkillMatch,
    SkillMatchResult as SkillMatchResult,
)
from app.services.skill_matching import CandidateSkillMatcher

logger = logging.getLogger(__name__)


class HybridMatchingEngine:
    """
    Main matching orchestrator with hybrid scoring.

    Combines multiple signals:
    - ESCO-based skill matching
    - Semantic similarity via embeddings
    - Structured factors (experience, education, seniority)
    - Cross-encoder re-ranking
    """

    def __init__(
        self,
        esco_service: ESCOSkillService | None = None,
        embedding_service: EmbeddingProvider | None = None,
        weights: dict[str, float] | None = None,
    ):
        """
        Initializes the hybrid matching engine with ESCO, embeddings, and weights.
        """
        self.esco = esco_service or get_esco_service()
        self.embedder = embedding_service or get_embedding_service()
        self.weights = {**DEFAULT_WEIGHTS, **(weights or {})}
        self.skills = CandidateSkillMatcher(self.esco, self.embedder)

    async def match(
        self,
        job: Job,
        candidates: list[Candidate],
        top_k: int = 10,
        enable_cross_encoder: bool = True,
        cross_encoder_top_k: int = 0,
        vector_store: VectorStore | None = None,
        rag_session: AsyncSession | None = None,
    ) -> list[HybridMatchResult]:
        """
        Execute full matching pipeline.

        Args:
            job: Job to match against
            candidates: List of candidates to evaluate
            top_k: Number of top results to return
            enable_cross_encoder: Whether to use cross-encoder re-ranking
            cross_encoder_top_k: How many top candidates to re-rank
            vector_store: Optional VectorStore for cached embeddings

        Returns:
            List of HybridMatchResult sorted by final_score descending
        """
        if not candidates:
            logger.info("No candidates to match")
            return []

        logger.info(
            "Matching pipeline started",
            extra={
                "job_id": job.id,
                "job_title": job.title,
                "candidate_count": len(candidates),
                "cross_encoder": enable_cross_encoder,
            },
        )

        rag_session = rag_session or (vector_store.session if vector_store is not None else None)
        await self.skills.load_feedback(job, candidates, rag_session)

        job_embedding = await self._embed_job(job)
        candidate_embeddings = await self._embed_candidates(
            candidates, vector_store, job_embedding_available=job_embedding is not None,
        )
        semantic_scores = self._semantic_scores(job_embedding, candidate_embeddings)
        logger.info("Step 3/4: Computing skill & semantic scores for %d candidates...", len(candidates))
        results: list[HybridMatchResult] = []

        for i, candidate in enumerate(candidates):
            semantic_score = semantic_scores.get(i, 0.0)
            result = await self._compute_match(job, candidate, semantic_score, rag_session=rag_session)
            if result:
                results.append(result)

        # Sort by initial score
        results.sort(key=lambda r: (-r.final_score, r.candidate_id))

        # Cross-encoder re-ranking for top candidates
        if enable_cross_encoder and cross_encoder_top_k > 0:
            top_n = min(cross_encoder_top_k, len(results))
            logger.info("Step 4/4: Cross-encoder re-ranking top %d candidates...", top_n)
            cross_scores = await self._cross_encoder_rerank(job, [r.candidate_id for r in results[:top_n]], candidates)

            for result in results[:top_n]:
                if result.candidate_id in cross_scores:
                    cross_score = cross_scores[result.candidate_id]
                    base_score = result.final_score
                    result.cross_encoder_score = cross_score

                    # Recompute final score with cross-encoder
                    result.final_score = self._compute_final_score_with_cross_encoder(
                        result, cross_score
                    )
                    self._apply_cross_encoder_explanation(result, cross_score, base_score)
                    logger.info(
                        "Cross-encoder adjustment applied",
                        extra={
                            "job_id": job.id,
                            "candidate_id": result.candidate_id,
                            "base_score": round(base_score, 4),
                            "cross_encoder_score": round(clamp_score(cross_score), 4),
                            "adjustment": result.reasoning.score_trace.get("cross_encoder_adjustment"),
                            "final_score": result.final_score,
                        },
                    )

        # Final sort
        results.sort(key=lambda r: (-r.final_score, r.candidate_id))

        top_results = results[:top_k]
        if top_results:
            logger.info(
                "Matching complete",
                extra={
                    "job_id": job.id,
                    "top_score": top_results[0].final_score,
                    "top_candidate": top_results[0].candidate_id,
                    "results_count": len(top_results),
                    "cross_encoder_used": enable_cross_encoder and cross_encoder_top_k > 0,
                },
            )
        else:
            logger.warning("Matching complete â€” no candidates scored above zero")

        return top_results

    async def _embed_job(self, job: Job) -> list[float] | None:
        """Compute one validated job vector, or disable semantic scoring for this run."""
        job_text = f"{job.title or ''} {job.description}"
        logger.info("Step 1/4: Computing job embedding...")
        semantic_enabled = settings.embedding_provider.lower() != "hash"
        if not semantic_enabled:
            job_embedding_vec = None
            logger.info("Semantic scoring disabled for hash embedding provider")
        elif not is_embedding_quality_text(job_text):
            job_embedding_vec = None
            logger.warning("Job text too short for semantic embedding", extra={"job_id": job.id})
        else:
            try:
                job_embedding_vec = (await self.embedder.embed([job_text]))[0]
                validate_embedding_vector(job_embedding_vec)
                logger.info("Job embedding computed", extra={"dimension": len(job_embedding_vec)})
            except Exception as e:
                logger.warning("Job embedding failed; semantic score disabled", extra={"error_type": type(e).__name__})
                job_embedding_vec = None
        return job_embedding_vec

    async def _embed_candidates(
        self,
        candidates: list[Candidate],
        vector_store: VectorStore | None,
        job_embedding_available: bool,
    ) -> list[list[float] | None]:
        """Reuse valid cached vectors and batch-compute the missing candidates."""
        logger.info("Step 2/4: Computing candidate embeddings (batch)...")
        candidate_texts = [self._build_candidate_text(c) for c in candidates]

        # Try to load cached embeddings from vector store
        candidate_embeddings: list[list[float] | None] = [None] * len(candidates)
        uncached_indices: list[int] = []
        uncached_texts: list[str] = []

        if vector_store is not None:
            for i, candidate in enumerate(candidates):
                emb = await self._get_cached_embedding(vector_store, candidate)
                if emb is not None:
                    candidate_embeddings[i] = emb
                else:
                    if is_embedding_quality_text(candidate_texts[i]):
                        uncached_indices.append(i)
                        uncached_texts.append(candidate_texts[i])
            if uncached_indices:
                logger.info("Cache miss for %d/%d candidates, computing embeddings...",
                            len(uncached_indices), len(candidates))
        else:
            for i, text in enumerate(candidate_texts):
                if is_embedding_quality_text(text):
                    uncached_indices.append(i)
                    uncached_texts.append(text)

        if job_embedding_available and uncached_texts:
            try:
                batch_embeddings = await self.embedder.embed(uncached_texts)
                for idx, emb in zip(uncached_indices, batch_embeddings):
                    candidate_embeddings[idx] = emb
                # Batch-store embeddings in vector store (single commit)
                if vector_store is not None:
                    for idx, emb in zip(uncached_indices, batch_embeddings):
                        await vector_store.upsert_embedding(
                            entity_type="candidate",
                            entity_id=candidates[idx].id,
                            embedding=emb,
                            metadata=embedding_metadata_for_text(candidate_texts[idx]),
                            commit=False,
                        )
                    await vector_store.session.commit()
                logger.info("Candidate embeddings computed", extra={"count": len(batch_embeddings)})
            except Exception as e:
                logger.warning("Batch embedding failed", extra={"error": str(e)})
                for idx in uncached_indices:
                    candidate_embeddings[idx] = None
        return candidate_embeddings

    @staticmethod
    def _semantic_scores(
        job_embedding_vec: list[float] | None,
        candidate_embeddings: list[list[float] | None],
    ) -> dict[int, float]:
        """Compute bounded cosine scores for candidates with compatible vectors."""
        import numpy as np


        if job_embedding_vec is not None:
            job_vec = np.array(job_embedding_vec, dtype=np.float32)
            job_norm = np.linalg.norm(job_vec)
            if job_norm == 0:
                job_norm = 1.0

            # Vectorized cosine similarity across all candidates at once
            valid_indices: list[int] = []
            valid_vectors: list[np.ndarray] = []
            for i, emb in enumerate(candidate_embeddings):
                if emb is not None and len(emb) == len(job_embedding_vec):
                    valid_indices.append(i)
                    valid_vectors.append(np.array(emb, dtype=np.float32))

            if valid_vectors:
                vectors = np.stack(valid_vectors)
                norms = np.linalg.norm(vectors, axis=1)
                norms[norms == 0] = 1.0
                similarities = np.dot(vectors, job_vec) / (job_norm * norms)
                similarities = np.clip(similarities, 0.0, 1.0)

                semantic_scores: dict[int, float] = {}
                for v, sim in zip(valid_indices, similarities):
                    semantic_scores[v] = float(sim)
            else:
                semantic_scores = {}
        else:
            semantic_scores = {}
        return semantic_scores

    async def _compute_match(
        self,
        job: Job,
        candidate: Candidate,
        semantic_score: float = 0.0,
        rag_session: AsyncSession | None = None,
    ) -> HybridMatchResult | None:
        """Compute match between a job and candidate."""
        try:
            if rag_session is not None and not self.skills._historical_feedback:
                await self.skills.load_feedback(job, [candidate], rag_session)
            # Skill matching
            skill_result = await self._compute_skill_match(job, candidate, rag_session=rag_session)

            # Estimated years for frontend compatibility
            estimated_years = candidate.total_years_experience
            junior_evidence_year_credit, junior_evidence_signals = self._compute_junior_evidence_year_credit(
                job,
                candidate,
            )
            actual_years = max(0.0, float(estimated_years or 0.0))
            effective_years = max(actual_years, junior_evidence_year_credit)
            years_score = min(1.0, effective_years / 10.0)

            # Experience/seniority matching
            seniority_years = effective_years if estimated_years is not None or junior_evidence_year_credit > 0 else None
            seniority_score = compute_seniority_score(job.seniority, seniority_years)

            project_semantic_bonus = self._compute_junior_project_semantic_bonus(job, candidate)
            effective_semantic_score = max(semantic_score, project_semantic_bonus)

            # Build reasoning
            reasoning = self._build_reasoning(
                job,
                candidate,
                skill_result,
                effective_semantic_score,
                seniority_score,
                years_score,
                raw_semantic_score=semantic_score,
                project_semantic_bonus=project_semantic_bonus,
                junior_evidence_year_credit=junior_evidence_year_credit,
                junior_evidence_signals=junior_evidence_signals,
            )

            # Compute final score
            final_score = self._compute_final_score(
                skill_result, effective_semantic_score, seniority_score, years_score
            )

            # Ensure score is bounded [0, 1]
            final_score = round(max(0.0, min(1.0, final_score)), 4)
            reasoning.score_trace["final_score"] = final_score
            logger.debug(
                "Candidate match score computed",
                extra={
                    "job_id": job.id,
                    "candidate_id": candidate.id,
                    "final_score": final_score,
                    "required_score": round(skill_result.required_score, 4),
                    "optional_score": round(skill_result.optional_score, 4),
                    "semantic_score": round(effective_semantic_score, 4),
                    "pre_cap_score": reasoning.pre_cap_score,
                    "score_cap": reasoning.score_cap,
                    "scoring_model": reasoning.scoring_model,
                },
            )

            return HybridMatchResult(
                candidate_id=candidate.id,
                final_score=final_score,
                skill_match=skill_result,
                semantic_score=effective_semantic_score,
                cross_encoder_score=None,  # Will be set during re-ranking
                reasoning=reasoning,
                estimated_years=estimated_years,
                years_score=years_score,
            )
        except Exception as e:
            logger.error(f"Match computation failed for candidate {candidate.id}: {e}")
            return None

    def _is_junior_job(self, job: Job) -> bool:
        """
        Checks whether a job should use junior-project semantic support.
        """
        return is_junior_job(job)

    def _compute_junior_project_semantic_bonus(self, job: Job, candidate: Candidate) -> float:
        """
        Computes the capped semantic bonus from relevant junior project evidence.
        """
        return compute_junior_project_semantic_bonus(job, candidate)

    def _compute_junior_evidence_year_credit(self, job: Job, candidate: Candidate) -> tuple[float, list[str]]:
        """
        Computes junior experience credit from internships and certificates.
        """
        return compute_junior_evidence_year_credit(job, candidate)


    async def _compute_skill_match(
        self, job: Job, candidate: Candidate, rag_session: AsyncSession | None = None,
    ) -> SkillMatchResult:
        return await self.skills.match(job, candidate, rag_session)

    async def _apply_rag_enrichment(
        self, result: SkillMatchResult, candidate: Candidate, session: AsyncSession,
    ) -> None:
        await self.skills.rag.enrich(result, candidate, session)

    def _build_candidate_text(self, candidate: Candidate) -> str:
        """Build text representation of candidate for embedding."""
        return build_candidate_embedding_text_from_candidate(candidate)

    def _compute_seniority_match(self, job: Job, candidate: Candidate) -> float:
        """Compute seniority match score."""
        return compute_seniority_score(job.seniority, candidate.total_years_experience)

    def _build_reasoning(
        self,
        job: Job,
        candidate: Candidate,
        skill_result: SkillMatchResult,
        semantic_score: float,
        seniority_score: float,
        years_score: float,
        raw_semantic_score: float | None = None,
        project_semantic_bonus: float = 0.0,
        junior_evidence_year_credit: float = 0.0,
        junior_evidence_signals: list[str] | None = None,
    ) -> MatchReasoning:
        """Build detailed reasoning for the match."""
        reasoning = MatchReasoning()
        junior_evidence_signals = junior_evidence_signals or []

        # Score breakdown
        reasoning.score_breakdown = {
            "skill_required": skill_result.required_score,
            "skill_optional": skill_result.optional_score,
            "semantic": semantic_score,
            "experience": years_score,
            "seniority": seniority_score,
        }
        if project_semantic_bonus > 0:
            reasoning.score_breakdown["raw_semantic"] = raw_semantic_score or 0.0
            reasoning.score_breakdown["project_semantic_bonus"] = project_semantic_bonus
        if junior_evidence_year_credit > 0:
            reasoning.score_breakdown["junior_evidence_year_credit"] = junior_evidence_year_credit
        total_required = len(skill_result.matched_required) + len(skill_result.missing_required)
        scoring = compute_explainable_score(
            required_score=skill_result.required_score,
            optional_score=skill_result.optional_score,
            semantic_score=semantic_score,
            years_score=years_score,
            seniority_score=seniority_score,
            has_required_skills=total_required > 0,
            weights=self.weights,
        )
        reasoning.scoring_model = CURRENT_SCORING_MODEL
        reasoning.scoring_formula = BASE_SCORING_FORMULA
        if project_semantic_bonus > 0:
            reasoning.scoring_formula += "; junior project evidence supplied the semantic score boost"
        if junior_evidence_year_credit > 0:
            reasoning.scoring_formula += "; junior internship/certificate evidence supplied experience credit"
        reasoning.score_weights = scoring["score_weights"]
        reasoning.score_contributions = scoring["score_contributions"]
        reasoning.score_penalties = scoring["score_penalties"]
        reasoning.score_trace = {
            **scoring["score_trace"],
            "job_id": job.id,
            "candidate_id": candidate.id,
            "required_matched_count": len(skill_result.matched_required),
            "required_total": total_required,
            "optional_matched_count": len(skill_result.matched_optional),
            "rag_matched_count": skill_result.rag_matched_count,
            "rag_enriched_skills": skill_result.rag_enriched_skills,
            "rag_evidence": skill_result.rag_evidence,
            "rag_rejected": skill_result.rag_rejected,
            "required_confidence_sum": round(sum(match.confidence for match in skill_result.matched_required), 4),
            "optional_confidence_sum": round(sum(match.confidence for match in skill_result.matched_optional), 4),
            "required_score_type": "confidence_weighted_coverage",
            "optional_score_type": "confidence_weighted_coverage",
            "junior_evidence_year_credit": round(junior_evidence_year_credit, 4),
            "junior_evidence_signals": junior_evidence_signals,
            "skill_statuses": [
                {**match.to_dict(), "required": required}
                for required, matches in ((True, skill_result.matched_required), (False, skill_result.matched_optional))
                for match in matches
            ] + skill_result.rejected_by_status,
            "skill_status_caps": {
                label.lower(): cap for label, cap in skill_status.STATUS_CONFIDENCE_CAP.items()
            },
        }
        reasoning.pre_cap_score = scoring["pre_cap_score"]
        reasoning.score_cap = scoring["score_cap"]
        reasoning.score_cap_reason = scoring["score_cap_reason"]

        # Matched and missing skills
        reasoning.matched_skills = [m.skill for m in skill_result.matched_required]
        reasoning.missing_skills = skill_result.missing_required.copy()
        reasoning.rag_matched_count = skill_result.rag_matched_count
        reasoning.rag_enriched_skills = skill_result.rag_enriched_skills.copy()
        reasoning.rag_evidence = dict(skill_result.rag_evidence)

        # Strengths
        if skill_result.required_score >= 0.8:
            reasoning.strengths.append("Strong skill match")
        if semantic_score >= 0.7:
            reasoning.strengths.append("Good semantic alignment")
        if project_semantic_bonus > 0:
            reasoning.strengths.append("Relevant project evidence for junior role")
        if "internship_experience" in junior_evidence_signals:
            reasoning.strengths.append("Internship experience supports junior readiness")
        if "relevant_certificate" in junior_evidence_signals:
            reasoning.strengths.append("Relevant certificate supports junior readiness")
        if skill_result.rag_matched_count:
            reasoning.strengths.append(
                "Partial credit from related-skill evidence: " + ", ".join(skill_result.rag_enriched_skills)
            )
        if seniority_score >= 0.8:
            reasoning.strengths.append("Experience level matches role")

        # Gaps
        if skill_result.missing_required:
            reasoning.gaps.append(f"Missing required skills: {', '.join(skill_result.missing_required[:3])}")
        if seniority_score < 0.5:
            reasoning.gaps.append("Experience level below requirements")

        # Overqualification check
        job_seniority = (job.seniority or "").lower()
        if job_seniority and candidate.total_years_experience:
            expected_range = SENIORITY_YEARS.get(job_seniority, (0, 10))
            if candidate.total_years_experience > expected_range[1] + 2:
                reasoning.overqualified = True
                reasoning.gaps.append("Potentially overqualified")

        # Seniority match classification
        if seniority_score >= 0.9:
            reasoning.seniority_match = "exact"
        elif seniority_score < 0.5:
            reasoning.seniority_match = "under"
        elif reasoning.overqualified:
            reasoning.seniority_match = "over"
        else:
            reasoning.seniority_match = "acceptable"

        # Recommendations
        if skill_result.required_score < 0.5:
            reasoning.recommendations.append("Consider if transferable skills apply")
        if reasoning.overqualified:
            reasoning.recommendations.append("Discuss career goals and role fit")

        return reasoning

    def _compute_final_score(
        self,
        skill_result: SkillMatchResult,
        semantic_score: float,
        seniority_score: float,
        years_score: float = 0.0,
    ) -> float:
        """Compute final weighted score without cross-encoder."""
        total_required = len(skill_result.matched_required) + len(skill_result.missing_required)
        scoring = compute_explainable_score(
            required_score=skill_result.required_score,
            optional_score=skill_result.optional_score,
            semantic_score=semantic_score,
            years_score=years_score,
            seniority_score=seniority_score,
            has_required_skills=total_required > 0,
            weights=self.weights,
        )
        return scoring["final_score"]

    def _compute_final_score_with_cross_encoder(
        self,
        result: HybridMatchResult,
        cross_score: float,
    ) -> float:
        """Compute final score with a bounded cross-encoder adjustment."""
        cross_weight = clamp_score(self.weights.get("cross_encoder", DEFAULT_WEIGHTS["cross_encoder"]))
        scoring = compute_cross_encoder_adjusted_score(
            base_score=result.final_score,
            cross_score=cross_score,
            score_cap=self._required_skill_score_cap(result.skill_match),
            cross_weight=cross_weight,
        )
        return scoring["final_score"]

    def _apply_cross_encoder_explanation(
        self,
        result: HybridMatchResult,
        cross_score: float,
        base_score: float,
    ) -> None:
        """
        Adds cross-encoder adjustment details to the reasoning payload.
        """
        scoring = compute_cross_encoder_adjusted_score(
            base_score=base_score,
            cross_score=cross_score,
            score_cap=self._required_skill_score_cap(result.skill_match),
            cross_weight=self.weights.get("cross_encoder", DEFAULT_WEIGHTS["cross_encoder"]),
        )
        cross_weight = scoring["cross_encoder_weight"]
        adjustment = scoring["cross_encoder_adjustment"]
        result.reasoning.scoring_model = CURRENT_CROSS_ENCODER_SCORING_MODEL
        result.reasoning.scoring_formula = CROSS_ENCODER_SCORING_FORMULA
        result.reasoning.score_breakdown = {
            **result.reasoning.score_breakdown,
            "cross_encoder": cross_score,
            "base_hybrid": base_score,
            "cross_encoder_adjustment": adjustment,
        }
        result.reasoning.score_weights = {
            **result.reasoning.score_weights,
            "cross_encoder_adjustment": cross_weight,
        }
        if adjustment > 0:
            result.reasoning.score_contributions = {
                **result.reasoning.score_contributions,
                "cross_encoder_adjustment": adjustment,
            }
            result.reasoning.score_penalties = {}
        elif adjustment < 0:
            result.reasoning.score_penalties = {
                "cross_encoder_adjustment": abs(adjustment),
            }
        else:
            result.reasoning.score_penalties = {}
        result.reasoning.pre_cap_score = scoring["pre_cap_score"]
        result.reasoning.score_cap = self._required_skill_score_cap(result.skill_match)
        result.reasoning.score_cap_reason = self._required_skill_score_cap_reason(result.skill_match)
        result.reasoning.score_trace = {
            **result.reasoning.score_trace,
            "scoring_model": CURRENT_CROSS_ENCODER_SCORING_MODEL,
            "cross_encoder_score": scoring["cross_encoder_score"],
            "base_hybrid_score": scoring["base_score"],
            "cross_encoder_weight": cross_weight,
            "cross_encoder_weighted_delta": scoring["cross_encoder_weighted_delta"],
            "cross_encoder_adjustment": adjustment,
            "cross_encoder_max_adjustment": scoring["cross_encoder_max_adjustment"],
            "pre_cap_score": result.reasoning.pre_cap_score,
            "score_cap": round(result.reasoning.score_cap, 4),
            "cap_applied": result.reasoning.pre_cap_score > result.reasoning.score_cap,
            "final_score": round(result.final_score, 4),
        }

    def _required_skill_score_cap(self, skill_result: SkillMatchResult) -> float:
        """
        Returns the score cap implied by required-skill coverage.
        """
        total_required = len(skill_result.matched_required) + len(skill_result.missing_required)
        return required_skill_score_cap_from_coverage(skill_result.required_score, total_required > 0)

    def _required_skill_score_cap_reason(self, skill_result: SkillMatchResult) -> str:
        """
        Explains the required-skill cap for the match reasoning.
        """
        total_required = len(skill_result.matched_required) + len(skill_result.missing_required)
        return required_skill_score_cap_reason_from_coverage(skill_result.required_score, total_required > 0)

    async def _get_cached_embedding(self, vector_store: VectorStore, candidate: Candidate) -> list[float] | None:
        """
        Loads a candidate embedding when its stored metadata still matches the candidate
        text.
        """
        try:
            from sqlalchemy import select
            from app.models.embedding import Embedding
            candidate_text = self._build_candidate_text(candidate)
            expected_metadata = embedding_metadata_for_text(candidate_text)
            stmt = select(Embedding).where(
                Embedding.entity_type == "candidate",
                Embedding.entity_id == candidate.id,
            )
            result = await vector_store.session.execute(stmt)
            row = result.scalar_one_or_none()
            if row:
                if (
                    row.provider != expected_metadata["provider"]
                    or row.model_name != expected_metadata["model_name"]
                    or row.source_hash != expected_metadata["source_hash"]
                ):
                    return None
                validate_embedding_vector(row.embedding_json)
                if row.provider != "hash" and is_hash_fallback_vector(row.embedding_json, row.source_hash):
                    # Saved while the hash fallback was silently active; recompute it.
                    return None
                return row.embedding_json
            return None
        except Exception:
            return None

    async def _cache_embedding(self, vector_store: VectorStore, candidate: Candidate, embedding: list[float]) -> None:
        """
        Stores a fresh candidate embedding with metadata for future matching runs.
        """
        try:
            candidate_text = self._build_candidate_text(candidate)
            await vector_store.upsert_embedding(
                entity_type="candidate",
                entity_id=candidate.id,
                embedding=embedding,
                metadata=embedding_metadata_for_text(candidate_text),
            )
        except Exception:
            pass

    async def _cross_encoder_rerank(
        self,
        job: Job,
        candidate_ids: list[str],
        candidates: list[Candidate],
    ) -> dict[str, float]:
        """Re-rank top candidates using cross-encoder."""
        try:
            from app.services.ollama_cross_encoder import get_ollama_cross_encoder

            cross_encoder = get_ollama_cross_encoder()

            # Build candidate texts
            candidate_map = {c.id: c for c in candidates}
            pairs = []
            ordered_ids = []

            job_text = (
                f"{job.title or ''} {job.description}. "
                f"Required skills: {', '.join(job.required_skills or [])}. "
                f"Optional skills: {', '.join(job.optional_skills or [])}."
            )
            for cid in candidate_ids:
                if cid in candidate_map:
                    candidate = candidate_map[cid]
                    text = self._build_candidate_text(candidate)
                    pairs.append((job_text, text))
                    ordered_ids.append(cid)

            if not pairs:
                return {}

            # Keep optional deep reranking bounded so a slow local LLM does not
            # block the whole matching request.
            scores = await asyncio.wait_for(
                cross_encoder.predict(pairs),
                timeout=settings.matching_rerank_timeout_seconds,
            )

            return {
                cid: score
                for cid, score in zip(ordered_ids, scores)
                if score is not None
            }

        except asyncio.TimeoutError:
            logger.warning(
                "Cross-encoder re-ranking timed out; using base hybrid scores",
                extra={"timeout_seconds": settings.matching_rerank_timeout_seconds},
            )
            return {}
        except Exception as e:
            logger.warning(f"Cross-encoder re-ranking failed: {e}")
            return {}
