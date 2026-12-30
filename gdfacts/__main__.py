"""Run the pipeline by hand:

    python -m gdfacts               # today's fact (Asia/Jakarta date); reuses it if already made
    python -m gdfacts --force       # make a new one for today
    python -m gdfacts --offline     # use only the cached source files (no network)
"""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import json
import logging
import os
import sys
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

load_dotenv()

from . import pipeline  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description="Daily GD Facts")
    parser.add_argument("--force", action="store_true", help="make a new fact even if today's exists")
    parser.add_argument("--offline", action="store_true", help="use cached sources only")
    parser.add_argument("--date", help="YYYY-MM-DD (default: today in TIMEZONE)")
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")  # level names can have non-ASCII characters
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    day = args.date or dt.datetime.now(ZoneInfo(os.getenv("TIMEZONE", "Asia/Jakarta"))).date().isoformat()
    fact = asyncio.run(pipeline.run(day, force=args.force, offline=args.offline))
    if fact is None:
        raise SystemExit("No reliable fact found; see data/gdfacts/facts/last_run.json")
    print(json.dumps(fact, indent=2, ensure_ascii=False))


main()
