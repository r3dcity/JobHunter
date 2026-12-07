"""Laya (Convai Innovations) lightweight CPU System-1 decision wrapper for Job Fit & Gmail Triage."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

# Checkpoint registry targeting fast ~1.2GB RAM CPU execution by default
LAYA_CHECKPOINT_MAP: dict[str, str] = {
    "multilingual": "convaiinnovations/laya-multilingual",
    "english": "convaiinnovations/laya",
    "typed-decisions": "convaiinnovations/laya-typed-decisions",
    "vega": "vega",
}

JOB_FIT_QUESTIONS: dict[str, dict[str, Any]] = {
    "no_hard_blocker": {
        "type": "noul",
        "question": (
            "Does the candidate satisfy all mandatory spoken language, location, "
            "and eligibility requirements of this job?"
        ),
    },
    "stack_match": {
        "type": "score",
        "question": (
            "How closely does the candidate's primary programming languages and frameworks "
            "match the job's core technical requirements?"
        ),
        "criteria": [
            "0: Different primary language or domain (e.g. ML research, iOS, C++, non-engineering)",
            "1: Minor overlap on secondary tools only",
            "2: Same primary language/ecosystem with moderate framework gaps",
            "3: Strong match on primary language, frameworks, and backend/architecture stack",
        ],
    },
    "seniority_fit": {
        "type": "choice",
        "question": "How does the job's required seniority compare to the candidate?",
        "criteria": {
            "underqualified": "Requires Principal/Director/VP or far more years than candidate",
            "matched": "Matches candidate's experience level or realistic +1 level stretch",
            "overqualified": "Unpaid internship or entry-level non-technical position",
        },
    },
    "apply_decision": {
        "type": "choice",
        "question": "Should the candidate apply to this job?",
        "criteria": {
            "apply": "Strong technical stack and eligibility fit worth applying",
            "skip": "Clear mismatch in core technical stack, seniority, or hard requirements",
        },
    },
}

GMAIL_TRIAGE_QUESTIONS: dict[str, dict[str, Any]] = {
    "email_category": {
        "type": "choice",
        "question": "Classify this incoming email for a job application tracker.",
        "criteria": {
            "Interview": "Recruiter screen, interview invitation, scheduling link, or hiring manager call",
            "Assessment": "Coding test, HackerRank, Codility, take-home assignment, or technical quiz",
            "Action Required": "Recruiter asking follow-up questions, availability, or missing documents",
            "Offer": "Verbal or written job offer or compensation package discussion",
            "Rejected": "Application rejected, not moving forward, or position filled",
            "Auto-Acknowledgement": "Automated confirmation that application was received with no action needed",
            "Irrelevant": "Newsletter, job alert digest, marketing, receipt, or unrelated personal email",
        },
    },
}


@dataclass
class LayaJobFitDecision:
    available: bool
    no_hard_blocker_prob: float = 0.5
    stack_score_norm: float = 0.5  # 0.0 .. 1.0 (from 0..3 rubric)
    seniority_choice: str = "matched"
    apply_prob: float = 0.5
    confidence: float = 0.0
    route: str = "review"  # "auto" | "review"
    raw_answers: dict[str, Any] = field(default_factory=dict)


@dataclass
class LayaEmailDecision:
    available: bool
    category: str = "Irrelevant"
    confidence: float = 0.0
    probabilities: dict[str, float] = field(default_factory=dict)
    route: str = "review"


def _extract_choice_prob(answer: dict[str, Any], target_label: str, default: float = 0.5) -> float:
    probs = answer.get("probabilities") or {}
    if isinstance(probs, dict):
        if target_label in probs:
            return float(probs[target_label])
        for k, v in probs.items():
            if str(k).lower() == target_label.lower():
                return float(v)
    winner = str(answer.get("choice", "")).lower()
    conf = float(answer.get("answer_confidence", answer.get("confidence", default)) or default)
    return conf if winner == target_label.lower() else (1.0 - conf)


class LayaDecider:
    """Lazy-loading local Laya (Convai Innovations) CPU decision engine."""

    def __init__(
        self,
        *,
        model_name: str = "multilingual",
        device: str = "cpu",
        calibration_path: Path | None = None,
    ) -> None:
        self.model_name = model_name
        self.device = device
        self.calibration_path = calibration_path
        self._agent: Any = None
        self._load_attempted = False
        self._available = False

    def _ensure_loaded(self) -> bool:
        if self._load_attempted:
            return self._available
        self._load_attempted = True

        try:
            import laya  # type: ignore[import-not-found]
        except ImportError:
            logger.warning(
                "Python package `laya` is not installed (install with `pip install -e '.[ml]'` "
                "or `pip install laya`). Falling back to Stage 1 + Gemini."
            )
            self._available = False
            return False

        try:
            key = self.model_name.strip().lower()
            if key == "vega":
                self._agent = laya.Agent(device=self.device)
            else:
                checkpoint = LAYA_CHECKPOINT_MAP.get(key, self.model_name)
                if hasattr(laya, "load"):
                    self._agent = laya.load(checkpoint, device=self.device)
                else:
                    self._agent = laya.Router(device=self.device)

            self._apply_saved_temperatures()
            self._available = True
            logger.info(
                "Loaded Laya System-1 engine (model=%s, device=%s)",
                self.model_name,
                self.device,
            )
            return True
        except Exception as exc:
            logger.warning("Failed to load Laya model '%s': %s. Falling back gracefully.", self.model_name, exc)
            self._available = False
            return False

    def _apply_saved_temperatures(self) -> None:
        if self._agent is None or not self.calibration_path or not self.calibration_path.exists():
            return
        try:
            cfg = json.loads(self.calibration_path.read_text(encoding="utf-8"))
            temps = cfg.get("laya_temperatures")
            if isinstance(temps, list) and len(temps) == 3 and hasattr(self._agent, "temperature"):
                self._agent.temperature = [float(t) for t in temps]
                if hasattr(self._agent, "temperature_by_options"):
                    self._agent.temperature_by_options = {}
                logger.info("Applied calibrated Laya temperatures from %s: %s", self.calibration_path, temps)
        except Exception as exc:
            logger.debug("Could not apply Laya calibration file: %s", exc)

    def _predict_raw(self, state: dict[str, Any], questions: dict[str, dict[str, Any]]) -> dict[str, Any]:
        state_json = json.dumps(state, ensure_ascii=False)
        raw = self._agent.predict(state_json, questions)
        if isinstance(raw, dict) and "answers" in raw and isinstance(raw["answers"], dict):
            return raw["answers"]
        return raw if isinstance(raw, dict) else {}

    def evaluate_job_fit(self, state: dict[str, Any]) -> LayaJobFitDecision:
        if not self._ensure_loaded():
            return LayaJobFitDecision(available=False)

        try:
            answers = self._predict_raw(state, JOB_FIT_QUESTIONS)
            blocker_ans = answers.get("no_hard_blocker", {})
            stack_ans = answers.get("stack_match", {})
            sen_ans = answers.get("seniority_fit", {})
            apply_ans = answers.get("apply_decision", {})

            no_blocker_p = float(blocker_ans.get("noul", 0.5))
            raw_stack = float(stack_ans.get("score", 1.5))
            stack_norm = max(0.0, min(1.0, raw_stack / 3.0))
            seniority = str(sen_ans.get("choice", "matched"))
            apply_p = _extract_choice_prob(apply_ans, "apply", default=0.5)
            conf = float(
                apply_ans.get("answer_confidence", apply_ans.get("confidence", abs(apply_p - 0.5) * 2.0))
                or 0.0
            )

            # Respect vega-U conformal route if present; otherwise gate on margin from 0.5
            explicit_route = apply_ans.get("route")
            abstained = bool(apply_ans.get("abstain", False))
            if explicit_route in {"auto", "review"}:
                route = "review" if abstained else str(explicit_route)
            else:
                route = "auto" if (apply_p >= 0.72 or apply_p <= 0.28) else "review"

            return LayaJobFitDecision(
                available=True,
                no_hard_blocker_prob=no_blocker_p,
                stack_score_norm=stack_norm,
                seniority_choice=seniority,
                apply_prob=apply_p,
                confidence=conf,
                route=route,
                raw_answers=answers,
            )
        except Exception as exc:
            logger.warning("Laya job-fit inference failed: %s", exc)
            return LayaJobFitDecision(available=False)

    def classify_email(self, state: dict[str, Any]) -> LayaEmailDecision:
        if not self._ensure_loaded():
            return LayaEmailDecision(available=False)

        try:
            answers = self._predict_raw(state, GMAIL_TRIAGE_QUESTIONS)
            ans = answers.get("email_category", {})
            category = str(ans.get("choice", "Irrelevant"))
            probs_raw = ans.get("probabilities") or {}
            probs = {str(k): float(v) for k, v in probs_raw.items()} if isinstance(probs_raw, dict) else {}
            conf = float(
                ans.get("answer_confidence", ans.get("confidence", probs.get(category, 0.0))) or 0.0
            )
            explicit_route = ans.get("route")
            abstained = bool(ans.get("abstain", False))
            if explicit_route in {"auto", "review"}:
                route = "review" if abstained else str(explicit_route)
            else:
                route = "auto" if conf >= 0.78 else "review"

            return LayaEmailDecision(
                available=True,
                category=category,
                confidence=conf,
                probabilities=probs,
                route=route,
            )
        except Exception as exc:
            logger.warning("Laya Gmail classification failed: %s", exc)
            return LayaEmailDecision(available=False)
