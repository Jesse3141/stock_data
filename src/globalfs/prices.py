"""Latest-close equity price feed for the globalfs pipeline.

The globalfs canonical dataset (built from SEC FSDS + KR/JP/EU filings) carries
NO market prices, so PEG / P/E / market-cap screening needs an external feed.
This module pulls the LATEST CLOSE (plus currency + marketCap when yfinance
provides it) via yfinance, caches it to knowledge/prices.parquet, and then
serves that cache fully offline.

Design (fixed by the user):
  * Source: yfinance (free, no API key).
  * Scope: latest close ONLY — one current price per entity. No history.
  * Offline model: `fetch` is an explicit CLI step that WRITES the cache; the
    query/screening path only ever READS the cache and NEVER touches the
    network (mirrors the repo's small_data cloud-dev pattern).

yfinance symbol construction is market-specific. The registry ticker is a bare
local symbol per market, so we bolt on the exchange suffix here:

    us  -> bare ticker                 (AAPL)
    jp  -> '<code>.T'  (Tokyo)         (7203.T)
    kr  -> '<code>.KS' then '<code>.KQ' (KOSPI, fallback KOSDAQ)
    eu  -> UNSUPPORTED: the Euronext/Xetra/etc. suffix (.PA/.DE/.AS/.MI/.MC…)
           is exchange-dependent and the registry ticker does NOT encode the
           exchange, so a reliable symbol cannot be built. EU rows are skipped
           with a logged warning rather than fetched under a guessed suffix.
"""
from __future__ import annotations

import logging
from pathlib import Path

import pandas as pd

from src.globalfs import registry

log = logging.getLogger("globalfs.prices")

_KNOWLEDGE = Path(__file__).resolve().parent.parent.parent / "knowledge"
DEFAULT_PRICES_PATH = _KNOWLEDGE / "prices.parquet"

PRICE_COLUMNS = [
    "global_id", "ticker", "yf_symbol",
    "price", "currency", "market_cap", "as_of_date",
]

# Markets whose exchange suffix is unambiguous from the registry ticker alone.
# EU is deliberately absent — see module docstring.
_SUPPORTED_MARKETS = ("us", "jp", "kr")


def yf_symbols(market: str, ticker: str) -> list[str]:
    """Ordered candidate yfinance symbols for a registry ticker.

    Returns an EMPTY list when no reliable symbol can be built (blank ticker,
    or an EU/unknown market whose exchange suffix is not encoded in the
    ticker). KR returns two candidates (.KS then .KQ) because the registry does
    not distinguish KOSPI from KOSDAQ — callers try them in order.
    """
    market = (market or "").strip().lower()
    t = (ticker or "").strip()
    if not t:
        return []
    if market == "us":
        return [t]
    if market == "jp":
        return [f"{t}.T"]
    if market == "kr":
        return [f"{t}.KS", f"{t}.KQ"]
    # eu + anything unknown: no reliable suffix.
    return []


def _fi_get(fast_info, *keys):
    """Read a value from yfinance fast_info, which may be a dict OR an object
    exposing attributes; try each candidate key/attr and return the first
    non-None hit."""
    for k in keys:
        try:
            v = fast_info[k]
        except (KeyError, TypeError, IndexError):
            v = getattr(fast_info, k, None)
        if v is not None:
            return v
    return None


def _quote(symbol: str) -> dict:
    """Fetch latest close + currency + market cap for one yfinance symbol.

    Raises on no data so the caller can fall through to the next candidate
    symbol (or record the failure). `as_of_date` is taken from the price row's
    OWN date index — never from a wall clock — so the cache is reproducible.
    """
    import yfinance as yf

    tk = yf.Ticker(symbol)
    hist = tk.history(period="5d", auto_adjust=False)
    if hist is None or len(hist) == 0 or "Close" not in getattr(hist, "columns", []):
        raise ValueError(f"no price history for {symbol!r}")
    last_idx = hist.index[-1]
    price = float(hist["Close"].iloc[-1])
    if pd.isna(price):
        raise ValueError(f"latest close is NaN for {symbol!r}")
    as_of_date = (last_idx.date().isoformat()
                  if hasattr(last_idx, "date") else str(last_idx)[:10])
    fast_info = getattr(tk, "fast_info", {}) or {}
    currency = _fi_get(fast_info, "currency")
    market_cap = _fi_get(fast_info, "market_cap", "marketCap")
    return {
        "price": price,
        "currency": str(currency) if currency is not None else None,
        "market_cap": float(market_cap) if market_cap is not None else None,
        "as_of_date": as_of_date,
    }


def fetch_prices(entities: pd.DataFrame, *, quote=None) -> pd.DataFrame:
    """Fetch latest-close prices for registry `entities`, keyed by global_id.

    `entities` is a registry-shaped frame (needs global_id, market, ticker) —
    e.g. registry.load_registry() or a universe slice. Returns a DataFrame with
    PRICE_COLUMNS, one row per successfully fetched entity.

    Per-ticker isolation: a blank/unsupported ticker or a yfinance error is
    logged and SKIPPED — one bad symbol never aborts the batch. `quote` is
    injectable for testing (defaults to the live yfinance path).
    """
    quote = quote or _quote
    rows = []
    for _, e in entities.iterrows():
        gid = e.get("global_id")
        market = e.get("market")
        ticker = e.get("ticker")
        symbols = yf_symbols(market, ticker)
        if not symbols:
            log.warning("skip %s (%s/%s): no yfinance symbol — market unsupported "
                        "or blank ticker (EU exchange suffix not in registry)",
                        gid, market, ticker)
            continue
        got = None
        last_err = None
        for sym in symbols:
            try:
                q = quote(sym)
                got = (sym, q)
                break
            except Exception as exc:  # try next candidate (e.g. .KS -> .KQ)
                last_err = exc
                continue
        if got is None:
            log.warning("skip %s (%s): all symbols %s failed: %s",
                        gid, ticker, symbols, last_err)
            continue
        sym, q = got
        rows.append({
            "global_id": gid,
            "ticker": ticker,
            "yf_symbol": sym,
            "price": q.get("price"),
            "currency": q.get("currency"),
            "market_cap": q.get("market_cap"),
            "as_of_date": q.get("as_of_date"),
        })
    return pd.DataFrame(rows, columns=PRICE_COLUMNS)


def select_entities(market: str | None = None, universe: str | None = None,
                    registry_path: Path | None = None) -> pd.DataFrame:
    """Registry rows to price: a named universe or the whole registry,
    optionally narrowed to one market."""
    if universe:
        reg = registry.load_universe_file(universe, registry_path=registry_path)
    else:
        reg = registry.load_registry(registry_path)
    if market:
        reg = reg[reg["market"] == market]
    return reg.reset_index(drop=True)


def save_prices(df: pd.DataFrame, path: Path | None = None) -> Path:
    """Write the price cache to parquet (default knowledge/prices.parquet)."""
    path = Path(path) if path is not None else DEFAULT_PRICES_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(path, engine="pyarrow", index=False)
    return path


def load_prices(path: Path | None = None) -> pd.DataFrame:
    """Read the price cache. Raises FileNotFoundError if it does not exist."""
    path = Path(path) if path is not None else DEFAULT_PRICES_PATH
    return pd.read_parquet(path, engine="pyarrow")


def get_price(global_id: str, prices_path: Path | None = None) -> dict | None:
    """Cached price record for one global_id, or None on cache-miss/no-cache.

    NEVER fetches — a missing cache file or an id absent from the cache both
    return None so the query path stays fully offline.
    """
    path = Path(prices_path) if prices_path is not None else DEFAULT_PRICES_PATH
    if not path.exists():
        return None
    df = load_prices(path)
    hit = df[df["global_id"].astype(str) == str(global_id)]
    if hit.empty:
        return None
    return hit.iloc[0].to_dict()
