"""Deadline and admission control for synchronous email inspection."""

import asyncio
import os
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from time import monotonic

from fastapi import HTTPException


class InspectionBusy(Exception):
    pass


class InspectionBudget:
    def __init__(self) -> None:
        self.maximum_ms = int(os.getenv("OIKKO_INSPECT_MAX_DEADLINE_MS", "900"))
        self.slots = int(os.getenv("OIKKO_INSPECT_CONCURRENCY", "8"))
        if not 25 <= self.maximum_ms <= 5000 or not 1 <= self.slots <= 64:
            raise ValueError("Invalid inspection deadline or concurrency")
        self._executor = ThreadPoolExecutor(self.slots, thread_name_prefix="inspection")
        self._active = 0

    async def run(self, deadline, function, *args, **kwargs):
        remaining = deadline - monotonic()
        if remaining <= 0:
            raise TimeoutError
        if self._active >= self.slots:
            raise InspectionBusy
        self._active += 1
        future = asyncio.get_running_loop().run_in_executor(
            self._executor, partial(function, *args, **kwargs)
        )

        def release(task):
            self._active -= 1
            if not task.cancelled():
                task.exception()

        future.add_done_callback(release)
        async with asyncio.timeout(remaining):
            return await asyncio.shield(future)

    def deadline(self, started: float, requested_ms: int | None) -> float:
        if requested_ms is not None and requested_ms > self.maximum_ms:
            raise HTTPException(422, "deadline_ms exceeds the configured inspection maximum")
        return started + (requested_ms or self.maximum_ms) / 1000
