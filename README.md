# Marriot — a tested BTC/ETH leveraged swing book

Long **and** short swing trades on the BTC and ETH perpetual futures, with
leverage, from a system whose every rule has been backtested on 7 years of
hourly data — after fees, slippage and the **actual funding** each position
would have paid or received — and checked on data the rules were never fitted
to.

It is the same shape as the [Nelson-Siegel](https://github.com/MinimumLizard/Nelson-Siegel)
terminal: a data pipeline (`pipeline/`), the models (`strategies/`, `backtest/`),
research that measures whether a signal actually pays (`research/`), today's
signals (`signals/`), and a self-contained dashboard (`dashboard/` → `docs/index.html`)
kept current by a scheduled GitHub Action.

## What it says right now

`data/reports/signals.txt` is committed after every run (every 4 hours), so the
current state can be read from the repository without running anything. The
dashboard adds the charts, the track record, and a **position sizer**: enter an
account size and the risk you want per position, and it gives notional, quantity,
effective leverage, the exchange leverage setting and the liquidation price for
every open position.

## The book

Three trend strategies × two coins = six sleeves, each on 1/6 of the account,
each risking a fixed slice of the account per trade (default **0.5%**):

| strategy | timeframe | enters | exits |
|---|---|---|---|
| EMA trend | 4h | EMA40 crosses EMA60 | opposite cross, 3-ATR initial stop, 4-ATR chandelier trail |
| Donchian breakout | 4h | close beyond the 120-bar (20-day) high/low | opposite 20-bar channel (as a stop), 2-ATR initial stop |
| Momentum vote | daily | ≥3 of 4 lookbacks (7/14/28/56d) agree | vote fails, 3-ATR initial stop, 6-ATR chandelier trail |

## The evidence (full detail on the dashboard)

Parameters were chosen on **2020–2023 only**; **2024-01-01 → today was never
seen** by the selection.

| | Book, 0.5% risk | BTC buy & hold | ETH buy & hold |
|---|---|---|---|
| 2024 → Dec 2026 (unseen) | **+14.0%/yr, Sharpe 0.90, max DD −12.7%** | +2.1%/yr, DD −67% | −12.8%/yr, DD −74% |
| 2020 → Dec 2026 | +19.6%/yr, Sharpe 1.15, max DD −15.4% | | |
| 2022 (bear) | **+12.3%** | −64% | −68% |
| 2026 to date | **+27.5%** | −46% | −47% |

* **Every family is judged by its whole grid, not its best member.** The median
  config of each trend family is positive out of sample (Sharpe 0.54–0.75), so
  the edge is the family's, not a lucky parameter set's.
* **Walk-forward** (re-pick each year using only prior years): Sharpe 0.67–0.99
  per family, with no hindsight anywhere.
* **Rejected on evidence:** RSI dip-buying / rip-selling (Sharpe −0.7 across
  its whole grid, both coins, every period) and a funding-rate crowding filter
  (no consistent improvement). Re-entering soon after a stop-out was also tested
  and loses to waiting for a fresh signal.
* **Costs:** at 3× the assumed fees + slippage, the Sharpe goes from 1.15 to 0.94.
* **Significance:** on the unseen period, P(true Sharpe > 0) = 95%.

### On leverage — the honest version

Leverage here is an *output*: notional = account × risk ÷ stop distance. More
risk per trade raises return only up to a point (unseen period):

| risk / position | CAGR 2024– | max DD 2024– | 1-in-20 bad-year DD |
|---|---|---|---|
| 0.5% (default) | 14.0% | −12.7% | −17.5% |
| 1.0% | 18.7% | −28.9% | −33.2% |
| 2.0% | **11.1%** | **−62.0%** | −57.0% |

Doubling risk from 1% to 2% *lowered* the return while doubling the drawdown
(volatility drag). Pick the drawdown you can sit through, then read off the risk.

### What it will not do

It is a trend follower with a small average exposure (~0.2× at default risk).
In a straight-up mania it lags badly: +34% and +8% in 2020–21 while the coins did
+300% / +400%. It earns its keep in falls and chop, because it shorts. And
backtests cannot capture exchange failures, outages, worse-than-modelled gaps
or a trader overriding the stops. Not financial advice.

### Acting late is fine

The backtest fills at the next open after a signal. Filling every entry and
exit hours later instead (stops already on the exchange still fire on time):

| act this late | Sharpe 2020– | CAGR 2020– | Sharpe 2024– |
|---|---|---|---|
| next open | 1.15 | 19.6% | 0.90 |
| +4 hours | 1.17 | 19.1% | 0.99 |
| +12 hours | 1.12 | 17.0% | 0.90 |
| +24 hours | 0.98 | 14.0% | 0.78 |

The edge is in multi-day trends, not in timing, so acting when you see the
alert works. What must not lapse is the **stop order on the exchange**.

## Alerts

Every run compares the new signals with the last committed ones and, on an
**entry, exit, flip, or a stop move of ≥0.5% of price**, sends one message like:

```
ENTER LONG — ETH · 4h Donchian breakout (120/20)
  price ~1,570, stop-market at 1,490 (5.0% away)
  size: notional = account × risk ÷ 5.0% (= 0.10x of account at the default risk)
```

Channels (the log and the GitHub issue need no setup):

* **GitHub issue** — comments on an open issue labelled `signal-alerts`, which
  the first alert creates and @-mentions the repository owner on, so GitHub
  notifies you by email and in the GitHub mobile app.
* **ntfy** (phone push, no account) — install the ntfy app (iOS / Android),
  subscribe to your topic, and save the same topic as a repository **secret**
  `NTFY_TOPIC` (Settings → Secrets and variables → Actions → New repository
  secret). Make the topic long and random and keep it out of the repo: anyone
  who knows it can read the alerts. Entries, exits and flips arrive at high
  priority; stop moves arrive silently; tapping one opens the dashboard.
* **Telegram** — create a bot with @BotFather, message it once, then add the
  *secrets* `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID`.
* `data/reports/events.jsonl` — the full alert history; the dashboard lists the latest.

## How the backtest stays honest

`backtest/engine.py` is a bar-by-bar perp simulator on **hourly** bars:

* signals at a bar's close, fills at the **next** open; no bar is read early
  (a test rewrites the future and asserts no past signal changes);
* taker fee 0.05% + slippage 0.02% each side; stops fill at the stop **or the
  open if price gaps through**;
* Binance's real funding history, settled on the position held at each funding time;
* cross-margin liquidation checked on every hour's extreme;
* after a stop-out, no re-entry until the signal re-arms.

`tests/` checks each of these by hand-computed examples (`pytest`, offline).

## Data

Binance USD-M perps from **data.binance.vision** (Binance's public archive: no
key, checksummed files): hourly candles and funding since Jan 2020. The archive
lags about a day, so the newest hours come from Binance's spot market-data mirror
(the futures API refuses US addresses, including GitHub's runners) and are
overwritten by archive bars once published. Funding is published monthly, so the
current month is **estimated** from the published premium index with Binance's
formula — mean error 0.3–0.4bp per settlement against official months — and
replaced when the official file lands. See `docs/DATA_NOTES.md`.

## Commands

```bash
pip install -r requirements.txt
python -m pipeline.update            # first run backfills 2020 → now (~5 min), then incremental
python -m research.sweep             # 840 backtests: grid, out-of-sample, walk-forward (~40 s)
python -m research.portfolio         # the book: stats, risk dial, costs, bootstrap
python -m signals.live               # today's signals → data/reports/signals.{txt,json}
python -m signals.alerts             # diff vs last committed signals, send alerts
python -m dashboard.build            # → docs/index.html (opens from disk)
pytest
```

## Running it automatically

`.github/workflows/update.yml` runs every 4 hours, just after each 4h candle
closes: update data → tests → backtest → signals → alerts → dashboard → deploy
to GitHub Pages, committing `signals.txt` and the alert log when they change.
If a run fails, the dashboard shows a warning banner once its signals are more
than 6 hours old, so a stale page can't pass for a current one. One-time setup:
**Settings → Pages → Source: GitHub Actions**. The run fails loudly if the
newest bar is more than 6 hours old.

## Changing the book

`strategies/book.py` is frozen from the sweep, with its provenance. Re-run the
sweep at most once a year (Actions → Run workflow → "resweep"), and only adopt a
change that wins on the in-sample period *and* holds up on the unseen one.
Changing parameters after a bad month is the overfitting this whole structure exists to prevent.
