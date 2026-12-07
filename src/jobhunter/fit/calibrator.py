"""Offline temperature scaling & logistic ensemble weight calibration from SQLite samples & Gmail outcomes."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from jobhunter.db.models import ApplicationStatus
from jobhunter.db.repository import Repository
from jobhunter.fit.engine import DEFAULT_WEIGHTS, _sigmoid

POSITIVE_OUTCOMES = {
    ApplicationStatus.ASSESSMENT,
    ApplicationStatus.INTERVIEW,
    ApplicationStatus.ACTION_REQUIRED,
    ApplicationStatus.OFFER,
}


@dataclass
class CalibrationSummary:
    sample_count: int
    positive_count: int
    laya_temperatures: list[float]
    ensemble_weights: dict[str, float]
    output_path: Path


def _fit_scalar_temperature(probs: list[float], labels: list[int]) -> float:
    """Grid-search temperature T in [0.4, 3.0] minimizing binary cross-entropy on p^(1/T)."""
    if len(probs) < 5:
        return 1.0
    best_t = 1.0
    best_loss = float("inf")
    eps = 1e-6

    for step in range(4, 31):
        t = step / 10.0
        loss = 0.0
        for p, y in zip(probs, labels):
            p_clamped = max(eps, min(1.0 - eps, p))
            # Temperature scaling in log-odds space
            logit = math.log(p_clamped / (1.0 - p_clamped)) / t
            q = _sigmoid(logit)
            q = max(eps, min(1.0 - eps, q))
            loss += -(y * math.log(q) + (1 - y) * math.log(1.0 - q))
        if loss < best_loss:
            best_loss = loss
            best_t = t
    return round(best_t, 2)


def _fit_logistic_weights(rows: list[tuple[list[float], int]], lr: float = 0.15, epochs: int = 250) -> dict[str, float]:
    """Lightweight dependency-free L2-regularized gradient descent over the 5 ensemble weights."""
    keys = ["bias", "laya_apply", "laya_stack", "skill_recall", "lexical_cosine"]
    w = [DEFAULT_WEIGHTS[k] for k in keys]
    if len(rows) < 10:
        return dict(DEFAULT_WEIGHTS)

    reg = 0.02
    n = float(len(rows))
    for _ in range(epochs):
        grads = [0.0] * len(w)
        for feats, y in rows:
            z = w[0] + sum(w[i + 1] * feats[i] for i in range(4))
            err = _sigmoid(z) - y
            grads[0] += err
            for i in range(4):
                grads[i + 1] += err * feats[i]
        w[0] -= lr * (grads[0] / n)
        for i in range(1, len(w)):
            w[i] -= lr * ((grads[i] / n) + reg * w[i])

    return {k: round(val, 4) for k, val in zip(keys, w)}


def calibrate_from_repository(
    repo: Repository,
    output_path: Path,
    teacher_positive_cutoff: int = 70,
) -> CalibrationSummary:
    """Fit Laya temperature + ensemble weights from teacher labels and real Gmail interview outcomes."""
    samples = repo.list_fit_training_samples()
    apps_by_id = {a.linkedin_job_id: a for a in repo.list_applications()}

    training_rows: list[tuple[list[float], int]] = []
    laya_apply_probs: list[float] = []
    laya_labels: list[int] = []

    for s in samples:
        app = apps_by_id.get(s.linkedin_job_id)
        label: int | None = None

        # Real Gmail outcomes take priority over Gemini teacher labels
        if app is not None and app.status in POSITIVE_OUTCOMES:
            label = 1
        elif app is not None and app.status == ApplicationStatus.REJECTED:
            label = 0
        elif s.teacher_score is not None:
            label = 1 if s.teacher_score >= teacher_positive_cutoff else 0

        if label is None:
            continue

        try:
            s1: dict[str, Any] = json.loads(s.stage1_features_json or "{}")
            laya_raw: dict[str, Any] = json.loads(s.laya_raw_json or "{}")
        except Exception:
            continue

        laya_apply = float(laya_raw.get("apply_prob", 0.5))
        laya_stack = float(laya_raw.get("stack_score_norm", 0.5))
        skill_recall = float(s1.get("skill_recall", 0.5))
        lex_cos = float(s1.get("lexical_cosine", 0.2))

        training_rows.append(([laya_apply, laya_stack, skill_recall, lex_cos], label))
        if laya_raw.get("available"):
            laya_apply_probs.append(laya_apply)
            laya_labels.append(label)

    fitted_choice_t = _fit_scalar_temperature(laya_apply_probs, laya_labels)
    temperatures = [fitted_choice_t, fitted_choice_t, fitted_choice_t]
    weights = _fit_logistic_weights(training_rows)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "sample_count": len(training_rows),
        "positive_count": sum(y for _, y in training_rows),
        "laya_temperatures": temperatures,
        "ensemble_weights": weights,
    }
    output_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    return CalibrationSummary(
        sample_count=payload["sample_count"],
        positive_count=payload["positive_count"],
        laya_temperatures=temperatures,
        ensemble_weights=weights,
        output_path=output_path,
    )
