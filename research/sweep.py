"""Parameter sweep, in-sample selection, out-of-sample test, walk-forward.

    python -m research.sweep            # writes data/reports/sweep.csv + research.json

How selection avoids fooling itself
-----------------------------------
1. One parameter set per family must work on BTC AND ETH (score = mean of
   the two in-sample Sharpes). A parameter set that only fits one coin is
   not a pattern, it is a coincidence.
2. Plateau, not peak: a config's score is the median of itself and its grid
   neighbours (one step away on one parameter). A peak surrounded by bad
   neighbours is noise; a plateau is a property of the market.
3. 2024-01-01 onwards is never seen during selection. The OOS column is the
   honest estimate; the in-sample column is optimistic by construction.
4. The MEDIAN out-of-sample Sharpe over the whole grid is reported per family:
   it is what the family is worth before anyone picks a winner.
5. Walk-forward: for each calendar year from 2022, the family's config is
   re-selected using only the years before it, then traded that year. The
   stitched result has no hindsight in it at all.
6. Every config tried is counted and fed to the deflated Sharpe ratio.
"""

import json
import math

import numpy as np
import pandas as pd

from backtest import metrics
from pipeline import config
from research import common
from strategies import library

WF_YEARS = [2022, 2023, 2024, 2025, 2026]


def _key(params):
    return json.dumps({k: list(v) if isinstance(v, tuple) else v for k, v in params.items()},
                      sort_keys=True)


def neighbours(family, params):
    spec = library.GRIDS[family]
    out = []
    for k, values in spec.items():
        if len(values) < 2:
            continue
        i = values.index(params[k])
        for j in (i - 1, i + 1):
            if 0 <= j < len(values):
                cand = dict(params, **{k: values[j]})
                out.append(cand)
    return out


def plateau_pick(family, table, score_col):
    """Config with the best median score over itself + neighbours."""
    scores = dict(zip(table["key"], table[score_col]))
    best, best_score = None, -math.inf
    for key, params in zip(table["key"], table["params"]):
        vals = [scores[key]] + [scores[_key(n)] for n in neighbours(family, params)
                                if _key(n) in scores]
        s = float(np.median(vals))
        if s > best_score:
            best, best_score = params, s
    return best, best_score


def main():
    jobs = [(sym, fam, p, ff) for fam in library.FAMILIES for p in library.grid(fam)
            for ff in (False, True) for sym in config.SYMBOLS]
    print(f"running {len(jobs)} backtests ({len(jobs)//2} configs x 2 coins)...")
    results = common.run_many(jobs)

    rows, daily = [], {}
    for sym, fam, params, ff, deq, is_s, oos_s in results:
        key = _key(params)
        daily[(sym, fam, key, ff)] = deq
        rows.append(dict(symbol=sym, family=fam, key=key, params=params, ff=ff,
                         is_sharpe=is_s.get("sharpe", 0), is_cagr=is_s.get("cagr", 0),
                         is_dd=is_s.get("max_dd", 0), is_trades=is_s.get("trades", 0),
                         oos_sharpe=oos_s.get("sharpe", 0), oos_cagr=oos_s.get("cagr", 0),
                         oos_dd=oos_s.get("max_dd", 0), oos_trades=oos_s.get("trades", 0)))
    df = pd.DataFrame(rows)
    config.REPORTS.mkdir(parents=True, exist_ok=True)
    df.drop(columns=["params"]).to_csv(config.REPORTS / "sweep.csv", index=False)

    # joint (BTC+ETH) table per family/filter
    joint = (df.groupby(["family", "ff", "key"])
               .agg(is_sharpe=("is_sharpe", "mean"), oos_sharpe=("oos_sharpe", "mean"),
                    is_min=("is_sharpe", "min"), oos_min=("oos_sharpe", "min"))
               .reset_index())
    joint["params"] = joint["key"].map(lambda k: {kk: tuple(v) if isinstance(v, list) else v
                                                  for kk, v in json.loads(k).items()})
    n_trials = len(joint)
    sd_trials = float(joint["is_sharpe"].std())

    # Effective number of independent trials: participation ratio of the
    # eigenvalues of the trials' daily-return correlation matrix (IS period).
    rets = pd.DataFrame({i: (daily[("BTCUSDT", f, k, ff)].pct_change()
                             + daily[("ETHUSDT", f, k, ff)].pct_change()) / 2
                         for i, (f, k, ff) in enumerate(zip(joint.family, joint.key, joint.ff))})
    rets = rets[rets.index < common.IS_END].dropna(how="all").fillna(0)
    eig = np.clip(np.linalg.eigvalsh(np.corrcoef(rets.to_numpy().T)), 0, None)
    n_eff = float(eig.sum() ** 2 / (eig ** 2).sum())
    report = {"n_trials": n_trials, "n_effective_trials": n_eff,
              "trial_sharpe_sd": sd_trials, "families": {}}
    print(f"\n{n_trials} joint configs tried (~{n_eff:.0f} effectively independent); "
          f"IS Sharpe dispersion {sd_trials:.2f}\n")
    hdr = (f"{'family':<9}{'fund':>5}{'grid med IS':>12}{'grid med OOS':>13}"
           f"{'pick IS':>9}{'pick OOS':>9}{'BTC OOS':>9}{'ETH OOS':>9}  params")
    print(hdr)
    for (fam, ff), table in joint.groupby(["family", "ff"]):
        table = table.reset_index(drop=True)
        pick, _ = plateau_pick(fam, table, "is_sharpe")
        prow = table[table["key"] == _key(pick)].iloc[0]
        per = df[(df.family == fam) & (df.ff == ff) & (df.key == _key(pick))].set_index("symbol")
        print(f"{fam:<9}{'on' if ff else 'off':>5}{table.is_sharpe.median():>12.2f}"
              f"{table.oos_sharpe.median():>13.2f}{prow.is_sharpe:>9.2f}{prow.oos_sharpe:>9.2f}"
              f"{per.loc['BTCUSDT','oos_sharpe']:>9.2f}{per.loc['ETHUSDT','oos_sharpe']:>9.2f}  "
              f"{_key(pick)}")
        report["families"][f"{fam}|{'ff' if ff else 'raw'}"] = dict(
            family=fam, funding_filter=ff, params=json.loads(_key(pick)),
            grid_median_is=float(table.is_sharpe.median()),
            grid_median_oos=float(table.oos_sharpe.median()),
            frac_oos_positive=float((table.oos_sharpe > 0).mean()),
            pick_is=float(prow.is_sharpe), pick_oos=float(prow.oos_sharpe),
            per_symbol={s: dict(per.loc[s, ["is_sharpe", "is_cagr", "is_dd", "is_trades",
                                            "oos_sharpe", "oos_cagr", "oos_dd", "oos_trades"]]
                                .astype(float)) for s in per.index})

    # ---- walk-forward ---------------------------------------------------
    print("\nwalk-forward (re-select each year on prior years only, trade that year):")
    wf = {}
    for (fam, ff), table in joint.groupby(["family", "ff"]):
        table = table.reset_index(drop=True)
        pieces, picks = {s: [] for s in config.SYMBOLS}, {}
        for year in WF_YEARS:
            start, end = f"{year}-01-01", f"{year + 1}-01-01"
            t = table.copy()
            t["score"] = [np.mean([common.sharpe_of(daily[(s, fam, k, ff)], end=start)
                                   for s in config.SYMBOLS]) for k in t["key"]]
            pick, _ = plateau_pick(fam, t, "score")
            picks[year] = json.loads(_key(pick))
            for s in config.SYMBOLS:
                deq = daily[(s, fam, _key(pick), ff)]
                prev = deq[deq.index < start]
                seg = deq[(deq.index >= start) & (deq.index < end)]
                if len(prev) and len(seg):
                    pieces[s].append(pd.concat([prev.iloc[-1:], seg]).pct_change().dropna())
        sym_rets = {s: pd.concat(p) for s, p in pieces.items() if p}
        combo = pd.concat(sym_rets, axis=1).fillna(0).mean(axis=1)   # 50/50 BTC/ETH
        eq = (1 + combo).cumprod() * 10_000
        st = metrics.summary(eq)
        wf[f"{fam}|{'ff' if ff else 'raw'}"] = dict(
            stats=st, picks=picks,
            per_symbol={s: metrics.summary((1 + r).cumprod() * 10_000) for s, r in sym_rets.items()},
            equity=[(d.isoformat(), float(v)) for d, v in eq.items()])
        print(f"  {fam:<9} fund={'on ' if ff else 'off'} Sharpe {st['sharpe']:5.2f}  "
              f"CAGR {st['cagr']:6.1%}  maxDD {st['max_dd']:6.1%}  ({st['start']}..{st['end']})")
    report["walk_forward"] = wf
    report["buy_and_hold"] = {s: {"is": common.buy_and_hold(s, end=common.IS_END),
                                  "oos": common.buy_and_hold(s, start=common.IS_END)}
                              for s in config.SYMBOLS}
    (config.REPORTS / "research.json").write_text(json.dumps(report, indent=1, default=float))
    print("\nwrote data/reports/sweep.csv, data/reports/research.json")


if __name__ == "__main__":
    main()
