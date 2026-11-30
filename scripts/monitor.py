"""Run the watchlist deadline monitor once. Schedule this (Task Scheduler, cron, etc.).

Usage:
    python -m scripts.monitor
"""

from __future__ import annotations

import logging
import os
import sys
import time
from contextlib import contextmanager

from waterbid import config, monitor

LOCK_PATH = config.DATA_DIR / "monitor.lock"
STALE_LOCK_SECONDS = 2 * 3600

log = logging.getLogger("waterbid.monitor")


@contextmanager
def single_instance():
    """Skip the run if another monitor is active; recover from a crashed run's lock."""
    LOCK_PATH.parent.mkdir(parents=True, exist_ok=True)
    if LOCK_PATH.exists() and time.time() - LOCK_PATH.stat().st_mtime > STALE_LOCK_SECONDS:
        LOCK_PATH.unlink(missing_ok=True)
    try:
        handle = os.open(LOCK_PATH, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        yield False
        return
    try:
        os.write(handle, str(os.getpid()).encode())
        os.close(handle)
        yield True
    finally:
        LOCK_PATH.unlink(missing_ok=True)


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    with single_instance() as acquired:
        if not acquired:
            log.info("Another monitor run is in progress; skipping.")
            return 0
        results = monitor.run()
    for result in results:
        (log.info if result.succeeded else log.warning)("%s: %s", result.stage, result.summary)
    return 0 if all(r.succeeded for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
