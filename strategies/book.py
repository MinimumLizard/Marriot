"""The production book: which strategies run, with which parameters, and why.

Frozen from `python -m research.sweep` (2026-12-19), selected on 2020-2023 data
only, by the plateau rule, jointly across BTC and ETH:

family    params                                     IS Sharpe  OOS Sharpe (2024-)
trend     4h EMA 40/60, stop 3 ATR, trail 4 ATR        0.99        0.66
breakout  4h Donchian 120/20, stop 2 ATR               0.81        0.81
tsmom     1D vote over 7/14/28/56d, 3 of 4 agree,      1.11        0.98
          stop 3 ATR, trail 6 ATR

Excluded on evidence:
* pullback (buy-the-dip / sell-the-rip): grid-median OOS Sharpe -0.71, negative
  on both coins in every period. Mean reversion on 4h crypto bars does not pay
  after costs.
* funding-rate filter: no consistent improvement (walk-forward Sharpe worse for
  two of three families), so it stays out -- a knob that does not help is a
  knob that overfits.

Re-run the sweep at most once a year; changing these because of a bad month is
exactly the overfitting the sweep was built to avoid.
"""

BOOK = {
    "trend": {"tf": "4h", "fast": 40, "slow": 60, "stop_k": 3.0, "trail_k": 4.0},
    "breakout": {"tf": "4h", "entry_n": 120, "exit_n": 20, "stop_k": 2.0},
    "tsmom": {"tf": "1D", "lookbacks": (7, 14, 28, 56), "agree": 0.5, "stop_k": 3.0,
              "trail_k": 6.0},
}

LABELS = {
    "trend": "4h EMA trend (40/60)",
    "breakout": "4h Donchian breakout (120/20)",
    "tsmom": "Daily momentum vote (7-56d)",
}

# Default risk: fraction of TOTAL account equity lost if one sleeve's stop is
# hit. Six sleeves (3 strategies x 2 coins) -> worst simultaneous stop-out of
# everything is ~6x this. See research.portfolio for how this was chosen.
DEFAULT_RISK = 0.005
SLEEVE_MAX_LEVERAGE = 10.0          # per sleeve on its 1/6 share (=1.67x of total)
