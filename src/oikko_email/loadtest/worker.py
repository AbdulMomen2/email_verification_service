"""One process of the rehearsal: list workers, or people looking up single addresses."""

import argparse
import json
import logging
import os
import signal
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from random import Random
from time import monotonic

from oikko_email.jobs.database import DatabaseSettings
from oikko_email.jobs.store import JobStore
from oikko_email.loadtest import world
from oikko_email.pipeline.services import Services
from oikko_email.pipeline.store import ListStore
from oikko_email.pipeline.worker import loop
from oikko_email.saas.pacing_store import Address, PostgresPacer
from oikko_email.verification.pacing import PacingSettings
from oikko_email.verification.smtp_probe import ProbeIdentity, SmtpProber


def our_addresses(count: int) -> list[Address]:
    return [
        Address(ProbeIdentity(f"out{n}.oikko-load.com", f"check@out{n}.oikko-load.com"))
        for n in range(count)
    ]


class LoadServices(Services):
    """The real services. Only DNS and the far end of port 25 are simulated."""

    def __init__(self, store, port: int, addresses: int) -> None:
        ours = our_addresses(addresses)
        pacer = PostgresPacer(store, ours, PacingSettings())
        super().__init__(store, identity=ours[0].identity, web=False, pacer=pacer)
        self._routing = world.routing
        self._port = port

    def _prober(self) -> SmtpProber:
        return SmtpProber(self.identity, port=self._port, allow_private=True, connect_timeout=10)


def look_up(services, stopped: threading.Event, per_second: float, companies: int, out: Path):
    """Verify single addresses at a steady pace and write down how long each took."""
    chance, lock = Random(os.getpid()), threading.Lock()

    def one(turn: int) -> None:
        domain = world.company(int(companies * chance.random() ** 2))
        if world.kind(domain) in {"greylist", "refuse"}:
            return  # no final answer within seconds is possible there
        email, began, entry = world.address(domain, chance.randrange(12)), monotonic(), {}
        try:
            result = services.lookups().verify(f"single-{turn % 50}", email)
            entry = {"final": result["final"], "status": result["status"],
                     "truth": world.truth(email)}  # fmt: skip
        except Exception as error:
            entry = {"error": type(error).__name__}
        with lock, out.open("a") as lines:
            lines.write(json.dumps({"seconds": round(monotonic() - began, 3), **entry}) + "\n")

    with ThreadPoolExecutor(64) as pool:
        turn = 0
        while not stopped.wait(1 / per_second):
            pool.submit(one, turn)
            turn += 1


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("port", type=int)
    parser.add_argument("--addresses", type=int, required=True)
    parser.add_argument("--threads", type=int, default=8)
    parser.add_argument("--lookups", type=float, help="Look up this many a second instead.")
    parser.add_argument("--companies", type=int, default=1)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(levelname)s %(message)s")
    store = JobStore.from_settings(DatabaseSettings.from_environment())
    services = LoadServices(store, args.port, args.addresses)
    stopped = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stopped.set())
    if args.lookups:
        look_up(services, stopped, args.lookups, args.companies, args.out)
        return
    workers = [
        threading.Thread(target=loop, args=(ListStore(store), services, str(n), stopped, 0.2))
        for n in range(args.threads)
    ]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join()


if __name__ == "__main__":
    main()
