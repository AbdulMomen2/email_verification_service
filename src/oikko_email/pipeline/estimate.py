"""When a list will be done, from how fast the queue moves and who shares it.

Workspaces take equal turns, so until this one is finished every other one gets at most as
many rows as this one has left: work = sum(min(theirs, ours)).
"""

import random
import threading
from datetime import UTC, datetime, timedelta
from time import monotonic

from oikko_email import settings

MIGRATION = """
CREATE TABLE IF NOT EXISTS queue_rate (
    minute timestamptz NOT NULL,
    part smallint NOT NULL,
    rows integer NOT NULL,
    PRIMARY KEY (minute, part)
);
"""
PARTS = 16  # so that workers rarely wait for each other's row
WINDOW = 3  # minutes of work the speed is measured over; longer lags behind when it changes
SPREAD = (0.8, 1.3)
CHECKS_PER_ROW = 1.2


def count_rows(connection, rows: int) -> None:
    if rows:
        connection.execute(
            "INSERT INTO queue_rate (minute, part, rows)"
            " VALUES (date_trunc('minute', now()), %s, %s)"
            " ON CONFLICT (minute, part) DO UPDATE SET rows = queue_rate.rows + EXCLUDED.rows",
            (random.randrange(PARTS), rows),
        )


class Estimator:
    """Reads the queue at most every few seconds, however many people are looking."""

    def __init__(self, store, addresses=lambda: [], max_age_s: float = 5) -> None:
        self.store = store
        self.addresses = addresses  # sending addresses with a daily cap, if any
        self.max_age_s = max_age_s
        self._lock = threading.Lock()
        self._seen: tuple[float, list[dict], float, tuple[float, float] | None] | None = None

    def _queue(self):
        with self._lock:
            if self._seen is None or monotonic() - self._seen[0] > self.max_age_s:
                self._seen = (monotonic(), *self._read())
            return self._seen[1:]

    def _read(self):
        with self.store.connect() as connection:
            lists = connection.execute(
                "SELECT j.id, j.tenant, j.total, j.total - j.prepared"
                " + (SELECT count(*) FROM row_tasks t WHERE t.job_id = j.id AND t.checks = 0)"
                " AS left FROM list_jobs j WHERE j.status IN ('queued', 'running', 'retry_wait')"
            ).fetchall()
            pace = connection.execute(
                "SELECT sum(rows)::float AS rows, count(DISTINCT minute) AS minutes,"
                " extract(epoch FROM now() - max(minute))::float AS age FROM queue_rate"
                " WHERE minute > (SELECT max(minute) FROM queue_rate) - make_interval(mins => %s)",
                (WINDOW,),
            ).fetchone()
        speed = settings.get("queue.rows_per_minute", 60) / 60
        if pace["rows"]:
            # The last minute is still filling up if it is the current one.
            filling = min(pace["age"], 60)
            seconds = max((pace["minutes"] - 1) * 60 + filling, 15)
            speed = pace["rows"] / seconds
        caps = None
        if addresses := self.addresses():
            share = 1 - settings.get("egress.lookup_share", 0.1)
            day = sum(a["daily_cap"] for a in addresses) * share / CHECKS_PER_ROW
            used = sum(a["used"] for a in addresses) / CHECKS_PER_ROW
            caps = (max(day - used, 0), max(day, 1))
        return [dict(row) for row in lists], speed, caps

    def _seconds(self, tenant: str, ahead: float) -> float:
        lists, speed, caps = self._queue()
        others: dict[str, float] = {}
        for row in lists:
            if row["tenant"] != tenant:
                others[row["tenant"]] = others.get(row["tenant"], 0) + row["left"]
        work = ahead + sum(min(left, ahead) for left in others.values())
        seconds = work / speed
        if caps and work > caps[0]:
            now = datetime.now(UTC)
            midnight = datetime.combine(now.date() + timedelta(days=1), datetime.min.time(), UTC)
            later = (midnight - now).total_seconds() + 86_400 * (work - caps[0]) / caps[1]
            seconds = max(seconds, later)
        return seconds

    def for_list(self, tenant: str, job_id) -> dict | None:
        """Smaller lists of the same workspace go first."""
        lists = [row for row in self._queue()[0] if row["tenant"] == tenant]
        mine = next((row for row in lists if str(row["id"]) == str(job_id)), None)
        if mine is None or not mine["left"]:
            return None
        ahead = sum(row["left"] for row in lists if row["total"] <= mine["total"])
        return _range(self._seconds(tenant, ahead))

    def for_new(self, tenant: str, total: int, to_check: int) -> dict:
        mine = [row for row in self._queue()[0] if row["tenant"] == tenant]
        ahead = to_check + sum(row["left"] for row in mine if row["total"] <= total)
        return _range(self._seconds(tenant, ahead))


def _range(seconds: float) -> dict:
    low, high = (max(round(seconds * part / 60, 1), 0.1) for part in SPREAD)
    return {"minutes_from": low, "minutes_to": high}
