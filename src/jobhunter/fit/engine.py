"""Hybrid 3-stage ML Fit Engine: Stage 1 Constraints + Laya System-1 + System-2 Gemini Cascade."""

from __future__ import annotations

import json
import logging
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from jobhunter.config import CandidateKB
from jobhunter.fit.constraints import Stage1Result, evaluate_stage1_constraints
from jobhunter.fit.laya_decider import LayaDecider, LayaJobFitDecision

logger = logging.getLogger(__name__)


@dataclass
class FitDecision:
    fit_score: int
    reasoning: str
    eligible: bool
    source: str  # "stage1_veto" | "hybrid_laya" | "laya_plus_gemini" | "gemini"
    stage1: Stage1Result
    laya: LayaJobFitDecision | None = None
    teacher_score: int | None = None
    matched_skills: list[str] = field(default_factory=list)
    missing_skills: list[str] = field(default_factory=list)


DEFAULT_WEIGHTS = {
    "bias": -1.75,
    "laya_apply": 1.85,
    "laya_stack": 1.35,
    "skill_recall": 1.60,
    "lexical_cosine": 0.90,
}


def _sigmoid(x: float) -> float:
    return 1.0 / (1.0 + math.exp(-max(-30.0, min(30.0, x))))


class HybridFitEngine:
    """Evaluates candidate-job fit locally with Stage 1 + Laya, escalating only borderline cases to Gemini."""

    def __init__(
        self,
        *,
        candidate_kb: CandidateKB,
        laya_decider: LayaDecider | None = None,
        gemini_scorer: Callable[[str, str, str, str], tuple[int, str]] | None = None,
        mode: str = "hybrid_laya",
        escalate_to_gemini: bool = True,
        calibration_path: Path | None = None,
        min_fit_score: int = 70,
        escalation_margin: int = 5,
        repo: Any | None = None,
    ) -> None:
        self.candidate_kb = candidate_kb
        self.laya = laya_decider
        self.gemini_scorer = gemini_scorer
        self.mode = mode.strip().lower()
        self.escalate_to_gemini = escalate_to_gemini
        self.min_fit_score = min_fit_score
        self.escalation_margin = max(0, int(escalation_margin))
        self.repo = repo
        self.weights = dict(DEFAULT_WEIGHTS)
        if calibration_path and calibration_path.exists():
            self._load_weights(calibration_path)

    def _load_weights(self, path: Path) -> None:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            w = data.get("ensemble_weights")
            if isinstance(w, dict):
                for k in self.weights:
                    if k in w:
                        self.weights[k] = float(w[k])
                logger.info("Loaded calibrated fit ensemble weights from %s", path)
        except Exception as exc:
            logger.debug("Could not load fit weights from %s: %s", path, exc)

    def _cache_key(self, role_title: str, job_description: str, cv_text: str) -> str:
        import hashlib

        raw = f"{self.mode}|{role_title.strip().lower()}|{job_description[:3000]}|{cv_text[:1500]}"
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:48]

    def _record_local_save(self, provider: str, model: str = "") -> None:
        if self.repo is None:
            return
        try:
            self.repo.record_llm_usage(
                component="fit",
                provider=provider,
                model=model,
                saved_locally=True,
            )
        except Exception:
            pass

    def _save_cache(self, cache_key: str, decision: FitDecision) -> None:
        if self.repo is None:
            return
        try:
            self.repo.save_fit_score_cache(
                cache_key=cache_key,
                fit_score=decision.fit_score,
                eligible=decision.eligible,
                source=decision.source,
                reasoning=decision.reasoning,
            )
        except Exception:
            pass

    def score_job(
        self,
        *,
        company: str,
        role_title: str,
        job_description: str,
        cv_text: str,
    ) -> FitDecision:
        # Stage 1: Deterministic hard-constraint & lexical skill coverage (<5 ms, $0)
        s1 = evaluate_stage1_constraints(
            role_title=role_title,
            job_description=job_description,
            cv_text=cv_text,
            candidate_kb=self.candidate_kb,
        )
        if not s1.eligible:
            self._record_local_save("local_rule", "stage1_veto")
            return FitDecision(
                fit_score=0,
                reasoning=f"Stage-1 veto: {s1.disqualifier_reason}",
                eligible=False,
                source="stage1_veto",
                stage1=s1,
                matched_skills=s1.matched_skills,
                missing_skills=s1.missing_skills,
            )

        # Stage 1.5: Exact fit-score cache lookup (eliminates repeat scoring across overlapping profiles)
        cache_key = self._cache_key(role_title, job_description, cv_text)
        if self.repo is not None:
            try:
                cached = self.repo.get_fit_score_cache(cache_key)
                if cached is not None:
                    self._record_local_save("local_rule", "fit_cache")
                    return FitDecision(
                        fit_score=int(cached.fit_score),
                        reasoning=f"[Cached] {cached.reasoning}",
                        eligible=bool(cached.eligible),
                        source=f"cached_{cached.source}",
                        stage1=s1,
                        matched_skills=s1.matched_skills,
                        missing_skills=s1.missing_skills,
                    )
            except Exception:
                pass

        # Pure Gemini mode if explicitly requested
        if self.mode == "gemini" and self.gemini_scorer is not None:
            g_score, g_reason = self.gemini_scorer(company, role_title, job_description, cv_text)
            dec = FitDecision(
                fit_score=g_score,
                reasoning=g_reason,
                eligible=True,
                source="gemini",
                stage1=s1,
                teacher_score=g_score,
                matched_skills=s1.matched_skills,
                missing_skills=s1.missing_skills,
            )
            self._save_cache(cache_key, dec)
            return dec

        # Stage 2/3: Laya System-1 typed decision forward pass (fast CPU encoder)
        laya_res: LayaJobFitDecision | None = None
        if self.laya is not None:
            compact_state = {
                "candidate_languages": self.candidate_kb.spoken_languages,
                "candidate_years_experience": self.candidate_kb.preferences.total_years_experience,
                "candidate_skills": self.candidate_kb.approved_skills[:25],
                "matched_skills": s1.matched_skills,
                "missing_skills": s1.missing_skills,
                "cv_summary": cv_text[:1800],
                "job_company": company,
                "job_title": role_title,
                "job_description": job_description[:2400],
            }
            laya_res = self.laya.evaluate_job_fit(compact_state)

        if laya_res is not None and laya_res.available:
            # Hard-blocker noul veto from Laya
            if laya_res.no_hard_blocker_prob < 0.25:
                self._record_local_save("local_laya", getattr(self.laya, "model_name", "laya"))
                dec = FitDecision(
                    fit_score=10,
                    reasoning=(
                        f"Laya hard-blocker gate failed (P(eligible)={laya_res.no_hard_blocker_prob:.2f}); "
                        f"missing skills: {', '.join(s1.missing_skills[:5]) or 'none'}"
                    ),
                    eligible=False,
                    source="hybrid_laya",
                    stage1=s1,
                    laya=laya_res,
                    matched_skills=s1.matched_skills,
                    missing_skills=s1.missing_skills,
                )
                self._save_cache(cache_key, dec)
                return dec

            if self.mode == "laya_only":
                prob = 0.65 * laya_res.apply_prob + 0.35 * laya_res.stack_score_norm
            else:
                w = self.weights
                logit = (
                    w["bias"]
                    + w["laya_apply"] * laya_res.apply_prob
                    + w["laya_stack"] * laya_res.stack_score_norm
                    + w["skill_recall"] * s1.skill_recall
                    + w["lexical_cosine"] * s1.lexical_cosine
                )
                if laya_res.seniority_choice in {"underqualified", "overqualified"}:
                    logit -= 0.75
                prob = _sigmoid(logit)

            score = int(round(prob * 100))
            matched_str = ", ".join(s1.matched_skills[:6]) or "none"
            missing_str = ", ".join(s1.missing_skills[:5]) or "none"
            reason = (
                f"Laya+ML score={score} (apply_p={laya_res.apply_prob:.2f}, "
                f"stack={laya_res.stack_score_norm * 3:.1f}/3, seniority={laya_res.seniority_choice}, "
                f"matched=[{matched_str}], missing=[{missing_str}])"
            )

            # System-2 Cascade: ONLY escalate when score is right on the threshold boundary (min_fit_score ± margin)
            low_band = self.min_fit_score - self.escalation_margin
            high_band = self.min_fit_score + self.escalation_margin
            is_borderline = (low_band <= score <= high_band) and (
                laya_res.route == "review" or self.escalation_margin > 0
            )
            if (
                self.mode == "hybrid_laya"
                and self.escalate_to_gemini
                and is_borderline
                and self.gemini_scorer is not None
            ):
                g_score, g_reason = self.gemini_scorer(company, role_title, job_description, cv_text)
                blended = int(round(0.40 * score + 0.60 * g_score))
                dec = FitDecision(
                    fit_score=blended,
                    reasoning=f"[System-2 Escalated] {g_reason} | {reason}",
                    eligible=True,
                    source="laya_plus_gemini",
                    stage1=s1,
                    laya=laya_res,
                    teacher_score=g_score,
                    matched_skills=s1.matched_skills,
                    missing_skills=s1.missing_skills,
                )
                self._save_cache(cache_key, dec)
                return dec

            self._record_local_save("local_laya", getattr(self.laya, "model_name", "laya"))
            dec = FitDecision(
                fit_score=score,
                reasoning=reason,
                eligible=True,
                source="hybrid_laya",
                stage1=s1,
                laya=laya_res,
                matched_skills=s1.matched_skills,
                missing_skills=s1.missing_skills,
            )
            self._save_cache(cache_key, dec)
            return dec

        # Graceful fallback when `laya` package is not installed yet
        if self.gemini_scorer is not None:
            g_score, g_reason = self.gemini_scorer(company, role_title, job_description, cv_text)
            dec = FitDecision(
                fit_score=g_score,
                reasoning=f"[Gemini fallback] {g_reason}",
                eligible=True,
                source="gemini",
                stage1=s1,
                teacher_score=g_score,
                matched_skills=s1.matched_skills,
                missing_skills=s1.missing_skills,
            )
            self._save_cache(cache_key, dec)
            return dec

        # Pure Stage-1 lexical fallback (0 external deps)
        self._record_local_save("local_rule", "stage1_lexical")
        score = int(round((0.65 * s1.skill_recall + 0.35 * s1.lexical_cosine) * 100))
        dec = FitDecision(
            fit_score=score,
            reasoning=f"Lexical skill recall={s1.skill_recall:.2f}, cosine={s1.lexical_cosine:.2f}",
            eligible=True,
            source="stage1_lexical",
            stage1=s1,
            matched_skills=s1.matched_skills,
            missing_skills=s1.missing_skills,
        )
        self._save_cache(cache_key, dec)
        return dec
