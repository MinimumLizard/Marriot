"""The combined book: 3 strategies x 2 coins, each on 1/6 of the account.

    python -m research.portfolio        # writes data/reports/portfolio.json

Reports, for the frozen book in strategies/book.py:
* in-sample vs out-of-sample (2024-) vs buy-and-hold;
* the risk dial: what each risk-per-trade setting did to return, drawdown and
  leverage (leverage scales returns AND drawdowns; Sharpe barely moves);
* cost stress at 2x and 3x fees+slippage;
* year-by-year returns;
* a block-bootstrap of daily returns for the drawdown you should EXPECT over a
  year, rather than the one path history happened to take;
* the deflated Sharpe ratio, charging the result for the 420 configs tried.
"""

import json

import numpy as np
import pandas as pd

from backtest import engine, metrics
from pipeline import config
from research import common
from strategies import book, library

SLEEVES = [(s, f) for s in config.SYMBOLS for f in book.BOOK]


def sleeve_cfg(risk_total, cost_mult=1.0, delay=0):
    n = len(SLEEVES)
    return engine.Config(equity=10_000 / n, risk=risk_total * n,
                         max_leverage=book.SLEEVE_MAX_LEVERAGE,
                         costs=engine.Costs().scaled(cost_mult), delay=delay)


def run_book(risk_total=book.DEFAULT_RISK, cost_mult=1.0, delay=0):
    results = {}
    for sym, fam in SLEEVES:
        results[(sym, fam)] = common.run(sym, fam, book.BOOK[fam],
                                         cfg=sleeve_cfg(risk_total, cost_mult, delay))
    equity = sum(r.equity for r in results.values())
    notional = sum(r.position * r.equity for r in results.values())
    leverage = notional / equity.replace(0, np.nan)
    trades = pd.concat([r.trades.assign(symbol=s, strategy=f) for (s, f), r in results.items()
                        if len(r.trades)], ignore_index=True)
    return equity, leverage.fillna(0), trades, results


def stats(equity, leverage, trades, start=None, end=None):
    e, l, t = equity, leverage, trades
    if start:
        e, l = e[e.index >= start], l[l.index >= start]
        t = t[t["entry_time"] >= pd.Timestamp(start, tz="UTC")]
    if end:
        e, l = e[e.index < end], l[l.index < end]
        t = t[t["entry_time"] < pd.Timestamp(end, tz="UTC")]
    s = metrics.summary(e, t, l)
    s["avg_gross_leverage"] = float(l.abs().mean())
    s["max_gross_leverage"] = float(l.abs().max())
    return s


def bootstrap_drawdowns(daily_returns, horizon=365, block=20, n=2000, seed=7):
    rng = np.random.default_rng(seed)
    r = daily_returns.to_numpy()
    out_dd, out_ret = [], []
    for _ in range(n):
        idx = []
        while len(idx) < horizon:
            start = rng.integers(0, len(r) - block)
            idx.extend(range(start, start + block))
        path = np.cumprod(1 + r[idx[:horizon]])
        out_dd.append(float((path / np.maximum.accumulate(path) - 1).min()))
        out_ret.append(float(path[-1] - 1))
    q = lambda a, p: float(np.quantile(a, p))
    return {"dd_median": q(out_dd, .5), "dd_p95": q(out_dd, .05), "dd_p99": q(out_dd, .01),
            "ret_p5": q(out_ret, .05), "ret_median": q(out_ret, .5), "ret_p95": q(out_ret, .95),
            "prob_loss_year": float(np.mean(np.array(out_ret) < 0))}


def main():
    research = json.loads((config.REPORTS / "research.json").read_text())
    out = {"book": {k: {kk: list(vv) if isinstance(vv, tuple) else vv for kk, vv in v.items()}
                    for k, v in book.BOOK.items()},
           "default_risk": book.DEFAULT_RISK}

    equity, lev, trades, results = run_book()
    out["is"] = stats(equity, lev, trades, end=common.IS_END)
    out["oos"] = stats(equity, lev, trades, start=common.IS_END)
    out["full"] = stats(equity, lev, trades)
    bh = {s: {"is": common.buy_and_hold(s, end=common.IS_END),
              "oos": common.buy_and_hold(s, start=common.IS_END)} for s in config.SYMBOLS}
    out["buy_and_hold"] = bh

    print("COMBINED BOOK at default risk "
          f"{book.DEFAULT_RISK:.2%} of equity per trade per sleeve")
    for name in ("is", "oos", "full"):
        s = out[name]
        print(f"  {name:>4}: Sharpe {s['sharpe']:.2f}  CAGR {s['cagr']:6.1%}  maxDD {s['max_dd']:6.1%}"
              f"  trades {s.get('trades', 0):4d}  win {s.get('win_rate', 0):.0%}"
              f"  PF {s.get('profit_factor', 0):.2f}  avg lev {s['avg_gross_leverage']:.2f}x"
              f"  max lev {s['max_gross_leverage']:.2f}x")
    for s in config.SYMBOLS:
        print(f"  B&H {s} OOS: Sharpe {bh[s]['oos']['sharpe']:.2f} CAGR {bh[s]['oos']['cagr']:6.1%}"
              f" maxDD {bh[s]['oos']['max_dd']:6.1%}")

    # sleeve breakdown OOS
    out["sleeves"] = {}
    for (sym, fam), r in results.items():
        st = common.period_stats(r, start=common.IS_END)
        out["sleeves"][f"{sym}|{fam}"] = st
        print(f"    {sym} {fam:<9} OOS Sharpe {st.get('sharpe', 0):5.2f} trades {st.get('trades', 0)}")

    # correlations between sleeves (daily returns, full period)
    dr = pd.DataFrame({f"{s[:3]}-{f}": metrics.daily(r.equity).pct_change() for (s, f), r in results.items()})
    out["corr"] = dr.corr().round(2).to_dict()
    print("  sleeve correlation (avg off-diagonal): "
          f"{(dr.corr().values.sum() - len(dr.columns)) / (len(dr.columns)**2 - len(dr.columns)):.2f}")

    # risk dial
    print("\nRISK DIAL (OOS 2024-, then full 2020-)")
    out["risk_dial"] = []
    for risk in (0.0025, 0.005, 0.0075, 0.01, 0.015, 0.02):
        e, l, t, _ = run_book(risk)
        so, sf = stats(e, l, t, start=common.IS_END), stats(e, l, t)
        boot = bootstrap_drawdowns(metrics.daily(e).pct_change().dropna())
        row = {"risk": risk, "oos": so, "full": sf, "bootstrap": boot}
        out["risk_dial"].append(row)
        print(f"  risk {risk:.2%}: OOS CAGR {so['cagr']:6.1%} DD {so['max_dd']:6.1%} | full CAGR "
              f"{sf['cagr']:6.1%} DD {sf['max_dd']:6.1%} Sharpe {sf['sharpe']:.2f} | lev avg "
              f"{sf['avg_gross_leverage']:.2f}x max {sf['max_gross_leverage']:.2f}x | 1y DD p95 "
              f"{boot['dd_p95']:6.1%} P(losing year) {boot['prob_loss_year']:.0%} liq {sf.get('liquidations', 0)}")

    # cost stress
    print("\nCOST STRESS (full period, default risk)")
    out["cost_stress"] = []
    for k in (0.0, 1.0, 2.0, 3.0):
        e, l, t, _ = run_book(cost_mult=k)
        sf, so = stats(e, l, t), stats(e, l, t, start=common.IS_END)
        out["cost_stress"].append({"mult": k, "full": sf, "oos": so})
        print(f"  {k:.0f}x costs: Sharpe {sf['sharpe']:.2f} CAGR {sf['cagr']:6.1%}  (OOS Sharpe {so['sharpe']:.2f})")

    # execution delay: the backtest fills at the next open; a person (or a late
    # scheduler) acts hours later. Stops on the exchange still fire on time.
    print("\nEXECUTION DELAY (hours after the signal bar closes)")
    out["delay_stress"] = []
    for hours in (0, 1, 2, 4, 8, 12, 24):
        e, l, t, _ = run_book(delay=hours)
        sf, so = stats(e, l, t), stats(e, l, t, start=common.IS_END)
        out["delay_stress"].append({"hours": hours, "full": sf, "oos": so})
        print(f"  +{hours:>2}h: Sharpe {sf['sharpe']:.2f} CAGR {sf['cagr']:6.1%} maxDD {sf['max_dd']:6.1%}"
              f"  (OOS Sharpe {so['sharpe']:.2f}, CAGR {so['cagr']:6.1%})")

    # yearly
    d = metrics.daily(equity)
    ye = d.groupby(d.index.year).last()
    base = ye.shift(1)
    base.iloc[0] = d.iloc[0]
    yearly = ye / base - 1
    bh_year = {}
    for s in config.SYMBOLS:
        c = metrics.daily(common.data(s)[0]["close"])
        ce = c.groupby(c.index.year).last()
        cb = ce.shift(1)
        cb.iloc[0] = c.iloc[0]
        bh_year[s] = (ce / cb - 1).to_dict()
    out["yearly"] = {int(y): {"book": float(v), **{s: float(bh_year[s][y]) for s in config.SYMBOLS}}
                     for y, v in yearly.items()}
    print("\nYEARLY  book   BTC    ETH")
    for y, row in out["yearly"].items():
        print(f"  {y}  {row['book']:6.1%} {row['BTCUSDT']:6.1%} {row['ETHUSDT']:6.1%}")

    # Statistical significance, applied where each test belongs:
    # * OOS was never used for selection, so it gets the plain probabilistic
    #   Sharpe ratio (no multiple-testing charge).
    # * IS is where 420 configs were compared, so the IS Sharpe is deflated --
    #   by the raw count (worst case) and by the effective number of
    #   independent trials, estimated from the eigenvalues of the trials'
    #   return correlation (most of the 420 are near-duplicates).
    so, si = out["oos"], out["is"]
    out["prob_sharpe_oos"] = metrics.deflated_sharpe(so["sharpe"], so["n_days"], 1, skew=so["skew"])
    n_eff = research.get("n_effective_trials", research["n_trials"])
    out["deflated_sharpe_is_raw"] = metrics.deflated_sharpe(
        si["sharpe"], si["n_days"], research["n_trials"], skew=si["skew"],
        trial_sharpe_sd=research["trial_sharpe_sd"])
    out["deflated_sharpe_is_eff"] = metrics.deflated_sharpe(
        si["sharpe"], si["n_days"], n_eff, skew=si["skew"],
        trial_sharpe_sd=research["trial_sharpe_sd"])
    out["n_effective_trials"] = n_eff
    print(f"\nOOS probabilistic Sharpe, P[true Sharpe > 0]: {out['prob_sharpe_oos']:.1%}")
    print(f"IS deflated Sharpe: {out['deflated_sharpe_is_raw']:.1%} charging all "
          f"{research['n_trials']} trials; {out['deflated_sharpe_is_eff']:.1%} charging "
          f"{n_eff:.0f} effective independent trials")

    out["equity"] = [(t.isoformat(), float(v)) for t, v in d.items()]
    lev_d = lev.resample("1D").mean()
    out["leverage_daily"] = [(t.isoformat(), float(v)) for t, v in lev_d.items()]
    (config.REPORTS / "portfolio.json").write_text(json.dumps(out, indent=1, default=float))
    print("wrote data/reports/portfolio.json")


if __name__ == "__main__":
    main()
