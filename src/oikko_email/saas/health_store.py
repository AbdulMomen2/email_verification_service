"""History of mail health: every run of the probe checks, and what changed between runs."""

import json
from datetime import UTC, datetime

from oikko_email import settings

MIGRATION = """
CREATE TABLE IF NOT EXISTS health_runs (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    trigger text NOT NULL CHECK (trigger IN ('schedule', 'manual')),
    mode text NOT NULL,
    score integer,
    ready boolean NOT NULL,
    checks jsonb NOT NULL,
    started_at timestamptz NOT NULL,
    finished_at timestamptz NOT NULL
);
CREATE INDEX IF NOT EXISTS health_runs_started ON health_runs (started_at DESC);
"""
POINTS = {"pass": 1.0, "warn": 0.5, "fail": 0.0}


def score(checks: list[dict]) -> int | None:
    """Share of checks that pass, warnings counting half. Unknown checks say nothing."""
    known = [POINTS[check["status"]] for check in checks if check["status"] in POINTS]
    return round(100 * sum(known) / len(known)) if known else None


def changes(runs: list[dict]) -> list[dict]:
    """Checks whose status differs from the run before, newest first. `runs` is oldest first."""
    found = []
    for before, after in zip(runs, runs[1:], strict=False):
        earlier = {check["name"]: check["status"] for check in before["checks"]}
        for check in after["checks"]:
            old = earlier.get(check["name"])
            if old is not None and old != check["status"]:
                found.append({**check, "before": old, "at": after["finished_at"]})
    return found[::-1]


class HealthStore:
    def __init__(self, store) -> None:
        self.store = store

    def save(self, trigger: str, mode: str, ready: bool, checks: list[dict], started) -> None:
        with self.store.connect() as connection:
            connection.execute(
                "INSERT INTO health_runs (trigger, mode, score, ready, checks, started_at,"
                " finished_at) VALUES (%s, %s, %s, %s, %s, %s, %s)",
                (
                    trigger,
                    mode,
                    score(checks),
                    ready,
                    json.dumps(checks),
                    started,
                    datetime.now(UTC),
                ),
            )
            connection.execute(
                "DELETE FROM health_runs WHERE started_at < now() - make_interval(days => %s)",
                (settings.get("retention.health_days", 90),),
            )

    def history(self, mode: str, days: int, feed: int = 50) -> dict:
        """The trend, the latest run with its checks, and the recent changes. Runs of another
        mode (demo, offline) are not comparable and stay out."""
        with self.store.connect() as connection:
            rows = connection.execute(
                "SELECT id, trigger, score, ready, checks, started_at, finished_at"
                " FROM health_runs WHERE mode = %s"
                " AND started_at > now() - make_interval(days => %s) ORDER BY started_at, id",
                (mode, days),
            ).fetchall()
        runs = [
            {
                **row,
                "started_at": row["started_at"].isoformat(),
                "finished_at": row["finished_at"].isoformat(),
            }
            for row in rows
        ]
        return {
            "latest": runs[-1] if runs else None,
            "changes": changes(runs)[:feed],
            "runs": [
                {**{k: v for k, v in run.items() if k != "checks"}, "attention": attention(run)}
                for run in runs
            ],
        }


def attention(run: dict) -> int:
    return sum(check["status"] in {"warn", "fail"} for check in run["checks"])
