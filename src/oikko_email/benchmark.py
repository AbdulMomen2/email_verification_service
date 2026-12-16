"""Accuracy benchmark for the verifier on a labeled set.

Input CSV: `email,truth[,note]` where truth is `good` (mail is delivered) or `bad`
(mail bounces). The report answers the questions that matter for a verifier:

- false_valid: bad addresses we called valid (this causes bounces; must be ~0)
- false_invalid: good addresses we called invalid (this loses real contacts)
- unknown/accept_all/risky rates: how often we could not decide
- accuracy on decided rows, and latency, overall and by provider
"""

import csv
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from statistics import median
from time import monotonic

from oikko_email.verification.engine import Verifier
from oikko_email.verification.verdict import Status

TRUTHS = {"good", "bad"}


@dataclass(frozen=True)
class Case:
    email: str
    truth: str
    note: str = ""


def load_cases(path: Path) -> list[Case]:
    with path.open(encoding="utf-8-sig", newline="") as source:
        reader = csv.DictReader(source)
        if not reader.fieldnames or not {"email", "truth"} <= set(reader.fieldnames):
            raise ValueError("Benchmark CSV needs email and truth columns")
        cases = []
        for number, row in enumerate(reader, start=2):
            truth = (row.get("truth") or "").strip().lower()
            if truth not in TRUTHS:
                raise ValueError(f"Row {number}: truth must be good or bad")
            cases.append(Case(row["email"].strip(), truth, (row.get("note") or "").strip()))
    return cases


def _metrics(rows: list[tuple[Case, str, int]]) -> dict:
    counts = defaultdict(int)
    for _case, status, _ms in rows:
        counts[status] += 1
    decided = [(case, status) for case, status, _ in rows if status in {"valid", "invalid"}]
    correct = sum((case.truth == "good") == (status == "valid") for case, status in decided)
    latencies = sorted(ms for _, _, ms in rows)
    n = len(rows)
    return {
        "n": n,
        "statuses": dict(counts),
        "false_valid": sum(case.truth == "bad" and s == "valid" for case, s, _ in rows),
        "false_invalid": sum(case.truth == "good" and s == "invalid" for case, s, _ in rows),
        "decided_rate": round(len(decided) / n, 3) if n else None,
        "accuracy_on_decided": round(correct / len(decided), 3) if decided else None,
        "unknown_rate": round(counts["unknown"] / n, 3) if n else None,
        "accept_all_rate": round(counts["accept_all"] / n, 3) if n else None,
        "latency_ms_p50": int(median(latencies)) if latencies else None,
        "latency_ms_max": latencies[-1] if latencies else None,
    }


def run_benchmark(cases: list[Case], verifier: Verifier) -> dict:
    started = monotonic()
    results = verifier.verify_many([case.email for case in cases])
    elapsed = int((monotonic() - started) * 1000)
    rows = []
    by_provider: dict[str, list] = defaultdict(list)
    mistakes = []
    for case, result in zip(cases, results, strict=True):
        smtp_ms = sum(step.ms for step in result.steps)
        row = (case, result.status.value, smtp_ms)
        rows.append(row)
        by_provider[result.provider_class or "none"].append(row)
        wrong = (case.truth == "bad" and result.status == Status.VALID) or (
            case.truth == "good" and result.status == Status.INVALID
        )
        if wrong:
            mistakes.append(
                {
                    "case": case.note or "unlabeled",
                    "truth": case.truth,
                    "status": result.status.value,
                    "sub_status": result.sub_status,
                    "provider": result.provider_class,
                }
            )
    return {
        "overall": _metrics(rows),
        "by_provider": {name: _metrics(items) for name, items in sorted(by_provider.items())},
        "mistakes": mistakes,
        "elapsed_ms": elapsed,
    }
