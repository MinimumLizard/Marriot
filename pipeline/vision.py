"""Binance's public archive (data.binance.vision): hourly klines + funding history.

Layout used (USD-M futures):

    {VISION}/monthly/klines/{SYM}/1h/{SYM}-1h-{YYYY-MM}.zip
    {VISION}/daily/klines/{SYM}/1h/{SYM}-1h-{YYYY-MM-DD}.zip
    {VISION}/monthly/fundingRate/{SYM}/{SYM}-fundingRate-{YYYY-MM}.zip

Each zip holds one CSV. Quirks handled here:

* older kline files have no header row, newer ones do;
* Binance moved some archives to microsecond timestamps in 2025 -- any
  timestamp above 1e14 is treated as microseconds;
* funding `calc_time` lands a few milliseconds after the hour; it is rounded
  to the minute so it lines up with the bar grid;
* every monthly zip ships with a .CHECKSUM (sha256) file, which is verified, so
  a truncated download can never be loaded as a short month.
"""

import datetime as dt
import hashlib
import io
import zipfile

import pandas as pd

from pipeline import config, fetch, store

KLINE_COLUMNS = ["open_time", "open", "high", "low", "close", "volume", "close_time",
                 "quote_volume", "trades", "taker_buy_volume", "taker_buy_quote_volume",
                 "ignore"]


def _to_ms(values: pd.Series) -> pd.Series:
    values = values.astype("int64")
    return values.where(values < 10**14, values // 1000)


def read_csv_from_zip(blob: bytes) -> pd.DataFrame:
    with zipfile.ZipFile(io.BytesIO(blob)) as archive:
        name = archive.namelist()[0]
        raw = archive.read(name)
    first = raw.split(b"\n", 1)[0]
    has_header = any(c.isalpha() for c in first.decode("ascii", "ignore"))
    return pd.read_csv(io.BytesIO(raw), header=0 if has_header else None)


def parse_klines(blob: bytes) -> pd.DataFrame:
    frame = read_csv_from_zip(blob)
    frame.columns = KLINE_COLUMNS[: len(frame.columns)]
    out = pd.DataFrame({
        "ts": _to_ms(frame["open_time"]),
        "open": frame["open"].astype(float), "high": frame["high"].astype(float),
        "low": frame["low"].astype(float), "close": frame["close"].astype(float),
        "volume": frame["volume"].astype(float),
        "quote_volume": frame["quote_volume"].astype(float),
        "trades": frame["trades"].astype("int64"),
        "taker_buy_volume": frame["taker_buy_volume"].astype(float),
    })
    bad = (out["high"] < out[["open", "close", "low"]].max(axis=1)) | \
          (out["low"] > out[["open", "close", "high"]].min(axis=1))
    if bad.any():
        raise ValueError(f"{int(bad.sum())} candles with high/low inconsistent with open/close")
    return out.drop_duplicates("ts").sort_values("ts")


def parse_funding(blob: bytes) -> pd.DataFrame:
    frame = read_csv_from_zip(blob)
    cols = {c.lower(): c for c in frame.columns}
    time_col = cols.get("calc_time", frame.columns[0])
    rate_col = cols.get("last_funding_rate", frame.columns[-1])
    ts = _to_ms(frame[time_col])
    ts = (ts + 30_000) // 60_000 * 60_000              # round to the minute
    return pd.DataFrame({"ts": ts, "rate": frame[rate_col].astype(float)}) \
             .drop_duplicates("ts").sort_values("ts")


def _verify_checksum(blob: bytes, url: str) -> None:
    try:
        expected = fetch.get(url + ".CHECKSUM").text.split()[0].strip().lower()
    except fetch.NotPublished:
        return                                          # daily files may lack one
    actual = hashlib.sha256(blob).hexdigest()
    if actual != expected:
        raise ValueError(f"checksum mismatch for {url}")


def _months(start: str, end: dt.date):
    year, month = map(int, start.split("-"))
    while (year, month) < (end.year, end.month):
        yield f"{year:04d}-{month:02d}"
        month += 1
        if month == 13:
            year, month = year + 1, 1


def _load(conn, url, kind, symbol, period, parser, immutable=True, verify=True) -> int:
    if store.loaded_ok(conn, url):
        return 0
    dest = config.RAW / url.split("/data/futures/um/", 1)[1]
    try:
        path = fetch.cached_download(url, dest, immutable=immutable)
        blob = path.read_bytes()
        if verify:
            _verify_checksum(blob, url)
        frame = parser(blob)
    except fetch.NotPublished:
        return 0                                        # not out yet: try next run
    except Exception as exc:                            # noqa: BLE001 -- record, continue
        dest.unlink(missing_ok=True)
        store.record_file(conn, url, kind, symbol, period, 0, "failed", str(exc)[:200])
        print(f"  ! {url}: {exc}")
        return 0
    if kind == "klines":
        n = store.upsert_bars(conn, symbol, frame, "vision")
    else:
        n = store.upsert_funding(conn, symbol, frame, "vision")
    store.record_file(conn, url, kind, symbol, period, n, "ok")
    return n


def sync(conn, symbols=config.SYMBOLS, today: dt.date | None = None, verbose=True) -> dict:
    """Load every archive file not yet loaded. Safe to re-run; returns row counts."""
    today = today or dt.datetime.now(dt.timezone.utc).date()
    counts = {}
    for symbol in symbols:
        n_bars = n_funding = 0
        for month in _months(config.HISTORY_START, today):
            n_bars += _load(conn,
                            f"{config.VISION}/monthly/klines/{symbol}/1h/{symbol}-1h-{month}.zip",
                            "klines", symbol, month, parse_klines)
            n_funding += _load(conn,
                               f"{config.VISION}/monthly/fundingRate/{symbol}/"
                               f"{symbol}-fundingRate-{month}.zip",
                               "funding", symbol, month, parse_funding)
        # Current month: daily kline files (funding has no daily archive; the
        # live tail supplies recent settlements). Yesterday's file appears in
        # the early hours UTC; today's never exists yet.
        day = today.replace(day=1)
        while day < today:
            n_bars += _load(conn,
                            f"{config.VISION}/daily/klines/{symbol}/1h/"
                            f"{symbol}-1h-{day.isoformat()}.zip",
                            "klines", symbol, day.isoformat(), parse_klines, verify=True)
            day += dt.timedelta(days=1)
        # Last month's monthly file may not be published for a few days into
        # the new month; cover that gap with its daily files.
        last_month_start = (today.replace(day=1) - dt.timedelta(days=1)).replace(day=1)
        monthly_url = (f"{config.VISION}/monthly/klines/{symbol}/1h/"
                       f"{symbol}-1h-{last_month_start:%Y-%m}.zip")
        if not store.loaded_ok(conn, monthly_url):
            day = last_month_start
            while day < today.replace(day=1):
                n_bars += _load(conn,
                                f"{config.VISION}/daily/klines/{symbol}/1h/"
                                f"{symbol}-1h-{day.isoformat()}.zip",
                                "klines", symbol, day.isoformat(), parse_klines)
                day += dt.timedelta(days=1)
        counts[symbol] = {"bars": n_bars, "funding": n_funding}
        if verbose:
            print(f"  {symbol}: +{n_bars} archive bars, +{n_funding} funding rows")
    return counts


# ---------------------------------------------------------------------------
# Funding for the current month
# ---------------------------------------------------------------------------
# The archive publishes funding only as monthly files, and the futures API
# refuses US addresses, so the most recent weeks of funding would otherwise be
# missing. Binance's formula is public:
#
#     F = P + clamp(I - P, -0.05%, +0.05%),   I = 0.01% per 8h,
#
# where P is the average premium index over the funding interval. The premium
# index IS published daily, so recent settlements are estimated from it and
# stored with source='estimate'; the official monthly file replaces them when
# it lands (INSERT OR REPLACE on the same timestamp). Validated against months
# where both exist: see tests/test_funding_estimate.py and docs/DATA_NOTES.md.

INTEREST_PER_8H = 0.0001
CLAMP = 0.0005


def estimate_funding(premium_close: pd.Series, interval_hours: int = 8) -> pd.DataFrame:
    """Funding settlements implied by hourly premium-index closes (UTC index)."""
    if premium_close.empty:
        return pd.DataFrame(columns=["ts", "rate"])
    start = premium_close.index.min().floor(f"{interval_hours}h")
    end = premium_close.index.max() + pd.Timedelta(hours=1)
    rows = []
    t = start + pd.Timedelta(hours=interval_hours)
    while t <= end:
        window = premium_close[(premium_close.index >= t - pd.Timedelta(hours=interval_hours))
                               & (premium_close.index < t)]
        if len(window) == interval_hours:            # only complete intervals
            p = float(window.mean())
            rate = p + min(max(INTEREST_PER_8H - p, -CLAMP), CLAMP)
            rows.append((int(t.value // 1_000_000), rate))
        t += pd.Timedelta(hours=interval_hours)
    return pd.DataFrame(rows, columns=["ts", "rate"])


def sync_funding_estimates(conn, symbols=config.SYMBOLS, today=None, verbose=True) -> dict:
    today = today or dt.datetime.now(dt.timezone.utc).date()
    out = {}
    for symbol in symbols:
        row = conn.execute("SELECT MAX(ts) t FROM funding WHERE symbol=? AND source='vision'",
                           (symbol,)).fetchone()
        if not row["t"]:
            continue
        last = pd.Timestamp(row["t"], unit="ms", tz="UTC")
        day = (last - pd.Timedelta(hours=8)).date()
        closes = []
        while day < today:
            url = (f"{config.VISION}/daily/premiumIndexKlines/{symbol}/1h/"
                   f"{symbol}-1h-{day.isoformat()}.zip")
            dest = config.RAW / url.split("/data/futures/um/", 1)[1]
            try:
                blob = fetch.cached_download(url, dest).read_bytes()
                frame = parse_klines(blob)
                closes.append(pd.Series(frame["close"].to_numpy(),
                                        index=pd.to_datetime(frame["ts"], unit="ms", utc=True)))
            except fetch.NotPublished:
                pass
            day += dt.timedelta(days=1)
        if not closes:
            out[symbol] = 0
            continue
        est = estimate_funding(pd.concat(closes).sort_index())
        est = est[est["ts"] > row["t"]]
        # Never overwrite an official settlement with an estimate.
        n = store.upsert_funding(conn, symbol, est, "estimate") if not est.empty else 0
        out[symbol] = n
        if verbose:
            print(f"  {symbol}: +{n} estimated funding settlements (premium index)")
    return out
