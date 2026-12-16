"""Background workers for list jobs (in the API process or standalone)."""

import logging
import signal
import threading
import time

from oikko_email.pipeline.maintenance import run_maintenance
from oikko_email.pipeline.runner import run_once
from oikko_email.pipeline.store import ListStore
from oikko_email.saas.webhook_store import deliver_next

logger = logging.getLogger(__name__)
MAINTENANCE_S = 60  # how often to look; each task has its own interval


def loop(lists: ListStore, services, name: str, stopped: threading.Event, idle_s: float = 1.0):
    maintenance_at = 0.0
    while not stopped.is_set():
        try:
            if time.monotonic() >= maintenance_at:
                maintenance_at = time.monotonic() + MAINTENANCE_S
                run_maintenance(services)
            # Someone is waiting for a single lookup, so those go first.
            worked = services.lookups().run_due() or run_once(lists, services, name)
            worked = deliver_next(services.store) or worked
        except Exception:  # database outages must not kill the worker
            logger.exception("list_worker_error worker=%s", name)
            worked = False
        if not worked:
            stopped.wait(idle_s)


def start_list_worker(lists: ListStore, services, name: str) -> threading.Event:
    stopped = threading.Event()
    threading.Thread(target=loop, args=(lists, services, name, stopped), daemon=True).start()
    return stopped


def main(threads: int = 8) -> None:
    """Standalone worker: `oikko-email list-worker`. Most of a thread's time is spent waiting
    for mail servers, so one process runs several."""
    from oikko_email.jobs.database import DatabaseSettings
    from oikko_email.jobs.store import JobStore
    from oikko_email.pipeline.services import Services

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    settings = DatabaseSettings.from_environment()
    if settings is None:
        raise SystemExit("Configure the job database (OIKKO_JOBS_*)")
    store = JobStore.from_settings(settings)
    store.migrate()
    services = Services.from_environment(store)
    stopped = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stopped.set())
    signal.signal(signal.SIGINT, lambda *_: stopped.set())
    logger.info("list_worker_started mode=%s", services.mode)
    name = f"worker-{int(time.time())}"
    workers = [
        threading.Thread(target=loop, args=(ListStore(store), services, f"{name}-{n}", stopped))
        for n in range(threads)
    ]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join()
