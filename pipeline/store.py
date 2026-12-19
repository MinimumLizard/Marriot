"""SQLite storage. Times are integer milliseconds since the epoch, UTC.

* bars    -- one row per symbol per hour, keyed by the candle's OPEN time.
             A candle with ts=08:00 covers [08:00, 09:00) and is only known at
             09:00; every consumer must respect that (see features.align).
* funding -- one row per funding settlement: `rate` is the fraction paid by
             longs to shorts at `ts` (negative = shorts pay longs).
* files   -- provenance for every archive file loaded, so a re-run skips work
             and a bad file is visible rather than silently missing.
"""

import sqlite3

import pandas as pd

from pipeline import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS bars (
    symbol TEXT NOT NULL, ts INTEGER NOT NULL,
    open REAL NOT NULL, high REAL NOT NULL, low REAL NOT NULL, close REAL NOT NULL,
    volume REAL, quote_volume REAL, trades INTEGER, taker_buy_volume REAL,
    source TEXT NOT NULL,                 -- 'vision' | 'fapi' | 'spot'
    PRIMARY KEY (symbol, ts)
);
CREATE TABLE IF NOT EXISTS funding (
    symbol TEXT NOT NULL, ts INTEGER NOT NULL, rate REAL NOT NULL,
    source TEXT NOT NULL,
    PRIMARY KEY (symbol, ts)
);
CREATE TABLE IF NOT EXISTS files (
    url TEXT PRIMARY KEY, kind TEXT, symbol TEXT, period TEXT,
    rows INTEGER, status TEXT, note TEXT, loaded_at TEXT
);
"""

# Archive bars are final and outrank live-tail bars, which may have been
# captured mid-candle or from the spot mirror. Ranking makes upserts safe to
# run in any order: a live bar never overwrites an archive bar.
_SOURCE_RANK = {"spot": 0, "fapi": 1, "vision": 2}


def connect(path=None) -> sqlite3.Connection:
    path = path or config.DB_PATH
    if str(path) != ":memory:":
        config.DATA.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def upsert_bars(conn, symbol: str, frame: pd.DataFrame, source: str) -> int:
    """Insert bars, replacing an existing row only from an equal-or-better source."""
    if frame.empty:
        return 0
    rank = _SOURCE_RANK[source]
    rows = [(symbol, int(r.ts), float(r.open), float(r.high), float(r.low), float(r.close),
             float(r.volume), float(r.quote_volume), int(r.trades), float(r.taker_buy_volume),
             source) for r in frame.itertuples(index=False)]
    # The source rank is inlined: it is an int from a fixed table, not input.
    conn.executemany(
        f"""INSERT INTO bars VALUES (?,?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(symbol, ts) DO UPDATE SET
             open=excluded.open, high=excluded.high, low=excluded.low,
             close=excluded.close, volume=excluded.volume,
             quote_volume=excluded.quote_volume, trades=excluded.trades,
             taker_buy_volume=excluded.taker_buy_volume, source=excluded.source
           WHERE (CASE bars.source WHEN 'spot' THEN 0 WHEN 'fapi' THEN 1 ELSE 2 END) <= {rank}""",
        rows)
    conn.commit()
    return len(rows)


def upsert_funding(conn, symbol: str, frame: pd.DataFrame, source: str) -> int:
    if frame.empty:
        return 0
    conn.executemany(
        "INSERT OR REPLACE INTO funding VALUES (?,?,?,?)",
        [(symbol, int(r.ts), float(r.rate), source) for r in frame.itertuples(index=False)])
    conn.commit()
    return len(frame)


def record_file(conn, url, kind, symbol, period, rows, status, note=""):
    conn.execute(
        "INSERT OR REPLACE INTO files VALUES (?,?,?,?,?,?,?,datetime('now'))",
        (url, kind, symbol, period, rows, status, note))
    conn.commit()


def loaded_ok(conn, url: str) -> bool:
    row = conn.execute("SELECT status FROM files WHERE url=?", (url,)).fetchone()
    return bool(row) and row["status"] == "ok"


def load_bars(conn, symbol: str, start=None, end=None) -> pd.DataFrame:
    """Hourly bars as a DataFrame indexed by UTC open time."""
    query = "SELECT * FROM bars WHERE symbol=?"
    args = [symbol]
    if start is not None:
        query += " AND ts >= ?"
        args.append(int(pd.Timestamp(start, tz="UTC").value // 1_000_000))
    if end is not None:
        query += " AND ts < ?"
        args.append(int(pd.Timestamp(end, tz="UTC").value // 1_000_000))
    frame = pd.read_sql_query(query + " ORDER BY ts", conn, params=args)
    frame.index = pd.to_datetime(frame.pop("ts"), unit="ms", utc=True)
    frame.index.name = "time"
    return frame.drop(columns=["symbol"])


def load_funding(conn, symbol: str) -> pd.Series:
    frame = pd.read_sql_query(
        "SELECT ts, rate FROM funding WHERE symbol=? ORDER BY ts", conn, params=[symbol])
    series = pd.Series(frame["rate"].to_numpy(),
                       index=pd.to_datetime(frame["ts"], unit="ms", utc=True), name="funding")
    series.index.name = "time"
    return series
