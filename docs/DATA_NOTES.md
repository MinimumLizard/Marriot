# Data notes

## Sources

| data | where | resolution | lag |
|---|---|---|---|
| perp candles | `data.binance.vision/data/futures/um/{monthly,daily}/klines/{SYM}/1h/` | 1h | daily file appears early next day UTC |
| funding (official) | `.../monthly/fundingRate/{SYM}/` | every settlement (8h) | monthly file appears a few days into next month |
| premium index | `.../daily/premiumIndexKlines/{SYM}/1h/` | 1h | daily |
| live candles | `fapi.binance.com` (perp), else `data-api.binance.vision` (spot) | 1h, closed only | minutes |

The futures REST API answers **HTTP 451** to US addresses, including GitHub's
Actions runners, so in practice the live tail comes from the spot mirror. Spot vs
perp differ by the basis (a few bp); `bars.source` records which served each bar,
and the archive replaces them (source ranking in `pipeline/store.py`).

## Quirks handled

* Kline CSVs before ~2022 have no header row; later ones do.
* Some 2025+ archives use microsecond timestamps; anything above 1e14 is treated as µs.
* Funding `calc_time` lands a few ms after the hour; it is rounded to the minute.
* Monthly zips are verified against their `.CHECKSUM` (sha256) before loading.
* A file that fails to parse is recorded in `files` with `status='failed'` and never stops a run.

## Funding estimate for the unpublished month

Binance: `F = P + clamp(0.01% − P, −0.05%, +0.05%)`, with P the average premium
index over the 8h interval. Estimated from hourly premium-index closes (a simple
mean; Binance time-weights its own samples). Checked against November 2026,
where both exist:

| | settlements | official mean | estimate mean | mean abs error | p95 abs error |
|---|---|---|---|---|---|
| BTCUSDT | 90 | 0.55bp | 0.53bp | 0.32bp | 0.95bp |
| ETHUSDT | 90 | 0.31bp | 0.23bp | 0.43bp | 1.24bp |

Funding is a cost line here, not a signal, and the bias is under 0.1bp per
settlement, so this is good enough. Estimates are stored with `source='estimate'`
and overwritten by the official file.

## History

Both perps from 2020-01-01 00:00 UTC: 61,056 hourly bars each through
2026-12-18, with no gaps over a day. Exchange outages (a few hours, rare) are
filled as flat bars in research so the hourly grid is regular.
