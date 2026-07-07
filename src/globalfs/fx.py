"""FX conversion over an ECB daily-reference-rate parquet keyed (currency, date).

Convention: rates are 'units of CURRENCY per 1 EUR' (ECB's native quotation).
To convert an amount in CURRENCY to EUR: amount / rate. To convert EUR->CUR:
amount * rate. Cross rates (e.g. KRW->USD) go via EUR.

Balance-sheet items use the period-END rate; income/cash-flow items use the
period-AVERAGE rate over [period_start, period_end]. Conversion is always
explicit — nothing in the pipeline auto-converts stored native values.
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import pandas as pd

from src.globalfs.storage import fx_path


def _write(df: pd.DataFrame, path: Path) -> Path:  # test/build helper
    path.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(path, index=False)
    _load_cached.cache_clear()  # a rewrite invalidates any memoized frame
    return path


@lru_cache(maxsize=8)
def _load_cached(path_str: str) -> pd.DataFrame:
    return pd.read_parquet(path_str).sort_values("date")


def _load(rates_path: Path | None) -> pd.DataFrame:
    path = rates_path or fx_path()
    return _load_cached(str(Path(path).resolve()))


def period_end_rate(currency: str, date: str, rates_path: Path | None = None) -> float:
    """Latest rate on or before `date` (handles ECB weekend/holiday gaps)."""
    if currency == "EUR":
        return 1.0
    df = _load(rates_path)
    df = df[df["currency"] == currency]
    if df.empty:
        raise KeyError(f"no ECB rates for currency {currency}")
    on_or_before = df[df["date"] <= date]
    if on_or_before.empty:
        raise KeyError(f"no ECB rate for {currency} on or before {date}")
    return float(on_or_before.iloc[-1]["rate"])


def period_average_rate(currency: str, start: str, end: str,
                        rates_path: Path | None = None) -> float:
    """Mean of daily rates within [start, end] inclusive."""
    if currency == "EUR":
        return 1.0
    df = _load(rates_path)
    df = df[(df["currency"] == currency) & (df["date"] >= start) & (df["date"] <= end)]
    if df.empty:
        raise KeyError(f"no ECB rates for {currency} in [{start}, {end}]")
    return float(df["rate"].mean())


def convert(amount: float, from_ccy: str, to_ccy: str, *, stmt: str,
            period_end: str, period_start: str | None,
            rates_path: Path | None = None) -> float:
    """Convert `amount` from_ccy->to_ccy using the item-type-appropriate rate.

    BS -> period-end rate; IS/CF -> period-average over the reporting window.
    """
    if from_ccy == to_ccy:
        return amount
    if stmt == "BS" or period_start is None:
        r_from = period_end_rate(from_ccy, period_end, rates_path)
        r_to = period_end_rate(to_ccy, period_end, rates_path)
    else:
        r_from = period_average_rate(from_ccy, period_start, period_end, rates_path)
        r_to = period_average_rate(to_ccy, period_start, period_end, rates_path)
    eur = amount / r_from            # to EUR
    return eur * r_to                # EUR to target


def build_ecb_parquet(dest: Path | None = None) -> Path:
    """Download the ECB daily reference-rate history and write the FX parquet.

    ECB publishes the full history as a single zipped CSV (eurofxref-hist.zip).
    Columns are Date + one column per currency; we melt to (currency, date, rate).
    VERIFY EARLY: confirm 'KRW' appears in the ECB column set (it does in the
    daily reference rates) and that the resulting parquet has KRW rows spanning
    the target years, else Korea conversions fail. Run:
        python -c "import pandas as pd; d=pd.read_parquet('data/globalfs/fx/ecb_rates.parquet'); print(sorted(d.currency.unique())); print(d[d.currency=='KRW'].date.agg(['min','max']))"
    """
    import io
    import urllib.request
    import zipfile

    url = "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-hist.zip"
    with urllib.request.urlopen(url) as resp:               # noqa: S310 (trusted host)
        z = zipfile.ZipFile(io.BytesIO(resp.read()))
    raw = pd.read_csv(z.open(z.namelist()[0]))
    raw = raw.rename(columns={"Date": "date"})
    value_cols = [c for c in raw.columns if c not in ("date",) and not c.startswith("Unnamed")]
    melted = raw.melt(id_vars="date", value_vars=value_cols,
                      var_name="currency", value_name="rate")
    melted = melted.dropna(subset=["rate"])
    melted["rate"] = pd.to_numeric(melted["rate"], errors="coerce")
    melted = melted.dropna(subset=["rate"])
    out = dest or fx_path()
    melted[["currency", "date", "rate"]].to_parquet(out, index=False)
    return out
