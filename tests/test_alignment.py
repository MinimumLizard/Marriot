"""No lookahead across timeframes: the property every backtest number rests on."""

import numpy as np
import pandas as pd

from features import indicators as ind
from pipeline import vision
from strategies import library


def hourly(n=24 * 20, seed=0):
    rng = np.random.default_rng(seed)
    close = 100 * np.exp(np.cumsum(rng.normal(0, 0.01, n)))
    idx = pd.date_range("2024-01-01", periods=n, freq="1h", tz="UTC")
    open_ = np.concatenate([[100], close[:-1]])
    return pd.DataFrame({"open": open_, "high": np.maximum(open_, close) * 1.002,
                         "low": np.minimum(open_, close) * 0.998, "close": close,
                         "volume": 1.0}, index=idx)


def test_resample_drops_partial_bucket():
    b = hourly(10)                                   # 2 full 4h bars + 2 hours
    assert len(ind.resample(b, "4h")) == 2


def test_4h_value_appears_only_at_its_last_hour():
    b = hourly(48)
    htf = ind.resample(b, "4h")
    on_base = ind.to_base(htf["close"], "4h", b.index)
    # the 4h bar 00:00-04:00 closes at the close of the 03:00 hourly bar
    assert np.isnan(on_base.iloc[2])
    assert on_base.iloc[3] == b["close"].iloc[3] == htf["close"].iloc[0]
    assert on_base.iloc[6] == htf["close"].iloc[0]  # unchanged until 07:00 close
    assert on_base.iloc[7] == htf["close"].iloc[1]


def test_strategies_do_not_peek():
    """Changing the future must not change any past signal."""
    b = hourly(24 * 200, seed=3)
    cut = len(b) - 24 * 10
    altered = b.copy()
    altered.iloc[cut:, :4] *= 1.5                     # rewrite the last 10 days
    funding = pd.Series(0.0001, index=b.index[::8])
    for family in library.FAMILIES:
        params = next(library.grid(family))
        a = library.build(family, b, funding, params)
        z = library.build(family, altered, funding, params)
        pd.testing.assert_frame_equal(a.iloc[:cut], z.iloc[:cut], check_exact=False)


def test_funding_estimate_formula():
    idx = pd.date_range("2024-01-01", periods=16, freq="1h", tz="UTC")
    flat = vision.estimate_funding(pd.Series(0.0002, index=idx))
    # P=0.02% -> clamp(0.01%-0.02%) = -0.01% -> F = 0.01% (the interest floor)
    assert np.allclose(flat["rate"], 0.0001)
    hot = vision.estimate_funding(pd.Series(0.002, index=idx))
    assert np.allclose(hot["rate"], 0.002 - 0.0005)
    assert pd.Timestamp(flat["ts"].iloc[0], unit="ms", tz="UTC") == idx[0] + pd.Timedelta(hours=8)
