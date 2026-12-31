# Binance USD-M perpetuals: daily candles and funding (public archive)

Pulled 2026-12-31 from data.binance.vision (Binance's public archive: no key, no
account). Every zip was verified against Binance's published sha256 checksum.

* `daily/<SYM>.csv`: date (UTC), open, high, low, close, volume, quote_volume. Monthly
  1d files to 2026-11, daily 1d files for 2026-12. Today's unfinished candle (2026-12-31)
  is left out, so every series ends no later than 2026-12-30.
* `funding/<SYM>.csv`: time (ms epoch UTC; Binance's calc_time lands a few ms after the
  settlement and is rounded to the minute), funding_rate (positive = longs pay shorts).
* `MANIFEST.csv`: symbol, days, funding_events, first, last.

## Read before using

1. **Funding stops at 2026-11-30.** Binance publishes funding monthly; December's file
   appears in early January. The live endpoint (fapi.binance.com) refuses this
   environment's region (HTTP 451), so December funding could not be fetched. It is
   absent, not zero.
2. **Zombie candles after delisting.** The archive keeps printing flat, zero-volume
   candles after a contract stops trading (column "flat days after" below). They are left
   exactly as published, but they are not tradeable prices: a survivorship-aware backtest
   should treat the last real trading day as the delisting date and exit there.
3. **Archive gaps.** 11 symbols lack 2022-02-26..28 and 2022-04-01..02 in Binance's 1d
   files (SOL, XRP, LTC, TRX, FIL, XLM, NEAR, LUNA, SAND, MANA, FTM). Not filled.
4. **Funding interval varies.** Some contracts settle every 4h for long stretches
   (e.g. XTZ, TIA, WIF), so events per day is not always 3. Sum rates over a period
   instead of multiplying an average by 3.
5. MATICUSDT ends when it migrated to POLUSDT (Sep 2024); LUNAUSDT is the original Terra
   contract, ending at the May 2022 collapse.

## Per symbol

| symbol | last real trading day | flat days after | last funding |
|---|---|---|---|
| BTCUSDT | 2026-12-30 | 0 | 2026-11-30 |
| ETHUSDT | 2026-12-30 | 0 | 2026-11-30 |
| BNBUSDT | 2026-12-30 | 0 | 2026-11-30 |
| SOLUSDT | 2026-12-30 | 0 | 2026-11-30 |
| XRPUSDT | 2026-12-30 | 0 | 2026-11-30 |
| DOGEUSDT | 2026-12-30 | 0 | 2026-11-30 |
| ADAUSDT | 2026-12-30 | 0 | 2026-11-30 |
| AVAXUSDT | 2026-12-30 | 0 | 2026-11-30 |
| LINKUSDT | 2026-12-30 | 0 | 2026-11-30 |
| DOTUSDT | 2026-12-30 | 0 | 2026-11-30 |
| LTCUSDT | 2026-12-30 | 0 | 2026-11-30 |
| BCHUSDT | 2026-12-30 | 0 | 2026-11-30 |
| TRXUSDT | 2026-12-30 | 0 | 2026-11-30 |
| MATICUSDT | 2024-09-04 | 7 | 2026-11-30 |
| POLUSDT | 2026-12-30 | 0 | 2026-11-30 |
| UNIUSDT | 2026-12-30 | 0 | 2026-11-30 |
| ATOMUSDT | 2026-12-30 | 0 | 2026-11-30 |
| ETCUSDT | 2026-12-30 | 0 | 2026-11-30 |
| FILUSDT | 2026-12-30 | 0 | 2026-11-30 |
| XLMUSDT | 2026-12-30 | 0 | 2026-11-30 |
| EOSUSDT | 2025-05-21 | 0 | 2026-11-30 |
| NEARUSDT | 2026-12-30 | 0 | 2026-11-30 |
| APTUSDT | 2026-12-30 | 0 | 2026-11-30 |
| ARBUSDT | 2026-12-30 | 0 | 2026-11-30 |
| OPUSDT | 2026-12-30 | 0 | 2026-11-30 |
| SUIUSDT | 2026-12-30 | 0 | 2026-11-30 |
| AAVEUSDT | 2026-12-30 | 0 | 2026-11-30 |
| 1000SHIBUSDT | 2026-12-30 | 0 | 2026-11-30 |
| 1000PEPEUSDT | 2026-12-30 | 0 | 2026-11-30 |
| WIFUSDT | 2026-12-30 | 0 | 2026-11-30 |
| TONUSDT | 2026-06-23 | 190 | 2026-06-23 |
| INJUSDT | 2026-12-30 | 0 | 2026-11-30 |
| SEIUSDT | 2026-12-30 | 0 | 2026-11-30 |
| TIAUSDT | 2026-12-30 | 0 | 2026-11-30 |
| HYPEUSDT | 2026-12-30 | 0 | 2026-11-30 |
| LUNAUSDT | 2022-05-12 | 1 | 2022-05-13 |
| FTTUSDT | 2022-11-14 | 1507 | 2025-06-19 |
| SRMUSDT | 2022-11-15 | 560 | 2024-07-19 |
| XTZUSDT | 2026-12-30 | 0 | 2026-11-30 |
| ALGOUSDT | 2026-12-30 | 0 | 2026-11-30 |
| SANDUSDT | 2026-12-30 | 0 | 2026-11-30 |
| MANAUSDT | 2026-12-30 | 0 | 2026-11-30 |
| AXSUSDT | 2026-12-30 | 0 | 2026-11-30 |
| FTMUSDT | 2025-01-06 | 723 | 2025-06-19 |
