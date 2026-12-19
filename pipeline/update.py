"""Bring the database up to date: archive first, then the live tail.

    python -m pipeline.update            # incremental; first run backfills 2020->now
    python -m pipeline.update --check    # also fail if data is stale or gappy
"""

import argparse
import sys
import time

from pipeline import config, live, store, vision

MAX_STALENESS_HOURS = 6       # a 4h-signal system must not trade on old bars


def check(conn) -> list[str]:
    """Problems that should fail a scheduled run rather than finish green."""
    problems = []
    now_ms = int(time.time() * 1000)
    for symbol in config.SYMBOLS:
        row = conn.execute("SELECT MIN(ts) a, MAX(ts) b, COUNT(*) n FROM bars WHERE symbol=?",
                           (symbol,)).fetchone()
        if not row["n"]:
            problems.append(f"{symbol}: no bars")
            continue
        age_h = (now_ms - row["b"]) / 3.6e6 - 1
        if age_h > MAX_STALENESS_HOURS:
            problems.append(f"{symbol}: newest closed bar is {age_h:.1f}h old")
        expected = (row["b"] - row["a"]) // 3_600_000 + 1
        missing = expected - row["n"]
        # Binance has a handful of genuine exchange outages in its history
        # (a few hours each); more than a day's worth means a missing file.
        if missing > 24:
            problems.append(f"{symbol}: {missing} hourly bars missing from history")
    return problems


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--no-live", action="store_true")
    args = parser.parse_args(argv)
    conn = store.connect()
    print("archive (data.binance.vision):")
    vision.sync(conn)
    print("funding estimates for the unpublished month:")
    vision.sync_funding_estimates(conn)
    if not args.no_live:
        print("live tail:")
        live.sync(conn)
    if args.check:
        problems = check(conn)
        for p in problems:
            print("  PROBLEM:", p)
        if problems:
            sys.exit(1)


if __name__ == "__main__":
    main()
