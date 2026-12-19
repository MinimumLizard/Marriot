"""Today's signals: what the book holds right now, where its stops are, and what
would change it.

    python -m signals.live              # writes data/reports/signals.json + signals.txt

The live state is not a separate model: it is the LAST BAR of the exact same
backtest that produced the track record (same code path, same parameters,
same stop logic). So whatever the page says to hold is what the backtest would
be holding, and the record it shows is the record of these very rules.
"""

import json
import math

import numpy as np
import pandas as pd

from backtest import metrics
from features import indicators as ind
from pipeline import config
from research import common, portfolio
from strategies import book

MMR = 0.004


def liq_price(entry, side, leverage):
    """Isolated-margin liquidation price at a given leverage (Binance approx)."""
    if leverage <= 0:
        return None
    return entry * (1 - 1 / leverage + MMR) if side > 0 else entry * (1 + 1 / leverage - MMR)


def triggers(symbol, family, bars):
    """Price levels that would flip each strategy, from the latest closed bar."""
    p = book.BOOK[family]
    if family == "trend":
        htf = ind.resample(bars, p["tf"])
        f, s = ind.ema(htf["close"], p["fast"]), ind.ema(htf["close"], p["slow"])
        gap = f.iloc[-1] / s.iloc[-1] - 1
        bull = gap > 0
        return {"ema_fast": f.iloc[-1], "ema_slow": s.iloc[-1], "gap": gap,
                "raw": "LONG" if bull else "SHORT",
                "text": f"{'bullish' if bull else 'bearish'}: EMA{p['fast']} {f.iloc[-1]:,.0f} "
                        f"{'>' if bull else '<'} EMA{p['slow']} {s.iloc[-1]:,.0f} ({gap:+.1%}); "
                        f"flips on the cross -- price holding {'below' if bull else 'above'} "
                        f"~{s.iloc[-1]:,.0f} for a few days closes the gap"}
    if family == "breakout":
        htf = ind.resample(bars, p["tf"])
        hi = htf["high"].iloc[-p["entry_n"]:].max()
        lo = htf["low"].iloc[-p["entry_n"]:].min()
        xhi = htf["high"].iloc[-p["exit_n"]:].max()
        xlo = htf["low"].iloc[-p["exit_n"]:].min()
        return {"long_above": hi, "short_below": lo, "exit_long_below": xlo,
                "raw": None,
                "exit_short_above": xhi,
                "text": f"4h close above {hi:,.0f} = LONG, below {lo:,.0f} = SHORT "
                        f"({p['entry_n'] * 4 // 24}-day channel)"}
    if family == "tsmom":
        d = ind.resample(bars, p["tf"])
        last = d["close"].iloc[-1]
        refs = {n: d["close"].iloc[-1 - n] for n in p["lookbacks"]}
        ups = sum(last > r for r in refs.values())
        need = math.ceil((1 + p["agree"]) / 2 * len(refs) - 1e-9)
        return {"refs": {str(k): v for k, v in refs.items()}, "up_votes": ups,
                "of": len(refs),
                "raw": "LONG" if ups >= need else "SHORT" if len(refs) - ups >= need else "FLAT",
                "text": f"{ups}/{len(refs)} lookbacks up; reference closes " +
                        ", ".join(f"{n}d {v:,.0f}" for n, v in refs.items())}
    return {}


def main(risk=book.DEFAULT_RISK):
    equity, lev, trades, results = portfolio.run_book(risk)
    as_of = equity.index[-1] + pd.Timedelta(hours=1)          # close of the last bar
    out = {"as_of": as_of.isoformat(), "risk": risk, "coins": {}}
    lines = [f"MARRIOT -- signals as of {as_of:%Y-%m-%d %H:%M} UTC "
             f"(risk {risk:.2%} of account per sleeve)", ""]

    for symbol in config.SYMBOLS:
        bars, funding = common.data(symbol)
        price = float(bars["close"].iloc[-1])
        daily = ind.resample(bars, "1D")
        rv = float(np.log(daily["close"]).diff().iloc[-30:].std() * math.sqrt(365))
        f_last = float(funding.iloc[-1]) if len(funding) else float("nan")
        f_3d = float(funding.iloc[-9:].mean()) if len(funding) else float("nan")
        coin = {"price": price, "chg_24h": price / float(bars["close"].iloc[-25]) - 1,
                "chg_7d": price / float(bars["close"].iloc[-169]) - 1,
                "realized_vol_30d": rv, "funding_last": f_last,
                "funding_3d_annualized": f_3d * 3 * 365,
                "funding_source": "estimate" if funding.index[-1] > pd.Timestamp(
                    pd.Timestamp.now(tz="UTC").strftime("%Y-%m-01"), tz="UTC") else "official",
                "sleeves": {}}
        net = 0.0
        for family in book.BOOK:
            r = results[(symbol, family)]
            t = r.trades
            open_t = t[t["reason"] == "open"] if len(t) else t
            trig = triggers(symbol, family, bars)
            sl = {"label": book.LABELS[family], "trigger": trig}
            if len(open_t):
                o = open_t.iloc[-1]
                side = 1 if o["side"] == "LONG" else -1
                stop = float(o["current_stop"])
                dist = abs(price - stop) / price
                sl.update(state=o["side"], entry_time=o["entry_time"].isoformat(),
                          entry_price=float(o["entry_price"]), stop=stop,
                          stop_dist_pct=dist, initial_stop=float(o["initial_stop"]),
                          unrealized_r=float(o["r"]),
                          pnl_pct=side * (price / float(o["entry_price"]) - 1),
                          # a NEW position joining now, sized at this sleeve's risk
                          # (risk of TOTAL account) against the live stop:
                          join_leverage=min(risk / dist, book.SLEEVE_MAX_LEVERAGE / 6) if dist > 0 else 0,
                          stop_beyond_now=(side > 0 and stop >= price) or (side < 0 and stop <= price))
                net += float(r.position.iloc[-1]) / len(portfolio.SLEEVES)
            else:
                last_exit = t.iloc[-1] if len(t) else None
                raw = trig.get("raw")
                waiting = (raw in ("LONG", "SHORT") and last_exit is not None
                           and last_exit["reason"] in ("stop", "LIQUIDATED")
                           and last_exit["side"] == raw)
                if waiting:
                    trig["text"] = (f"stopped out of {raw} {last_exit['exit_time']:%d %b}; waits for a "
                                    f"fresh signal (no re-entry in the same trend). " + trig["text"])
                sl.update(state="FLAT", waiting_rearm=bool(waiting),
                          last_exit=(last_exit["exit_time"].isoformat() if last_exit is not None else None),
                          last_exit_reason=(last_exit["reason"] if last_exit is not None else None))
            coin["sleeves"][family] = sl
        coin["net_leverage"] = net        # signed notional / total account
        n_long = sum(s["state"] == "LONG" for s in coin["sleeves"].values())
        n_short = sum(s["state"] == "SHORT" for s in coin["sleeves"].values())
        coin["bias"] = ("LONG" if n_long > n_short else "SHORT" if n_short > n_long else
                        "MIXED" if n_long else "FLAT")
        coin["agreement"] = f"{max(n_long, n_short)}/3"
        out["coins"][symbol] = coin

        lines.append(f"{symbol}  {price:,.2f}  ({coin['chg_24h']:+.1%} 24h, {coin['chg_7d']:+.1%} 7d)"
                     f"  vol30d {rv:.0%}  funding {f_3d * 1e4:+.2f}bp/8h "
                     f"({coin['funding_3d_annualized']:+.1%}/yr, {coin['funding_source']})")
        lines.append(f"  BOOK: {coin['bias']} ({coin['agreement']} agree)  "
                     f"net exposure {net:+.2f}x of account")
        for family, sl in coin["sleeves"].items():
            if sl["state"] == "FLAT":
                lines.append(f"   - {sl['label']:<31} FLAT    | {sl['trigger']['text']}")
            else:
                lines.append(f"   - {sl['label']:<31} {sl['state']:<5}  since "
                             f"{sl['entry_time'][:16]} @ {sl['entry_price']:,.2f}  "
                             f"stop {sl['stop']:,.2f} ({sl['stop_dist_pct']:.1%} away)  "
                             f"P&L {sl['pnl_pct']:+.1%} ({sl['unrealized_r']:+.1f}R)")
                lines.append(f"     {'':<31}         | {sl['trigger']['text']}")
        lines.append("")

    # recent activity across the book
    closed = trades[trades["reason"] != "open"].sort_values("exit_time")
    recent = []
    for _, t in closed.tail(12).iloc[::-1].iterrows():
        recent.append({"symbol": t["symbol"], "strategy": t["strategy"], "side": t["side"],
                       "entry_time": t["entry_time"].isoformat(), "exit_time": t["exit_time"].isoformat(),
                       "entry_price": float(t["entry_price"]), "exit_price": float(t["exit_price"]),
                       "r": float(t["r"]), "reason": t["reason"],
                       "ret_pct": float(t["side"] == "LONG" and (t["exit_price"] / t["entry_price"] - 1)
                                        or (1 - t["exit_price"] / t["entry_price"]))})
    out["recent_trades"] = recent
    lines.append("Recent closed trades:")
    for t in recent[:8]:
        lines.append(f"  {t['exit_time'][:16]}  {t['symbol']:<8} {t['strategy']:<9} {t['side']:<5} "
                     f"{t['entry_price']:>10,.2f} -> {t['exit_price']:>10,.2f}  {t['r']:+.2f}R  ({t['reason']})")
    d = metrics.daily(equity)
    out["book_30d"] = float(d.iloc[-1] / d.iloc[-31] - 1)
    out["book_ytd"] = float(d.iloc[-1] / d[d.index < f"{d.index[-1].year}-01-01"].iloc[-1] - 1)
    lines += ["", f"Book: {out['book_30d']:+.1%} last 30 days, {out['book_ytd']:+.1%} year to date "
                  f"(backtest of these exact rules, after fees, slippage and funding)."]
    config.REPORTS.mkdir(parents=True, exist_ok=True)
    (config.REPORTS / "signals.json").write_text(json.dumps(out, indent=1, default=float))
    text = "\n".join(lines)
    (config.REPORTS / "signals.txt").write_text(text + "\n")
    print(text)


if __name__ == "__main__":
    main()
