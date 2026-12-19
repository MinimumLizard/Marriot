"""Bar-by-bar perpetual-futures backtester on hourly bars.

What it models, and how -- every choice errs towards the pessimistic side:

Timing
  A strategy's value at hourly bar t is decided at that bar's CLOSE. Orders it
  implies execute at the OPEN of bar t+1. Nothing reads bar t+1 before then.

Fills and costs
  Market orders at the open, worsened by `slippage` (fraction of price) and
  charged the TAKER fee on notional, on entry and on exit. Binance's base tier
  is 0.05% taker; 0.02% slippage per side is conservative for BTC/ETH at retail
  size. Round trip = 0.14% of notional, i.e. 0.42% of equity at 3x.

Stops
  A protective stop is placed at entry -/+ the strategy's stop distance, and
  can only tighten afterwards (trailing). Checked against each hour's
  high/low. If the bar OPENS through the stop (a gap), the fill is the open,
  not the stop -- stops are not guarantees. Hourly checking also resolves the
  "did the stop or the target hit first" ambiguity far better than 4h bars.

Funding
  Settled at each funding timestamp on the position held at that instant:
  longs pay notional x rate, shorts receive it (negative rates reverse it).
  Uses Binance's actual historical rates. An order executed at the same open
  as a settlement is settled before the fill, as on the exchange.

Sizing and leverage
  Fixed-fractional risk: notional = equity x risk / (stop distance / price),
  so a stop-out loses ~`risk` of equity before costs, whatever the asset's
  volatility. Notional is capped at `max_leverage` x equity. Leverage is an
  OUTPUT of the risk budget and stop width, not a dial turned for returns.

Liquidation
  Cross-margin on the sleeve. If equity at the bar's worst price would fall to
  maintenance margin (`mmr` x notional), the position is liquidated at that
  price and the maintenance margin is forfeited (Binance's liquidation fee
  takes roughly that). With stops inside the liquidation price it only fires
  on violent gaps, but it is checked on every bar.

Re-entry
  After a stop-out, the engine stays flat until the strategy's target changes
  (re-arms). Otherwise a still-bullish signal would buy straight back in after
  every stop, which is churn, not a strategy.
"""

from dataclasses import dataclass, field

import numpy as np
import pandas as pd


@dataclass
class Costs:
    taker_fee: float = 0.0005
    slippage: float = 0.0002
    mmr: float = 0.004               # maintenance margin rate, BTC/ETH first tier

    def scaled(self, k: float) -> "Costs":
        return Costs(self.taker_fee * k, self.slippage * k, self.mmr)


@dataclass
class Config:
    equity: float = 10_000.0
    risk: float = 0.01               # fraction of equity lost if the stop is hit
    max_leverage: float = 3.0
    costs: Costs = field(default_factory=Costs)
    # None: after a stop-out, wait for the target to change (re-arm).
    # k:    re-enter the same side after k hours if the target still says so.
    reentry_cooldown: int | None = None
    # Hours between the signal bar's close and the fill. 0 = the next open
    # (the research default). Stops already on the exchange are not delayed.
    delay: int = 0


@dataclass
class Result:
    equity: pd.Series                # hourly, marked at each close
    position: pd.Series              # signed notional / equity at each close (leverage)
    trades: pd.DataFrame
    totals: dict


def prepare_funding(index: pd.DatetimeIndex, funding: pd.Series) -> np.ndarray:
    """Funding rate settling at each hourly bar's OPEN (0 where none settles)."""
    out = np.zeros(len(index))
    if funding is None or funding.empty:
        return out
    pos = index.get_indexer(funding.index.floor("h"))
    ok = pos >= 0
    np.add.at(out, pos[ok], funding.to_numpy()[ok])
    return out


def run(bars: pd.DataFrame, signals: pd.DataFrame, funding: pd.Series | None,
        cfg: Config = Config()) -> Result:
    """`signals` is on the same hourly index as `bars`, with columns:

    target      -1 / 0 / +1, the desired side decided at this bar's close
    stop_dist   price distance of the initial stop for an entry decided here
    trail_long  (optional) stop level a long may tighten to at this close
    trail_short (optional) stop level a short may tighten to at this close
    size        (optional) 0..1 multiplier on the risk budget (conviction)
    """
    idx = bars.index
    o, h, l, c = (bars[k].to_numpy(float) for k in ("open", "high", "low", "close"))
    target = np.nan_to_num(signals["target"].to_numpy(float)).astype(int)
    stop_dist = signals["stop_dist"].to_numpy(float)
    trail_l = signals["trail_long"].to_numpy(float) if "trail_long" in signals else np.full(len(idx), np.nan)
    trail_s = signals["trail_short"].to_numpy(float) if "trail_short" in signals else np.full(len(idx), np.nan)
    size = np.nan_to_num(signals["size"].to_numpy(float), nan=1.0) if "size" in signals else np.ones(len(idx))
    fund = prepare_funding(idx, funding)

    fee, slip, mmr = cfg.costs.taker_fee, cfg.costs.slippage, cfg.costs.mmr
    cash = cfg.equity                  # realized equity
    qty = 0.0                          # signed base-asset quantity
    entry = stop = 0.0
    pending = 0                        # side to hold from the next open
    pending_stop_dist = np.nan
    pending_size = 1.0
    pending_at = 0                     # first bar index the pending order may fill
    blocked = 0                        # side blocked after a stop-out until re-armed
    blocked_at = 0                     # bar index of that stop-out
    trade = None
    trades = []
    equity = np.empty(len(idx))
    lev = np.empty(len(idx))
    tot_fees = tot_funding = 0.0

    def close_position(price, when, reason):
        nonlocal cash, qty, trade, tot_fees
        notional = abs(qty) * price
        f = notional * fee
        pnl = qty * (price - entry)
        cash += pnl - f
        tot_fees += f
        trade.update(exit_time=when, exit_price=price, reason=reason)
        trade["fees"] += f
        trade["pnl"] = pnl - trade["fees"] - trade["funding"]
        trade["r"] = trade["pnl"] / trade["risk_usd"] if trade["risk_usd"] > 0 else np.nan
        trade["return_pct"] = trade["pnl"] / trade["equity_at_entry"]
        trades.append(trade)
        qty, trade = 0.0, None

    for i in range(len(idx)):
        # 1) funding settles on the position carried into this open
        if qty != 0.0 and fund[i] != 0.0:
            pay = qty * o[i] * fund[i]
            cash -= pay
            tot_funding += pay
            trade["funding"] += pay

        # 2) execute the order decided at the previous close
        side = int(np.sign(qty))
        if pending != side and i >= pending_at:
            if side != 0:
                px = o[i] * (1 - slip * side)
                close_position(px, idx[i], "signal")
            if pending != 0 and np.isfinite(pending_stop_dist) and pending_stop_dist > 0:
                px = o[i] * (1 + slip * pending)
                eq = cash
                notional = eq * cfg.risk * pending_size / (pending_stop_dist / px)
                notional = min(notional, eq * cfg.max_leverage)
                if notional > 0 and eq > 0:
                    qty = pending * notional / px
                    entry = px
                    stop = px - pending * pending_stop_dist
                    f = notional * fee
                    cash -= f
                    tot_fees += f
                    trade = dict(side="LONG" if pending > 0 else "SHORT", entry_time=idx[i],
                                 entry_price=px, initial_stop=stop, qty=abs(qty),
                                 notional=notional, leverage=notional / eq,
                                 equity_at_entry=eq, risk_usd=abs(qty) * pending_stop_dist,
                                 fees=f, funding=0.0)

        # 3) intrabar: liquidation, then stop
        if qty != 0.0:
            q = abs(qty)
            if qty > 0:
                liq = (q * entry - cash) / (q * (1 - mmr))
                if l[i] <= liq:
                    px = min(o[i], liq)
                    close_position(px, idx[i], "LIQUIDATED")
                    cash -= q * px * mmr
                    blocked, blocked_at = 1, i
                elif l[i] <= stop:
                    px = min(o[i], stop) * (1 - slip)
                    close_position(px, idx[i], "stop")
                    blocked, blocked_at = 1, i
            else:
                liq = (cash + q * entry) / (q * (1 + mmr))
                if h[i] >= liq:
                    px = max(o[i], liq)
                    close_position(px, idx[i], "LIQUIDATED")
                    cash -= q * px * mmr
                    blocked, blocked_at = -1, i
                elif h[i] >= stop:
                    px = max(o[i], stop) * (1 + slip)
                    close_position(px, idx[i], "stop")
                    blocked, blocked_at = -1, i
            cash = max(cash, 0.0)

        # 4) close: mark, trail the stop, decide the next order
        unreal = qty * (c[i] - entry)
        equity[i] = cash + unreal
        lev[i] = qty * c[i] / equity[i] if equity[i] > 0 else 0.0
        if qty > 0 and np.isfinite(trail_l[i]):
            stop = max(stop, trail_l[i])
        elif qty < 0 and np.isfinite(trail_s[i]):
            stop = min(stop, trail_s[i])

        t = target[i]
        if blocked and (t != blocked or (cfg.reentry_cooldown is not None
                                         and i - blocked_at >= cfg.reentry_cooldown)):
            blocked = 0
        desired = 0 if (t == blocked and t != 0) else t
        side = int(np.sign(qty))
        if desired != side:
            if pending != desired:     # a new decision starts the delay clock
                pending_at = i + 1 + cfg.delay
            pending = desired
            pending_stop_dist = stop_dist[i]
            pending_size = size[i]
        else:
            pending = side
        if equity[i] <= 0:
            equity[i:] = 0.0
            lev[i:] = 0.0
            break

    if qty != 0.0:                     # mark open trade at the last close
        trade_open = dict(trade)
        trade_open.update(exit_time=pd.NaT, exit_price=c[-1], reason="open",
                          pnl=qty * (c[-1] - entry) - trade["fees"] - trade["funding"])
        trade_open["r"] = trade_open["pnl"] / trade["risk_usd"]
        trade_open["return_pct"] = trade_open["pnl"] / trade["equity_at_entry"]
        trade_open["current_stop"] = stop
        trades.append(trade_open)

    trades_df = pd.DataFrame(trades)
    return Result(
        equity=pd.Series(equity, index=idx, name="equity"),
        position=pd.Series(lev, index=idx, name="leverage"),
        trades=trades_df,
        totals={"fees": tot_fees, "funding": tot_funding, "final": float(equity[-1]),
                "start": cfg.equity},
    )
