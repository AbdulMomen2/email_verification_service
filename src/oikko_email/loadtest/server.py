"""Mail servers of every kind behind one port. They count what our limits promise."""

import argparse
import asyncio
import contextlib
import json
import signal
from collections import Counter, deque
from pathlib import Path

from oikko_email.loadtest.world import exists, kind, provider

GREY_S = 2.0
SLOW_S = 0.25


class MailServers:
    def __init__(self, interval_s: float, reply_s: float) -> None:
        self.interval_s = interval_s
        self.reply_s = reply_s
        self.live: Counter = Counter()
        self.peak: Counter = Counter()
        self.rcpts: Counter = Counter()
        self.starts: dict[str, deque] = {}
        self.too_fast = 0
        self.sessions = 0
        self.grey: dict[str, float] = {}
        self.owner: dict[str, str] = {}
        self.moved = 0

    def _enter(self, keys: list[tuple]) -> None:
        for key in keys:
            self.live[key] += 1
            self.peak[key[0]] = max(self.peak[key[0]], self.live[key])

    def _started(self, domain: str, helo: str, at: float) -> list[tuple]:
        self.sessions += 1
        times = self.starts.setdefault(domain, deque(maxlen=7))
        times.append(at)
        # Over six intervals, so that a slow connection does not look like a fast one.
        if len(times) == 7 and times[-1] - times[0] < 5 * self.interval_s:
            self.too_fast += 1
        if self.owner.setdefault(domain, helo) != helo:
            self.moved += 1
        keys = [("company", domain), ("address", helo), ("provider", helo, provider(domain))]
        self._enter(keys)
        return keys

    async def session(self, reader, writer) -> None:
        loop = asyncio.get_running_loop()
        began, helo, keys = loop.time(), "", []

        async def say(text: str) -> None:
            await asyncio.sleep(self.reply_s)
            writer.write(text.encode() + b"\r\n")
            await writer.drain()

        try:
            await say("220 load.test ESMTP")
            while line := (await reader.readline()).decode("ascii", "replace").strip():
                verb = line[:4].upper()
                if verb in {"EHLO", "HELO"}:
                    helo = line[5:]
                    await say("250 load.test")
                elif verb == "RCPT":
                    email = line.partition("<")[2].partition(">")[0].lower()
                    domain = email.partition("@")[2]
                    if not keys:
                        keys = self._started(domain, helo, began)
                    self.rcpts[helo] += 1
                    await say(await self._answer(email, domain, loop.time()))
                elif verb == "QUIT":
                    for key in keys:
                        self.live[key] -= 1
                    keys = []
                    await say("221 bye")
                    break
                else:
                    await say("250 ok")
        except (ConnectionError, asyncio.IncompleteReadError):
            pass
        finally:
            for key in keys:
                self.live[key] -= 1
            with contextlib.suppress(Exception):
                writer.close()

    async def _answer(self, email: str, domain: str, now: float) -> str:
        what = kind(domain)
        if what == "refuse":
            return "550 5.7.1 Message rejected due to local policy"
        if what == "accept_all":
            return "250 2.1.5 OK"
        if what == "slow":
            await asyncio.sleep(SLOW_S)
        if what == "greylist" and now - self.grey.setdefault(email, now) < GREY_S:
            return "451 4.7.1 Greylisted, please try again later"
        return "250 2.1.5 OK" if exists(email) else "550 5.1.1 User unknown"

    def report(self) -> dict:
        return {
            "sessions": self.sessions,
            "recipients": dict(self.rcpts),
            "peak": dict(self.peak),
            "too_fast": self.too_fast,
            "companies_asked_from_two_addresses": self.moved,
        }


async def serve(out: Path, interval_s: float, reply_s: float) -> None:
    servers = MailServers(interval_s, reply_s)
    listener = await asyncio.start_server(servers.session, "127.0.0.1", 0, backlog=2048)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for name in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(name, stop.set)
    print(listener.sockets[0].getsockname()[1], flush=True)
    while not stop.is_set():
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), 2)
        draft = out.with_suffix(".tmp")
        draft.write_text(json.dumps(servers.report()))
        draft.replace(out)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("out", type=Path)
    parser.add_argument("--interval", type=float, required=True)
    parser.add_argument("--reply", type=float, default=0.005)
    args = parser.parse_args()
    asyncio.run(serve(args.out, args.interval, args.reply))


if __name__ == "__main__":
    main()
