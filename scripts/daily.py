"""The hosted site's daily job: collect notices, check deadlines, send alerts and digests.

Run by .github/workflows/daily.yml against the Postgres database, with secrets
from the repository settings. Each step runs even if an earlier one fails.

Usage:
    python -m scripts.daily
"""

from __future__ import annotations

import logging
import sys

from waterbid import collect, config, digest, monitor
from waterbid.http import SourceError

log = logging.getLogger("waterbid.daily")


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    failures = 0

    jobs = [("NYC City Record", lambda: collect.collect_nyc(1000)), ("Grants.gov", collect.collect_grants)]
    if config.get_secret("SAM_API_KEY"):
        jobs.append(("SAM.gov", lambda: collect.collect_sam(config.get_secret("SAM_API_KEY"), 500, 2)))
    for name, job in jobs:
        try:
            result = job()
            (log.warning if result.warning else log.info)(result.describe())
        except (SourceError, ValueError) as error:
            log.error("%s collection failed: %s", name, error)
            failures += 1

    for stage in monitor.run():
        (log.info if stage.succeeded else log.warning)("%s: %s", stage.stage, stage.summary)
        failures += not stage.succeeded

    try:
        result = digest.run()
        log.info("Digest: %s", result.summary)
        failures += bool(result.failures)
    except Exception:
        log.exception("Digest failed")
        failures += 1

    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
