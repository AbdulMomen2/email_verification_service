"""Summarize Stage 0 observations without processing email addresses."""

import csv
import json
from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import TextIO

FIELDS = ("case_id", "provider", "cohort", "truth", "route", "result", "latency_ms", "cost_usd")


def summarize(source: TextIO) -> list[dict[str, object]]:
    reader = csv.DictReader(source)
    if not reader.fieldnames or sorted(reader.fieldnames) != sorted(FIELDS):
        raise ValueError("Expected these columns: " + ", ".join(FIELDS))

    counts: dict[tuple[str, str, str], Counter[str]] = defaultdict(Counter)
    costs: dict[tuple[str, str, str], Decimal] = defaultdict(Decimal)
    latencies: dict[tuple[str, str, str], list[int]] = defaultdict(list)
    labels: dict[str, tuple[str, str, str]] = {}
    seen: set[tuple[str, str]] = set()

    for row in reader:
        if None in row or any(value is None or not value.strip() for value in row.values()):
            raise ValueError(f"Incomplete or malformed observation on line {reader.line_num}")
        case, provider, cohort, truth, route, result, duration, price = (
            row[field].strip() for field in FIELDS
        )
        if cohort not in {"controlled", "historical"} or truth not in {"good", "bad"}:
            raise ValueError(f"Unusable label on line {reader.line_num}")
        if result not in {"accepted", "rejected", "unknown", "catch_all"}:
            raise ValueError(f"Unrecognized verification result on line {reader.line_num}")
        label = (provider, cohort, truth)
        if labels.setdefault(case, label) != label or (case, route) in seen:
            raise ValueError(
                f"Inconsistent label or duplicate observation on line {reader.line_num}"
            )
        try:
            milliseconds, cost = int(duration), Decimal(price)
            if milliseconds < 0 or not cost.is_finite() or cost < 0:
                raise ValueError
        except (ValueError, InvalidOperation):
            raise ValueError(f"Invalid latency or cost on line {reader.line_num}") from None

        seen.add((case, route))
        key = (provider, cohort, route)
        counts[key][truth] += 1
        counts[key][result] += 1
        counts[key]["false_accept"] += truth == "bad" and result == "accepted"
        counts[key]["false_reject"] += truth == "good" and result == "rejected"
        latencies[key].append(milliseconds)
        costs[key] += cost

    return [
        {
            "provider": provider,
            "cohort": cohort,
            "route": route,
            "sample_size": len(latencies[key]),
            "known_good": count["good"],
            "known_bad": count["bad"],
            "false_accepts": count["false_accept"],
            "false_rejects": count["false_reject"],
            "unknown": count["unknown"],
            "catch_all": count["catch_all"],
            "unknown_rate": count["unknown"] / len(latencies[key]),
            "mean_latency_ms": round(sum(latencies[key]) / len(latencies[key]), 2),
            "observed_cost_usd": str(costs[key]),
        }
        for key, count in sorted(counts.items())
        for provider, cohort, route in (key,)
    ]


def run_scorecard(path: Path, output: TextIO) -> None:
    with path.open(encoding="utf-8-sig", newline="") as source:
        json.dump(summarize(source), output, indent=2)
    output.write("\n")
