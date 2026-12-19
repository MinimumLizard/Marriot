"""Shared research plumbing: load data once, run a config, slice metrics by period."""

from concurrent.futures import ProcessPoolExecutor
from functools import lru_cache

import numpy as np
import pandas as pd

from backtest import engine, metrics
from pipeline import config, store
from strategies import library

IS_END = "2024-01-01"            # in-sample: 2020-01-01 .. 2023-12-31
RESEARCH_CFG = engine.Config(equity=10_000, risk=0.01, max_leverage=5.0)


@lru_cache(maxsize=None)
def data(symbol):
    conn = store.connect()
    bars = store.load_bars(conn, symbol)
    funding = store.load_funding(conn, symbol)
    # regularise to a complete hourly grid: exchange outages become flat bars
    full = pd.date_range(bars.index[0], bars.index[-1], freq="1h")
    if len(full) != len(bars):
        bars = bars.reindex(full)
        bars["close"] = bars["close"].ffill()
        for col in ("open", "high", "low"):
            bars[col] = bars[col].fillna(bars["close"])
        bars["volume"] = bars["volume"].fillna(0)
    return bars[["open", "high", "low", "close", "volume"]], funding


def run(symbol, family, params, cfg=RESEARCH_CFG, funding_filter=False):
    bars, funding = data(symbol)
    sig = library.build(family, bars, funding, params, use_funding_filter=funding_filter)
    return engine.run(bars, sig, funding, cfg)


def period_stats(result, start=None, end=None):
    eq = result.equity
    lev = result.position
    tr = result.trades
    if start is not None:
        eq, lev = eq[eq.index >= start], lev[lev.index >= start]
        tr = tr[tr["entry_time"] >= pd.Timestamp(start, tz="UTC")] if len(tr) else tr
    if end is not None:
        eq, lev = eq[eq.index < end], lev[lev.index < end]
        tr = tr[tr["entry_time"] < pd.Timestamp(end, tz="UTC")] if len(tr) else tr
    return metrics.summary(eq, tr, lev)


def _job(args):
    symbol, family, params, ff = args
    res = run(symbol, family, params, funding_filter=ff)
    daily = metrics.daily(res.equity)
    return (symbol, family, params, ff, daily,
            period_stats(res, end=IS_END), period_stats(res, start=IS_END))


def run_many(jobs, workers=4):
    with ProcessPoolExecutor(workers) as pool:
        return list(pool.map(_job, jobs, chunksize=4))


def buy_and_hold(symbol, start=None, end=None):
    bars, _ = data(symbol)
    close = bars["close"]
    if start:
        close = close[close.index >= start]
    if end:
        close = close[close.index < end]
    return metrics.summary(close / close.iloc[0] * 10_000)


def sharpe_of(daily_equity, start=None, end=None):
    eq = daily_equity
    if start is not None:
        eq = eq[eq.index >= start]
    if end is not None:
        eq = eq[eq.index < end]
    r = eq.pct_change().dropna()
    return float(r.mean() / r.std() * np.sqrt(365)) if len(r) > 30 and r.std() > 0 else 0.0
