"""Explicit, taxonomy and status-aware matching of a candidate's job skills."""
from __future__ import annotations

import logging

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.candidate import Candidate
from app.models.job import Job
from app.services import skill_status
from app.services.embedding import EmbeddingProvider
from app.services.esco_service import ESCOSkillService, NormalizedSkill
from app.services.matching_types import SkillMatch, SkillMatchResult
from app.services.rag_skill_matching import RagSkillEnricher
from app.services.skill_catalog import SYNONYM_MAP, build_skill_pattern, is_job_skill_name, normalize_skill_name

logger = logging.getLogger(__name__)

BROAD_SKILL_TERMS = {
    "api",
    "automation",
    "backend",
    "backend api",
    "c# backend",
    "cloud computing",
    "container orchestration",
    "containerization",
    "containers",
    "frontend",
    "infrastructure as code",
    "java backend",
    "javascript runtime",
    "mobile development",
    "nosql",
    "python web",
    "rdbms",
    "relational database",
    "rest api",
    "rest apis",
    "restful api",
    "restful apis",
    "restful api development",
    "ui development",
    "web development",
}


class CandidateSkillMatcher:
    """Resolve skill evidence and confidence before the hybrid score is computed."""

    def __init__(self, esco: ESCOSkillService, embedder: EmbeddingProvider) -> None:
        self.esco = esco
        self._historical_feedback: set[tuple[str, str]] = set()
        self.rag = RagSkillEnricher(embedder, self._candidate_skill_names, self._status_blocks_rag)

    def _evidence_text(self, candidate: Candidate) -> str:
        """Build evidence text from candidate fields for skill matching."""
        return " ".join(
            list(candidate.experience or [])
            + list(candidate.projects or [])
            + list(candidate.education or [])
            + [candidate.raw_text or ""]
        ).lower()

    async def match(
        self,
        job: Job,
        candidate: Candidate,
        rag_session: AsyncSession | None = None,
    ) -> SkillMatchResult:
        """Compute ESCO-aware skill matching."""
        result = SkillMatchResult()

        required_skills = self._dedupe_skills(job.required_skills or [])
        optional_skills = [
            skill for skill in self._dedupe_skills(job.optional_skills or [])
                if normalize_skill_name(skill) not in {normalize_skill_name(s) for s in required_skills}
        ]
        candidate_skills = self._candidate_skill_names(candidate)

        if not required_skills and not optional_skills:
            result.required_score = 1.0
            result.skill_score = 0.5  # Neutral score when no requirements
            return result

        # Build candidate skill set with ESCO normalization
        candidate_normalized: dict[str, NormalizedSkill] = {}
        for skill in candidate_skills:
            norm = self.esco.normalize_skill(skill)
            if norm:
                candidate_normalized[skill.lower()] = norm

        # Match required skills
        esco_matches = 0

        for req_skill in required_skills:
            match = self._match_single_skill(req_skill, candidate_skills, candidate_normalized, candidate)
            if match:
                result.matched_required.append(match)
                if match.normalized:
                    esco_matches += 1
            else:
                result.missing_required.append(req_skill)
                self._record_status_rejection(result, req_skill, candidate, required=True)

        # Match optional skills
        for opt_skill in optional_skills:
            match = self._match_single_skill(opt_skill, candidate_skills, candidate_normalized, candidate)
            if match:
                result.matched_optional.append(match)
                if match.normalized:
                    esco_matches += 1
            else:
                self._record_status_rejection(result, opt_skill, candidate, required=False)

        # Fallback: check evidence text for required skills not found in structured fields
        if result.missing_required:
            evidence_text = self._evidence_text(candidate)
            still_missing: list[str] = []
            for skill in result.missing_required:
                if not self._status_rejects(skill, candidate) and self._text_mentions_skill(skill, evidence_text):
                    result.matched_required.append(
                        self._status_skill_match(skill, candidate, match_type="text", base_confidence=0.80)
                    )
                else:
                    still_missing.append(skill)
            result.missing_required = still_missing

        if result.missing_required and rag_session is not None:
            await self.rag.enrich(result, candidate, rag_session)

        # Compute scores
        total_required = len(required_skills)
        total_optional = len(optional_skills)

        result.required_score = (
            sum(match.confidence for match in result.matched_required) / total_required
            if total_required > 0 else 1.0
        )
        result.optional_score = (
            sum(match.confidence for match in result.matched_optional) / total_optional
            if total_optional > 0 else 0.0
        )

        # Weighted skill score: required skills weighted higher
        result.skill_score = (
            0.8 * result.required_score + 0.2 * result.optional_score
        )

        # ESCO coverage
        total_skills = total_required + total_optional
        result.esco_coverage = esco_matches / total_skills if total_skills > 0 else 0.0

        return result

    async def load_feedback(
        self,
        job: Job,
        candidates: list[Candidate],
        session: AsyncSession | None,
    ) -> None:
        """
        Preloads accepted recruiter feedback so skill matching can reuse it cheaply.
        """
        self._historical_feedback = set()
        if session is None or not candidates:
            return
        try:
            from app.models.skill_feedback import SkillFeedback

            candidate_ids = [candidate.id for candidate in candidates]
            result = await session.execute(
                select(SkillFeedback).where(
                    SkillFeedback.job_id == job.id,
                    SkillFeedback.candidate_id.in_(candidate_ids),
                    SkillFeedback.correct_match.is_(True),
                    (
                        (SkillFeedback.created_by_user_id == job.created_by_user_id)
                        | SkillFeedback.created_by_user_id.is_(None)
                    )
                    if job.created_by_user_id
                    else True,
                )
            )
            self._historical_feedback = {
                (feedback.candidate_id, normalize_skill_name(feedback.skill_name))
                for feedback in result.scalars().all()
            }
        except Exception:
            logger.debug("Historical feedback unavailable for matching", exc_info=True)

    def _candidate_skill_names(self, candidate: Candidate) -> list[str]:
        """
        Collects positive candidate skills while excluding negated or no-experience skills.
        """
        skills = [
            skill for skill in list(candidate.skills or [])
            if not self._status_rejects(skill, candidate)
        ]
        for detail in candidate.skills_detailed or []:
            if not isinstance(detail, dict):
                continue
            status = str(detail.get("status", "")).lower().strip()
            name = str(detail.get("name", "")).strip()
            if name and status != "no_experience" and not self._status_rejects(name, candidate):
                skills.append(name)
        return self._dedupe_skills(skills)

    @staticmethod
    def _dedupe_skills(skills: list[str]) -> list[str]:
        """
        Normalizes and de-duplicates skill names while keeping job-valid skills only.
        """
        deduped: list[str] = []
        seen: set[str] = set()
        for skill in skills:
            normalized = normalize_skill_name(skill)
            if not normalized or normalized in seen or not is_job_skill_name(normalized):
                continue
            seen.add(normalized)
            deduped.append(normalized)
        return deduped

    def _match_single_skill(
        self,
        required_skill: str,
        candidate_skills: list[str],
        candidate_normalized: dict[str, NormalizedSkill],
        candidate: Candidate,
    ) -> SkillMatch | None:
        """Match a single required skill against candidate skills."""
        req_lower = normalize_skill_name(required_skill)
        if self._status_rejects(req_lower, candidate):
            logger.debug("Required skill '%s' has status NONE in the candidate CV", required_skill)
            return None

        # Direct match - normalize both sides for comparison
        candidate_skills_lower = [normalize_skill_name(s) for s in candidate_skills]

        # Debug logging
        logger.debug(
            f"Matching skill '{required_skill}' (normalized: '{req_lower}') against candidate skills: {candidate_skills_lower[:10]}..."
        )

        if req_lower in candidate_skills_lower:
            logger.debug(f"âœ“ Direct match found for '{required_skill}'")
            return self._status_skill_match(
                required_skill,
                candidate,
                match_type="exact",
                base_confidence=1.0,
                normalized=candidate_normalized.get(req_lower),
            )

        # Curated synonym matching. Keep this narrow: broad category matches
        # like "python" <-> "java" are not acceptable for job-fit ranking.
        req_synonyms = SYNONYM_MAP.get(req_lower, set())
        for cand_skill in candidate_skills:
            cand_lower = normalize_skill_name(cand_skill)
            if self._is_broad_to_specific_match(req_lower, cand_lower):
                continue
            cand_synonyms = SYNONYM_MAP.get(cand_lower, set())
            if cand_lower in req_synonyms or req_lower in cand_synonyms:
                logger.debug(f"âœ“ Synonym match found for '{required_skill}' via '{cand_skill}'")
                return self._status_skill_match(
                    required_skill,
                    candidate,
                    match_type="related" if self._is_broad_skill_term(req_lower) else "synonym",
                    base_confidence=0.85,
                    normalized=candidate_normalized.get(cand_lower),
                    matched_skill=cand_lower,
                )

        # ESCO-based matching
        req_norm = self.esco.normalize_skill(required_skill)
        if req_norm:
            # Check if any candidate skill matches via ESCO
            for cand_skill, cand_norm in candidate_normalized.items():
                # Same ESCO URI
                if cand_norm and cand_norm.esco_uri == req_norm.esco_uri:
                    logger.debug(f"âœ“ ESCO match found for '{required_skill}' via '{cand_skill}'")
                    return self._status_skill_match(
                        required_skill,
                        candidate,
                        match_type="synonym",
                        base_confidence=0.95,
                        normalized=cand_norm,
                        matched_skill=cand_skill,
                    )

            # Check related skills
            related = self.esco.get_related_skills(required_skill, depth=1)
            for rel in related:
                for cand_skill, cand_norm in candidate_normalized.items():
                    if cand_norm and cand_norm.esco_uri == rel.skill.esco_uri:
                        logger.debug(f"âœ“ ESCO related match for '{required_skill}' via '{cand_skill}'")
                        return self._status_skill_match(
                            required_skill,
                            candidate,
                            match_type="related",
                            base_confidence=rel.similarity_score,
                            normalized=cand_norm,
                            matched_skill=cand_skill,
                        )

        # Additional detected skills are grounded but outside the catalog, so keep
        # them as weak evidence rather than treating them as exact catalog matches.
        uncatalogued = {normalize_skill_name(skill) for skill in (candidate.uncatalogued_skills or [])}
        if req_lower in uncatalogued:
            return self._status_skill_match(
                required_skill,
                candidate,
                match_type="uncatalogued",
                base_confidence=0.40,
                normalized=req_norm,
                evidence_cap=False,
            )

        # Final fallback: match token-safe mentions in the raw CV text, including
        # curated synonyms such as SQLAlchemy -> SQL and AWS certified -> AWS certificate.
        raw_candidates = [required_skill, *sorted(SYNONYM_MAP.get(req_lower, set()))]
        for raw_skill in raw_candidates:
            raw_lower = raw_skill.lower().strip()
            if self._is_broad_to_specific_match(req_lower, raw_lower):
                continue
            if self._status_rejects(raw_lower, candidate):
                continue
            if self._raw_text_has_non_stuffed_skill(raw_lower, candidate):
                return self._status_skill_match(
                    required_skill,
                    candidate,
                    match_type="text",
                    base_confidence=0.80 if raw_lower == req_lower else 0.75,
                    normalized=req_norm,
                    matched_skill=raw_lower,
                    evidence_cap=False,
                )

        if (candidate.id, req_lower) in self._historical_feedback:
            logger.info(
                "Matched via historical feedback",
                extra={"candidate_id": candidate.id, "skill": required_skill},
            )
            return SkillMatch(
                skill=required_skill,
                normalized=req_norm,
                match_type="historical_feedback",
                confidence=0.70,
            )

        logger.debug(f"âœ— No match found for '{required_skill}'")
        return None

    def _skill_statuses(self, candidate: Candidate) -> dict[str, skill_status.SkillStatusResult]:
        """
        Loads the stored skill statuses of a candidate once per matching run.
        """
        cache = self.__dict__.setdefault("_status_cache", {})
        key = id(candidate)
        if key not in cache:
            # Keep the candidate referenced so its id() cannot be reused mid-run.
            cache[key] = [candidate, skill_status.candidate_skill_statuses(candidate), None]
        return cache[key][1]

    def _status_for(self, skill: str, candidate: Candidate) -> skill_status.SkillStatusResult:
        """
        Returns the stored status for a skill. A skill with no stored status (legacy rows,
        raw-text fallbacks) is assessed from the CV sentences by the shared module.
        """
        normalized = normalize_skill_name(skill)
        statuses = self._skill_statuses(candidate)
        if normalized not in statuses:
            entry = self.__dict__["_status_cache"][id(candidate)]
            if entry[2] is None:
                entry[2] = skill_status.split_cv_sentences(candidate.raw_text or "")
            statuses[normalized] = skill_status.aggregate(
                normalized, skill_status.assess_sentences(normalized, entry[2])
            )
        return statuses[normalized]

    def _status_rejects(self, skill: str, candidate: Candidate) -> bool:
        """
        Checks whether the CV says the candidate does not have the skill (NONE).
        """
        return self._status_for(skill, candidate).status == skill_status.NONE

    def _status_blocks_rag(self, skill: str, candidate: Candidate) -> bool:
        """
        RAG partial credit needs more than a mention: the CV must not say the
        candidate lacks the skill (NONE) or is only learning it (LEARNING).
        """
        return self._status_for(skill, candidate).status in (skill_status.NONE, skill_status.LEARNING)

    def _record_status_rejection(
        self,
        result: SkillMatchResult,
        skill: str,
        candidate: Candidate,
        required: bool,
    ) -> None:
        """
        Notes a skill rejected because of its NONE status, for explainability.
        """
        status = self._status_for(skill, candidate)
        if status.status != skill_status.NONE:
            return
        result.rejected_by_status.append({
            "skill": normalize_skill_name(skill),
            "required": required,
            "status": status.status,
            "status_source": status.source,
            "evidence": status.evidence_sentence,
            "confidence": 0.0,
        })

    def _status_skill_match(
        self,
        skill: str,
        candidate: Candidate,
        *,
        match_type: str,
        base_confidence: float,
        normalized: NormalizedSkill | None = None,
        matched_skill: str | None = None,
        evidence_cap: bool = True,
    ) -> SkillMatch:
        """
        Builds a SkillMatch whose confidence is capped by the skill's stored status:
        LEARNING <= 0.60, WEAK <= 0.80, HAS keeps the evidence rule (<= 0.80 when the
        CV has no supporting evidence for it).
        """
        status = self._status_for(skill, candidate)
        if status.status == skill_status.HAS and matched_skill and not status.evidence:
            # A synonym match takes the status of the candidate skill that matched.
            status = self._status_for(matched_skill, candidate)
        cap = skill_status.STATUS_CONFIDENCE_CAP[status.status]
        if status.status == skill_status.HAS and evidence_cap and not self._candidate_has_skill_evidence(skill, candidate):
            cap = min(cap, 0.80)
        return SkillMatch(
            skill=skill,
            normalized=normalized,
            match_type=match_type,
            confidence=min(base_confidence, cap),
            status=status.status,
            status_source=status.source,
            evidence=status.evidence_sentence,
            confidence_cap=cap,
        )

    def _candidate_has_skill_evidence(self, skill: str, candidate: Candidate) -> bool:
        """
        Checks for positive evidence of a HAS skill: a sentence a rule or the LLM
        resolved as HAS, a HAS sentence in Experience/Projects, a legacy detailed skill
        with context, a mention in experience/projects/education, or a non-stuffed
        raw-text mention. A bare default mention (e.g. keyword stuffing) is not evidence.
        """
        status = self._status_for(skill, candidate)
        if status.status != skill_status.HAS:
            return False
        if any(
            item.status == skill_status.HAS
            and (item.source != skill_status.SOURCE_DEFAULT or item.section in skill_status.EVIDENCE_SECTIONS)
            for item in status.evidence
        ):
            return True
        skill_lower = normalize_skill_name(skill)
        for detail in candidate.skills_detailed or []:
            if (
                isinstance(detail, dict)
                and "evidence" not in detail  # legacy rows; new rows are judged above
                and normalize_skill_name(str(detail.get("name", ""))) == skill_lower
                and str(detail.get("status", "")).lower().strip() in {"has_experience", "unknown"}
                and str(detail.get("context", "")).strip()
            ):
                return True
        evidence_text = " ".join(
            list(candidate.experience or [])[:20]
            + list(candidate.projects or [])[:20]
            + list(candidate.education or [])[:10]
        ).lower()
        if self._text_mentions_skill(skill_lower, evidence_text):
            return True
        return self._raw_text_has_non_stuffed_skill(skill_lower, candidate)

    @staticmethod
    def _text_mentions_skill(skill: str, text: str) -> bool:
        """
        Checks whether text names the skill; its status is decided by skill_status.
        """
        return bool(build_skill_pattern(skill).search(str(text or "").lower()))

    @staticmethod
    def _is_broad_skill_term(skill: str) -> bool:
        """
        Checks whether a skill term is broad enough to need stricter matching.
        """
        return normalize_skill_name(skill) in BROAD_SKILL_TERMS

    def _is_broad_to_specific_match(self, required_skill: str, candidate_skill: str) -> bool:
        """
        Prevents broad category terms from matching unrelated specific skills.
        """
        return (
            not self._is_broad_skill_term(required_skill)
            and self._is_broad_skill_term(candidate_skill)
        )

    def _raw_text_has_non_stuffed_skill(self, skill: str, candidate: Candidate) -> bool:
        """
        Detects a raw-text skill mention without rewarding keyword stuffing.
        """
        raw_text = (candidate.raw_text or "").lower()
        if not self._text_mentions_skill(skill, raw_text):
            return False
        tokens = [token for token in raw_text.replace("/", " ").replace(",", " ").split() if token]
        if not tokens:
            return False
        skill_mentions = len(build_skill_pattern(skill).findall(raw_text))
        if skill_mentions > 10:
            return False
        unique_ratio = len(set(tokens)) / len(tokens)
        return unique_ratio >= 0.35
