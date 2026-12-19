"""Paths, instruments and data-source constants. Everything tunable lives here.

The market is Binance USD-M perpetual futures. That choice is deliberate:

* it is the deepest BTC/ETH perp venue, so its prices are the ones every other
  venue arbitrages towards, and fills at the sizes this system trades are
  realistic at the quoted fee + slippage;
* Binance publishes its complete history -- hourly candles and every funding
  payment -- as static files on data.binance.vision, with no API key and no
  rate limit, so the backtest can be rebuilt by anyone from source;
* funding is a real cost (or income) of holding a perp, and backtests that
  ignore it overstate long returns in bull markets by several percent a year.

Trading the signals on another venue (Bybit, OKX, Hyperliquid) is fine: the
prices track to within a few basis points, but funding differs by venue.
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
RAW = DATA / "raw"                    # cache of downloaded archive zips
DB_PATH = DATA / "marriot.sqlite"
REPORTS = DATA / "reports"
DOCS = ROOT / "docs"

SYMBOLS = ("BTCUSDT", "ETHUSDT")
BASE_INTERVAL = "1h"                  # stored resolution; strategies resample up

# First month of the archive we load. Both perps listed in late 2019; the
# first weeks are thin, so history starts with January 2020.
HISTORY_START = "2020-01"

# Static archive: immutable monthly files + daily files for the current month.
VISION = "https://data.binance.vision/data/futures/um"

# Live tail, newest first. The futures API refuses US IP addresses (HTTP 451),
# and GitHub's runners are in the US, so a spot-market mirror that serves the
# US is the fallback. Spot and perp prices differ by the basis (a few bp), which
# is negligible against 4-hour swing signals; the source of each bar is stored.
FAPI = "https://fapi.binance.com"
SPOT_MIRROR = "https://data-api.binance.vision"

USER_AGENT = "marriot-research/1.0 (+public market data; polite single-threaded fetch)"
REQUEST_GAP_SECONDS = 0.25            # pause between archive requests
TIMEOUT_SECONDS = 30
