"""Performance statistics. Sharpe/Sortino use DAILY returns annualised by
sqrt(365): crypto trades every day, and hourly returns overstate Sharpe via
intraday autocorrelation."""

import math

import numpy as np
import pandas as pd
from statistics import NormalDist

_N = NormalDist()
norm_cdf, norm_ppf = _N.cdf, _N.inv_cdf


def daily(equity: pd.Series) -> pd.Series:
    return equity.resample("1D").last().dropna()


def max_drawdown(equity: pd.Series) -> float:
    peak = equity.cummax()
    return float((equity / peak - 1).min())


def summary(equity: pd.Series, trades: pd.DataFrame | None = None,
            leverage: pd.Series | None = None) -> dict:
    eq = daily(equity)
    if len(eq) < 2 or eq.iloc[0] <= 0:
        return {}
    rets = eq.pct_change().dropna()
    years = (eq.index[-1] - eq.index[0]).days / 365.25
    total = eq.iloc[-1] / eq.iloc[0] - 1
    cagr = (eq.iloc[-1] / eq.iloc[0]) ** (1 / years) - 1 if years > 0 and eq.iloc[-1] > 0 else -1.0
    sd = rets.std()
    downside = rets[rets < 0].std()
    mdd = max_drawdown(equity)
    out = {
        "start": eq.index[0].date().isoformat(), "end": eq.index[-1].date().isoformat(),
        "years": years, "total_return": total, "cagr": cagr,
        "vol": sd * math.sqrt(365),
        "sharpe": rets.mean() / sd * math.sqrt(365) if sd > 0 else 0.0,
        "sortino": rets.mean() / downside * math.sqrt(365) if downside > 0 else 0.0,
        "max_dd": mdd, "calmar": cagr / -mdd if mdd < 0 else np.nan,
        "skew": float(rets.skew()), "n_days": len(rets),
    }
    if leverage is not None:
        in_mkt = leverage[leverage != 0]
        out["exposure"] = len(in_mkt) / len(leverage) if len(leverage) else 0.0
        out["avg_leverage"] = float(in_mkt.abs().mean()) if len(in_mkt) else 0.0
    if trades is not None and len(trades):
        closed = trades[trades["reason"] != "open"]
        if len(closed):
            wins = closed[closed["pnl"] > 0]
            losses = closed[closed["pnl"] <= 0]
            hold = (closed["exit_time"] - closed["entry_time"]).dt.total_seconds() / 86400
            out.update({
                "trades": len(closed),
                "trades_per_year": len(closed) / years if years > 0 else np.nan,
                "win_rate": len(wins) / len(closed),
                "profit_factor": wins["pnl"].sum() / -losses["pnl"].sum()
                if len(losses) and losses["pnl"].sum() < 0 else np.inf,
                "avg_r": float(closed["r"].mean()),
                "avg_win_r": float(wins["r"].mean()) if len(wins) else 0.0,
                "avg_loss_r": float(losses["r"].mean()) if len(losses) else 0.0,
                "avg_hold_days": float(hold.mean()),
                "longs": int((closed["side"] == "LONG").sum()),
                "shorts": int((closed["side"] == "SHORT").sum()),
                "long_pnl": float(closed.loc[closed["side"] == "LONG", "pnl"].sum()),
                "short_pnl": float(closed.loc[closed["side"] == "SHORT", "pnl"].sum()),
                "liquidations": int((closed["reason"] == "LIQUIDATED").sum()),
            })
    return out


def deflated_sharpe(sharpe_annual: float, n_days: int, n_trials: int, skew: float = 0.0,
                    kurt: float = 3.0, trial_sharpe_sd: float | None = None) -> float:
    """Bailey & Lopez de Prado (2014): probability the true Sharpe is > 0 after
    accounting for having picked the best of `n_trials` configurations.

    Works in per-period (daily) units. `trial_sharpe_sd` is the dispersion of
    annual Sharpe across the trials tried; if unknown, 0.5 is a typical value.
    """
    sr = sharpe_annual / math.sqrt(365)
    sd_trials = (trial_sharpe_sd if trial_sharpe_sd is not None else 0.5) / math.sqrt(365)
    gamma = 0.5772156649
    if n_trials > 1:
        sr0 = sd_trials * ((1 - gamma) * norm_ppf(1 - 1 / n_trials)
                           + gamma * norm_ppf(1 - 1 / (n_trials * math.e)))
    else:
        sr0 = 0.0
    denom = math.sqrt(max(1e-12, 1 - skew * sr + (kurt - 1) / 4 * sr * sr))
    return norm_cdf((sr - sr0) * math.sqrt(n_days - 1) / denom)
