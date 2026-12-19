"""Indicators and timeframe alignment.

Every indicator here is causal: the value at bar t uses bars <= t only. The
one place lookahead can sneak in is moving between timeframes, so that is
done in exactly one function, `to_base`, which is tested on its own
(tests/test_alignment.py).
"""

import numpy as np
import pandas as pd


def resample(bars: pd.DataFrame, rule: str) -> pd.DataFrame:
    """Aggregate hourly bars (indexed by open time) to `rule` ('4h', '1D').

    Incomplete trailing buckets are dropped: a 4h bar built from 2 hours is not
    a 4h bar, and trading its "close" would be trading on a partial candle.
    """
    agg = bars.resample(rule, label="left", closed="left").agg(
        {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"})
    counts = bars["close"].resample(rule, label="left", closed="left").count()
    expected = pd.Timedelta(rule) // pd.Timedelta("1h")
    agg = agg[counts >= expected]
    return agg.dropna(subset=["close"])


def to_base(htf: pd.DataFrame | pd.Series, rule: str, base_index: pd.DatetimeIndex,
            base: str = "1h"):
    """Place higher-timeframe values on the hourly grid without lookahead.

    A 4h bar labelled 08:00 covers [08:00, 12:00); its close is known at 12:00,
    i.e. at the close of the hourly bar labelled 11:00. So the value is shifted
    to that hourly bar, then forward-filled. The engine acts on a value at the
    NEXT hourly open (12:00) -- the first moment a trader could act on it.
    """
    shifted = htf.copy()
    shifted.index = shifted.index + pd.Timedelta(rule) - pd.Timedelta(base)
    return shifted.reindex(base_index, method="ffill")


def ema(x: pd.Series, n: int) -> pd.Series:
    return x.ewm(span=n, adjust=False, min_periods=n).mean()


def true_range(bars: pd.DataFrame) -> pd.Series:
    prev = bars["close"].shift()
    return pd.concat([bars["high"] - bars["low"], (bars["high"] - prev).abs(),
                      (bars["low"] - prev).abs()], axis=1).max(axis=1)


def atr(bars: pd.DataFrame, n: int = 14) -> pd.Series:
    """Wilder's ATR."""
    return true_range(bars).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()


def rsi(close: pd.Series, n: int = 14) -> pd.Series:
    delta = close.diff()
    up = delta.clip(lower=0).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    down = (-delta.clip(upper=0)).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    rs = up / down.replace(0, np.nan)
    return (100 - 100 / (1 + rs)).fillna(100.0).where(up.notna())


def adx(bars: pd.DataFrame, n: int = 14) -> pd.Series:
    up = bars["high"].diff()
    down = -bars["low"].diff()
    plus_dm = pd.Series(np.where((up > down) & (up > 0), up, 0.0), index=bars.index)
    minus_dm = pd.Series(np.where((down > up) & (down > 0), down, 0.0), index=bars.index)
    tr = true_range(bars).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    plus_di = 100 * plus_dm.ewm(alpha=1 / n, adjust=False, min_periods=n).mean() / tr
    minus_di = 100 * minus_dm.ewm(alpha=1 / n, adjust=False, min_periods=n).mean() / tr
    dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
    return dx.ewm(alpha=1 / n, adjust=False, min_periods=n).mean()


def donchian(bars: pd.DataFrame, n: int):
    """Highest high / lowest low of the PREVIOUS n bars (excludes the current bar),
    so `close > upper` is a genuine breakout of a level known in advance."""
    return bars["high"].rolling(n).max().shift(), bars["low"].rolling(n).min().shift()


def efficiency_ratio(close: pd.Series, n: int) -> pd.Series:
    """Kaufman: |net move| / path length over n bars. 1 = straight line, 0 = noise."""
    net = (close - close.shift(n)).abs()
    path = close.diff().abs().rolling(n).sum()
    return net / path.replace(0, np.nan)


def realized_vol(close: pd.Series, n: int, periods_per_year: float) -> pd.Series:
    return np.log(close).diff().rolling(n).std() * np.sqrt(periods_per_year)


def zscore(x: pd.Series, n: int) -> pd.Series:
    mean = x.rolling(n, min_periods=n // 2).mean()
    sd = x.rolling(n, min_periods=n // 2).std()
    return (x - mean) / sd.replace(0, np.nan)


def funding_on(index: pd.DatetimeIndex, funding: pd.Series, rule: str,
               lookback_settlements: int = 9) -> pd.Series:
    """Trailing mean funding (last N settlements, default 3 days) known at each
    bar's close, on the bars of `index` (labelled by open time, width `rule`)."""
    if funding.empty:
        return pd.Series(np.nan, index=index)
    rolling = funding.rolling(lookback_settlements, min_periods=1).mean()
    close_times = index + pd.Timedelta(rule)
    pos = rolling.index.searchsorted(close_times, side="right") - 1
    values = np.where(pos >= 0, rolling.to_numpy()[np.clip(pos, 0, None)], np.nan)
    return pd.Series(values, index=index)
