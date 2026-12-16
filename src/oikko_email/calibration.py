"""Offline evaluation of recorded scores against explicit outcome labels."""

import csv
from collections import defaultdict
from pathlib import Path
from typing import TextIO

EVALUATION_VERSION = "score-evaluation-v1"
FIELDS = (
    "case_id",
    "cohort",
    "score_model_version",
    "sender_risk_score",
    "risk_label",
    "mailbox_confidence_score",
    "mailbox_label",
)


def _score(value: str) -> int | None:
    if not value.strip():
        return None
    parsed = int(value)
    if not 0 <= parsed <= 100:
        raise ValueError
    return parsed


def evaluate_file(path: Path, threshold: int) -> dict:
    if path.stat().st_size > 16 * 1024 * 1024:
        raise ValueError("Calibration file exceeds 16 MiB")
    with path.open(encoding="utf-8-sig", newline="") as source:
        return evaluate_scores(source, threshold)


def evaluate_scores(source: TextIO, threshold: int) -> dict:
    if not 1 <= threshold <= 100:
        raise ValueError("Risk threshold must be between 1 and 100")
    observed: set[tuple[str, str, str]] = set()
    groups: dict[tuple[str, str], list[tuple]] = defaultdict(list)
    reader = csv.DictReader(source, strict=True)
    if reader.fieldnames != list(FIELDS):
        raise ValueError("Calibration CSV headers must be " + ",".join(FIELDS))
    for row in reader:
        try:
            if None in row:
                raise ValueError
            case, cohort, model, risk, risk_label, confidence, mailbox_label = (
                row[field].strip() for field in FIELDS
            )
            key = (case, cohort, model)
            if (
                not case
                or not model
                or key in observed
                or cohort not in {"synthetic", "controlled", "historical", "pilot"}
                or risk_label not in {"benign", "risky", "unknown"}
                or mailbox_label not in {"present", "missing", "unknown"}
            ):
                raise ValueError
            groups[cohort, model].append(
                (_score(risk), risk_label, _score(confidence), mailbox_label)
            )
            observed.add(key)
        except (AttributeError, ValueError):
            raise ValueError(f"Invalid calibration observation on line {reader.line_num}") from None
    if not groups:
        raise ValueError("Calibration CSV has no observations")

    results = []
    for (cohort, model), observations in sorted(groups.items()):
        benign = [risk for risk, label, _, _ in observations if label == "benign"]
        scored = [risk for risk in benign if risk is not None]
        flagged = sum(risk >= threshold for risk in scored)
        labels = [
            (confidence, label) for _, _, confidence, label in observations if label != "unknown"
        ]
        confidence_bins: dict[str, list[tuple]] = defaultdict(list)
        for score, label in labels:
            if score is None:
                continue
            bottom = min(90, score // 10 * 10)
            confidence_bins[f"{bottom}-{100 if bottom == 90 else bottom + 9}"].append(
                (score, label == "present")
            )
        results.append(
            {
                "cohort": cohort,
                "score_model_version": model,
                "observations": len(observations),
                "benign_labeled": len(benign),
                "benign_scored": len(scored),
                "false_positive_count": flagged,
                "false_positive_rate_among_scored": flagged / len(scored) if scored else None,
                "mailbox_labeled": len(labels),
                "mailbox_scored": sum(len(values) for values in confidence_bins.values()),
                "confidence_bins": [
                    {
                        "score_band": band,
                        "count": len(values),
                        "mean_score": sum(score for score, _ in values) / len(values),
                        "observed_present_rate": sum(present for _, present in values)
                        / len(values),
                    }
                    for band, values in sorted(confidence_bins.items())
                ],
            }
        )
    return {
        "evaluation_version": EVALUATION_VERSION,
        "risk_threshold": threshold,
        "groups": results,
    }
