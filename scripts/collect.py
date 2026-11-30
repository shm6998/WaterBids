"""Collect notices into the local database.

Usage:
    python -m scripts.collect                 # all sources
    python -m scripts.collect nyc grants      # selected sources
    python -m scripts.collect sam --sam-days 7
"""

from __future__ import annotations

import argparse
import logging
import sys

from waterbid import collect, config
from waterbid.http import SourceError

log = logging.getLogger("waterbid.collect")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("sources", nargs="*", choices=["nyc", "sam", "grants"], default=["nyc", "sam", "grants"])
    parser.add_argument("--nyc-limit", type=int, default=1000)
    parser.add_argument("--sam-count", type=int, default=500)
    parser.add_argument("--sam-days", type=int, default=7)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    jobs = {
        "nyc": lambda: collect.collect_nyc(args.nyc_limit),
        "sam": lambda: collect.collect_sam(config.get_secret("SAM_API_KEY") or "", args.sam_count, args.sam_days),
        "grants": lambda: collect.collect_grants(),
    }
    failures = 0
    for name in dict.fromkeys(args.sources):
        try:
            result = jobs[name]()
        except (SourceError, ValueError) as error:
            log.error("%s: %s", name, error)
            failures += 1
            continue
        (log.warning if result.warning else log.info)(result.describe())
        failures += bool(result.warning)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
