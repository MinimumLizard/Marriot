"""Signal families. Each maps hourly bars (+ funding) to an engine signal frame.

Every family is long AND short, and each is a well-known idea with published
evidence in crypto -- nothing here is invented to fit the sample:

trend      EMA crossover on 4h bars, chandelier trailing stop.
           Time-series trend is the most robust anomaly in crypto (Liu &
           Tsyvinski 2021, "Risks and Returns of Cryptocurrency").
breakout   Donchian channel breakout ("turtle"): enter on an N-bar high/low,
           exit at the opposite M-bar channel, which trails as a stop.
tsmom      Time-series momentum vote across several lookbacks on daily bars
           (Moskowitz, Ooi & Pedersen 2012), entered only when they agree.
pullback   Buy dips in an uptrend / sell rips in a downtrend: short-horizon RSI
           extreme against the daily trend, held for a few days.

Overlay
funding    Blocks new entries on the crowded side: no new longs when trailing
           funding is in its top tail (longs paying heavily), no new shorts in
           its bottom tail. Crowded positioning unwinds violently.

Parameters are deliberately few, and grids coarse (see research/sweep.py):
every parameter is a degree of freedom the backtest can overfit.
"""

import itertools

import numpy as np
import pandas as pd

from features import indicators as ind


def _frame(base_index, htf, rule, cols):
    out = ind.to_base(htf[cols], rule, base_index)
    out["target"] = out["target"].fillna(0).astype(int)
    return out


def _chandelier(htf, n, k, atr):
    return (htf["high"].rolling(n).max() - k * atr,
            htf["low"].rolling(n).min() + k * atr)


def trend(bars, funding, tf="4h", fast=20, slow=100, stop_k=3.0, trail_k=4.0, trail_n=22):
    htf = ind.resample(bars, tf)
    atr = ind.atr(htf, 14)
    diff = ind.ema(htf["close"], fast) - ind.ema(htf["close"], slow)
    htf = htf.assign(target=np.sign(diff).fillna(0), stop_dist=stop_k * atr)
    htf["trail_long"], htf["trail_short"] = _chandelier(htf, trail_n, trail_k, atr)
    return _frame(bars.index, htf, tf, ["target", "stop_dist", "trail_long", "trail_short"])


def breakout(bars, funding, tf="4h", entry_n=55, exit_n=20, stop_k=3.0):
    htf = ind.resample(bars, tf)
    atr = ind.atr(htf, 14)
    up_e, dn_e = ind.donchian(htf, entry_n)
    up_x, dn_x = ind.donchian(htf, exit_n)
    close = htf["close"].to_numpy()
    ue, de, ux, dx = (s.to_numpy() for s in (up_e, dn_e, up_x, dn_x))
    state, target = 0, np.zeros(len(htf))
    for i in range(len(htf)):
        if np.isnan(ue[i]):
            continue
        if close[i] > ue[i]:
            state = 1
        elif close[i] < de[i]:
            state = -1
        elif state == 1 and close[i] < dx[i]:
            state = 0
        elif state == -1 and close[i] > ux[i]:
            state = 0
        target[i] = state
    # the exit channel doubles as the trailing stop (fills intrabar at the level)
    htf = htf.assign(target=target, stop_dist=stop_k * atr,
                     trail_long=htf["low"].rolling(exit_n).min(),
                     trail_short=htf["high"].rolling(exit_n).max())
    return _frame(bars.index, htf, tf, ["target", "stop_dist", "trail_long", "trail_short"])


def tsmom(bars, funding, tf="1D", lookbacks=(7, 14, 28, 56), agree=1.0, stop_k=2.5,
          trail_k=3.5, trail_n=20):
    htf = ind.resample(bars, tf)
    atr = ind.atr(htf, 14)
    votes = sum(np.sign(htf["close"] / htf["close"].shift(n) - 1) for n in lookbacks) / len(lookbacks)
    target = np.where(votes >= agree - 1e-9, 1, np.where(votes <= -agree + 1e-9, -1, 0))
    htf = htf.assign(target=target, stop_dist=stop_k * atr)
    htf.loc[votes.isna(), "target"] = 0
    htf["trail_long"], htf["trail_short"] = _chandelier(htf, trail_n, trail_k, atr)
    return _frame(bars.index, htf, tf, ["target", "stop_dist", "trail_long", "trail_short"])


def pullback(bars, funding, tf="4h", trend_n=50, rsi_n=3, entry=15, exit_=60, stop_k=2.5,
             max_bars=18):
    htf = ind.resample(bars, tf)
    atr = ind.atr(htf, 14)
    daily = ind.resample(bars, "1D")
    d_trend = np.sign(daily["close"] - ind.ema(daily["close"], trend_n))
    # daily trend known at the daily close, placed on the 4h grid causally
    d_on_htf = ind.to_base(d_trend, "1D", htf.index, base=tf)
    r = ind.rsi(htf["close"], rsi_n).to_numpy()
    tr = d_on_htf.to_numpy()
    state, held = 0, 0
    target = np.zeros(len(htf))
    for i in range(len(htf)):
        if np.isnan(r[i]) or np.isnan(tr[i]):
            continue
        if state == 0:
            if tr[i] > 0 and r[i] < entry:
                state, held = 1, 0
            elif tr[i] < 0 and r[i] > 100 - entry:
                state, held = -1, 0
        else:
            held += 1
            if (state == 1 and (r[i] > exit_ or tr[i] < 0)) or \
               (state == -1 and (r[i] < 100 - exit_ or tr[i] > 0)) or held >= max_bars:
                state = 0
        target[i] = state
    htf = htf.assign(target=target, stop_dist=stop_k * atr)
    return _frame(bars.index, htf, tf, ["target", "stop_dist"])


def funding_filter(signals, bars, funding, window_days=90, z=2.0):
    """Turn entries on the crowded side into 'flat'. Exits are untouched."""
    if funding is None or funding.empty:
        return signals
    f = funding.rolling(9, min_periods=3).mean()          # ~3 days of settlements
    fz = ind.zscore(f, window_days * 3)
    fz_on = fz.reindex(bars.index, method="ffill")         # settlement known at its time
    out = signals.copy()
    crowded_long = (fz_on > z).to_numpy()
    crowded_short = (fz_on < -z).to_numpy()
    tgt = out["target"].to_numpy().copy()
    prev = np.concatenate([[0], tgt[:-1]])
    # only block a NEW entry; an existing position is left to its own exit
    new_long = (tgt == 1) & (prev != 1)
    new_short = (tgt == -1) & (prev != -1)
    block = np.zeros(len(tgt), bool)
    blocked_side = 0
    for i in range(len(tgt)):
        if blocked_side and tgt[i] != blocked_side:
            blocked_side = 0
        if (new_long[i] and crowded_long[i]) or (new_short[i] and crowded_short[i]):
            blocked_side = tgt[i]
        if blocked_side and tgt[i] == blocked_side:
            block[i] = True
    tgt[block] = 0
    out["target"] = tgt
    return out


FAMILIES = {"trend": trend, "breakout": breakout, "tsmom": tsmom, "pullback": pullback}

# Coarse grids. Sizes are recorded and fed to the deflated Sharpe ratio.
GRIDS = {
    "trend": dict(tf=["4h"], fast=[10, 20, 40], slow=[60, 100, 200], stop_k=[2.0, 3.0, 4.0],
                  trail_k=[3.0, 4.0, 6.0]),
    "breakout": dict(tf=["4h"], entry_n=[30, 55, 90, 120], exit_n=[10, 20, 40],
                     stop_k=[2.0, 3.0, 4.0]),
    "tsmom": dict(tf=["1D"], lookbacks=[(7, 14, 28, 56), (14, 28, 56), (28, 56, 112), (7, 28)],
                  agree=[0.5, 1.0], stop_k=[2.0, 3.0], trail_k=[3.0, 4.0, 6.0]),
    "pullback": dict(tf=["4h"], trend_n=[20, 50, 100], rsi_n=[2, 3], entry=[10, 20],
                     exit_=[55, 70], stop_k=[2.0, 3.0]),
}


def grid(family):
    spec = GRIDS[family]
    keys = list(spec)
    for combo in itertools.product(*(spec[k] for k in keys)):
        params = dict(zip(keys, combo))
        if family == "trend" and params["fast"] >= params["slow"]:
            continue
        if family == "breakout" and params["exit_n"] >= params["entry_n"]:
            continue
        yield params


def build(family, bars, funding, params, use_funding_filter=False, **filter_kw):
    sig = FAMILIES[family](bars, funding, **params)
    if use_funding_filter:
        sig = funding_filter(sig, bars, funding, **filter_kw)
    return sig
