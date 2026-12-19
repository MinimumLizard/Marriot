"""The live tail: bars and funding newer than the archive (which lags ~1 day).

Sources are tried newest-first; the first that answers wins:

1. fapi.binance.com -- the perp itself. Refuses US addresses with HTTP 451,
   which includes GitHub's runners.
2. data-api.binance.vision -- Binance's market-data-only spot mirror, which
   serves US addresses. Spot differs from the perp by the basis (typically a
   few bp), immaterial for 4-hour signals. Archive bars overwrite these as soon
   as the daily file is published (see store.upsert_bars ranking).

Only CLOSED candles are stored: the candle still forming is dropped, otherwise
a signal could be computed from a bar whose close is not yet final.
"""

import time

import pandas as pd
import requests

from pipeline import config, fetch, store

HOUR_MS = 3_600_000


def _klines_frame(rows) -> pd.DataFrame:
    frame = pd.DataFrame(rows).iloc[:, :11]
    frame.columns = ["ts", "open", "high", "low", "close", "volume", "close_time",
                     "quote_volume", "trades", "taker_buy_volume", "taker_buy_quote"]
    out = frame[["ts", "open", "high", "low", "close", "volume", "quote_volume",
                 "trades", "taker_buy_volume"]].copy()
    for col in ["open", "high", "low", "close", "volume", "quote_volume", "taker_buy_volume"]:
        out[col] = out[col].astype(float)
    out["ts"] = out["ts"].astype("int64")
    out["trades"] = out["trades"].astype("int64")
    return out


def fetch_recent_klines(symbol: str, since_ms: int, now_ms: int | None = None):
    """Closed hourly candles from `since_ms`, and which source served them."""
    now_ms = now_ms or int(time.time() * 1000)
    if since_ms >= now_ms - HOUR_MS:
        return pd.DataFrame(), "nothing due yet"
    sources = [("fapi", f"{config.FAPI}/fapi/v1/klines"),
               ("spot", f"{config.SPOT_MIRROR}/api/v3/klines")]
    errors = []
    for name, url in sources:
        try:
            rows, cursor = [], since_ms
            while cursor < now_ms - HOUR_MS:
                batch = fetch.get(url, params={"symbol": symbol, "interval": "1h",
                                               "startTime": cursor, "limit": 1000},
                                  attempts=2).json()
                if not batch:
                    break
                rows.extend(batch)
                cursor = int(batch[-1][0]) + HOUR_MS
                if len(batch) < 1000:
                    break
            frame = _klines_frame(rows) if rows else pd.DataFrame()
            if not frame.empty:
                frame = frame[frame["ts"] + HOUR_MS <= now_ms]    # closed candles only
            return frame, name
        except (requests.RequestException, fetch.NotPublished, ValueError) as exc:
            errors.append(f"{name}: {exc}")
    raise RuntimeError("no live source answered -- " + "; ".join(errors))


def fetch_recent_funding(symbol: str, since_ms: int) -> pd.DataFrame:
    """Funding settlements from the perp API. Empty (not an error) if refused."""
    try:
        rows = fetch.get(f"{config.FAPI}/fapi/v1/fundingRate",
                         params={"symbol": symbol, "startTime": since_ms, "limit": 1000},
                         attempts=2).json()
    except (requests.RequestException, fetch.NotPublished):
        return pd.DataFrame(columns=["ts", "rate"])
    frame = pd.DataFrame(rows)
    if frame.empty:
        return pd.DataFrame(columns=["ts", "rate"])
    ts = (frame["fundingTime"].astype("int64") + 30_000) // 60_000 * 60_000
    return pd.DataFrame({"ts": ts, "rate": frame["fundingRate"].astype(float)})


def fetch_premium(symbol: str) -> dict | None:
    """Current mark price, next funding rate and time (for the live signal card)."""
    try:
        data = fetch.get(f"{config.FAPI}/fapi/v1/premiumIndex",
                         params={"symbol": symbol}, attempts=2).json()
    except (requests.RequestException, fetch.NotPublished):
        return None
    return {"mark": float(data["markPrice"]), "index": float(data["indexPrice"]),
            "next_funding_rate": float(data["lastFundingRate"]),
            "next_funding_ms": int(data["nextFundingTime"])}


def sync(conn, symbols=config.SYMBOLS, verbose=True) -> dict:
    out = {}
    for symbol in symbols:
        row = conn.execute("SELECT MAX(ts) AS t FROM bars WHERE symbol=?", (symbol,)).fetchone()
        since = (row["t"] + HOUR_MS) if row["t"] else None
        if since is None:
            continue                                   # no history: run the archive first
        try:
            frame, source = fetch_recent_klines(symbol, since)
        except RuntimeError as exc:
            print(f"  ! {symbol} live tail: {exc}")
            out[symbol] = {"bars": 0, "source": None}
            continue
        n = store.upsert_bars(conn, symbol, frame, source) if not frame.empty else 0
        frow = conn.execute("SELECT MAX(ts) AS t FROM funding WHERE symbol=?", (symbol,)).fetchone()
        funding = fetch_recent_funding(symbol, (frow["t"] or since) + 1)
        nf = store.upsert_funding(conn, symbol, funding, "fapi") if not funding.empty else 0
        out[symbol] = {"bars": n, "funding": nf, "source": source}
        if verbose:
            print(f"  {symbol}: +{n} live bars ({source}), +{nf} funding rows")
    return out
