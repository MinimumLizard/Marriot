"""Engine correctness on hand-built bars, where every number can be worked by hand."""

import numpy as np
import pandas as pd
import pytest

from backtest import engine
from backtest.engine import Config, Costs

NO_COST = Costs(taker_fee=0.0, slippage=0.0, mmr=0.004)


def bars_from(prices_ohlc, start="2024-01-01"):
    idx = pd.date_range(start, periods=len(prices_ohlc), freq="1h", tz="UTC")
    return pd.DataFrame(prices_ohlc, columns=["open", "high", "low", "close"], index=idx)


def signals(index, targets, stop_dist=10.0, **extra):
    frame = pd.DataFrame({"target": targets, "stop_dist": stop_dist}, index=index)
    for k, v in extra.items():
        frame[k] = v
    return frame


def flat_bars(n, px=100.0):
    return bars_from([(px, px + 0.5, px - 0.5, px)] * n)


def test_entry_is_next_open_and_sized_by_risk():
    b = bars_from([(100, 101, 99, 100), (102, 103, 101, 102), (102, 103, 101, 102)])
    s = signals(b.index, [1, 1, 1], stop_dist=10.0)
    r = engine.run(b, s, None, Config(equity=10_000, risk=0.01, max_leverage=10, costs=NO_COST))
    t = r.trades.iloc[0]
    assert t["entry_time"] == b.index[1]            # decided at close 0, filled at open 1
    assert t["entry_price"] == 102
    # risk 1% of 10k = $100 over a 10-point stop -> 10 units, notional 1020
    assert t["qty"] == pytest.approx(100 / 10)
    assert t["initial_stop"] == 92


def test_leverage_cap_binds():
    b = flat_bars(3)
    s = signals(b.index, [1, 1, 1], stop_dist=0.1)    # absurdly tight stop
    r = engine.run(b, s, None, Config(equity=10_000, risk=0.02, max_leverage=3, costs=NO_COST))
    assert r.trades.iloc[0]["notional"] == pytest.approx(30_000)


def test_stop_fills_at_stop_or_worse_on_gap():
    # long from open of bar 1 at 100 with stop 90; bar 2 trades down to 89 -> fill 90
    b = bars_from([(100, 100, 100, 100), (100, 101, 99, 100), (95, 96, 89, 92), (92, 92, 92, 92)])
    s = signals(b.index, [1, 1, 1, 1], stop_dist=10.0)
    r = engine.run(b, s, None, Config(max_leverage=10, costs=NO_COST))
    t = r.trades.iloc[0]
    assert t["reason"] == "stop" and t["exit_price"] == 90
    # gap: bar opens at 85, below the stop -> fill at the open, not the stop
    b2 = bars_from([(100, 100, 100, 100), (100, 101, 99, 100), (85, 86, 84, 85), (85, 85, 85, 85)])
    r2 = engine.run(b2, s, None, Config(max_leverage=10, costs=NO_COST))
    assert r2.trades.iloc[0]["exit_price"] == 85


def test_no_reentry_until_signal_rearms():
    b = bars_from([(100, 100, 100, 100), (100, 100, 100, 100), (100, 100, 80, 85)]
                  + [(85, 86, 84, 85)] * 4)
    s = signals(b.index, [1, 1, 1, 1, 0, 1, 1], stop_dist=10.0)
    r = engine.run(b, s, None, Config(max_leverage=10, costs=NO_COST))
    assert list(r.trades["reason"]) == ["stop", "open"]
    # re-entry only after the target went to 0 at bar 4 and back to 1 at bar 5
    assert r.trades.iloc[1]["entry_time"] == b.index[6]


def test_funding_long_pays_short_receives():
    b = flat_bars(10)
    fund = pd.Series([0.001], index=[b.index[5]])      # 0.1% settles at bar 5 open
    for side in (1, -1):
        s = signals(b.index, [side] * 10, stop_dist=50.0)
        r = engine.run(b, s, fund, Config(equity=10_000, risk=1.0, max_leverage=1, costs=NO_COST))
        notional = 10_000                                # capped at 1x
        assert r.totals["funding"] == pytest.approx(side * notional * 0.001)
        assert r.equity.iloc[-1] == pytest.approx(10_000 - side * notional * 0.001)


def test_fees_and_slippage_round_trip():
    b = flat_bars(4)
    s = signals(b.index, [1, 1, 0, 0], stop_dist=50.0)
    costs = Costs(taker_fee=0.0005, slippage=0.0002)
    r = engine.run(b, s, None, Config(equity=10_000, risk=1.0, max_leverage=1, costs=costs))
    # buy at 100.02, sell at 99.98, fees 5bp each side
    expected_loss = 10_000 * (1 - 99.98 / 100.02) + 10_000 * 0.0005 + 10_000 * 99.98 / 100.02 * 0.0005
    assert 10_000 - r.equity.iloc[-1] == pytest.approx(expected_loss, rel=1e-6)


def test_liquidation_on_gap_through_stop():
    # 10x long (liquidation ~ -9.6%), the bar gaps open 15% lower, through stop AND liq
    b = bars_from([(100, 100, 100, 100), (100, 100, 100, 100), (85, 85, 80, 82), (82, 82, 82, 82)])
    s = signals(b.index, [1, 1, 1, 1], stop_dist=5.0)  # 100% risk / 5% stop -> capped at 10x
    r = engine.run(b, s, None, Config(equity=10_000, risk=1.0, max_leverage=10, costs=NO_COST))
    t = r.trades.iloc[0]
    assert t["leverage"] == 10 and t["reason"] == "LIQUIDATED"
    assert r.equity.iloc[-1] == pytest.approx(0.0, abs=1e-6)


def test_short_profit_and_trailing_stop():
    prices = [(100, 100, 100, 100), (100, 100, 100, 100), (95, 96, 94, 95), (90, 91, 89, 90),
              (90, 96, 90, 95), (95, 95, 95, 95)]
    b = bars_from(prices)
    trail = [np.nan, np.nan, 99.0, 93.0, 93.0, 93.0]
    s = signals(b.index, [-1] * 6, stop_dist=10.0, trail_short=trail)
    r = engine.run(b, s, None, Config(max_leverage=10, costs=NO_COST))
    t = r.trades.iloc[0]
    assert t["side"] == "SHORT" and t["reason"] == "stop"
    assert t["exit_price"] == 93.0 and t["pnl"] > 0      # trailed from 110 down to 93


def test_flip_closes_then_opens():
    b = flat_bars(5)
    s = signals(b.index, [1, 1, -1, -1, -1], stop_dist=50.0)
    r = engine.run(b, s, None, Config(costs=NO_COST))
    assert list(r.trades["side"]) == ["LONG", "SHORT"]
    assert r.trades.iloc[0]["exit_time"] == r.trades.iloc[1]["entry_time"] == b.index[3]


def test_execution_delay_fills_later_but_stops_are_not_delayed():
    b = bars_from([(100 + i, 101 + i, 99 + i, 100 + i) for i in range(6)])
    s = signals(b.index, [1] * 6, stop_dist=50.0)
    r = engine.run(b, s, None, Config(max_leverage=10, costs=NO_COST, delay=2))
    assert r.trades.iloc[0]["entry_time"] == b.index[3]      # close 0 -> open 1 + 2h
    assert r.trades.iloc[0]["entry_price"] == 103
