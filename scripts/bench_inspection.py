"""Measure cold-domain and warm-domain inspection latency without real addresses."""

import argparse
import asyncio
import json
import math
import os
import uuid
from collections import Counter
from time import perf_counter

from httpx import AsyncClient


async def measure(client, args, label, request_email):
    queue = asyncio.Queue()
    for index in range(args.count):
        queue.put_nowait(index)
    timings = []
    statuses = Counter()
    partials = Counter()

    async def runner():
        while not queue.empty():
            index = queue.get_nowait()
            started = perf_counter()
            try:
                response = await client.post(
                    "/api/v1/jobs/inspect", json={"email": request_email(index)}, params=args.params
                )
                statuses[response.status_code] += 1
                if response.status_code == 200:
                    reason = response.json()["inspection_incomplete_reason"]
                    partials[reason or "complete"] += 1
            except Exception as error:
                statuses[type(error).__name__] += 1
            timings.append((perf_counter() - started) * 1000)

    await asyncio.gather(*(runner() for _ in range(args.concurrency)))
    timings.sort()
    print(
        json.dumps(
            {
                "path": label,
                "requests": len(timings),
                "concurrency": args.concurrency,
                "dns": bool(args.controlled_zone),
                "p95_ms": round(timings[math.ceil(len(timings) * 0.95) - 1], 2),
                "p99_ms": round(timings[math.ceil(len(timings) * 0.99) - 1], 2),
                "statuses": {str(key): value for key, value in statuses.items()},
                "assessment_outcomes": partials,
            }
        ),
        flush=True,
    )


async def main(args):
    token = os.environ["OIKKO_BENCH_TOKEN"]
    prefix = uuid.uuid4().hex[:10]
    zone = args.controlled_zone or "example.org"
    if not 1 <= args.concurrency <= args.count:
        raise ValueError("Execution requires 1 <= concurrency <= count")
    args.params = {"dns": str(bool(args.controlled_zone)).lower()}
    if args.deadline_ms:
        args.params["deadline_ms"] = args.deadline_ms
    warm_email = f"fixture@warm-{prefix}.{zone}"
    async with AsyncClient(
        base_url=args.url,
        headers={"Authorization": f"Bearer {token}"},
        timeout=10,
        trust_env=False,
    ) as client:
        await measure(
            client, args, "cold-domain", lambda index: f"fixture@c-{prefix}-{index}.{zone}"
        )
        warmup = await client.post(
            "/api/v1/jobs/inspect", params=args.params, json={"email": warm_email}
        )
        warmup.raise_for_status()
        await measure(client, args, "warm-domain", lambda _: warm_email)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True, help="Local or staging API base URL")
    parser.add_argument("--controlled-zone", help="Operated DNS zone with wildcard MX; enables DNS")
    parser.add_argument("--concurrency", type=int, default=4)
    parser.add_argument("--count", type=int, default=1000)
    parser.add_argument("--deadline-ms", type=int)
    asyncio.run(main(parser.parse_args()))
