"""Intermediate fact-row schema shared by every market adapter.

A "fact row" is one native XBRL fact in a market-agnostic shape. Adapters emit
FactFrames (pandas DataFrames with exactly FACT_COLUMNS); the mapping layer
consumes them. This module is the single source of truth for the column set,
allowed enum values, and validation. Nothing here imports any adapter or API.
"""
from __future__ import annotations

import re

import pandas as pd

# The 17 intermediate fact fields, in canonical order. Order is part of the
# contract: parquet round-trips and fixture frames rely on it.
FACT_COLUMNS = [
    "market",               # 'kr' | 'jp' | 'eu' | 'us'
    "entity_id",            # market-local id (DART corp_code, EDINET code, LEI, CIK)
    "entity_name",          # human-readable issuer name
    "fiscal_year",          # int; normative full-year-span year (see fiscal_year_for below)
    "period_type",          # one of PERIOD_TYPES
    "period_start",         # ISO date str or None (None for BS instant facts)
    "period_end",           # ISO date str (balance date for BS)
    "stmt",                 # one of STMTS
    "concept",              # NATIVE tag, e.g. 'ifrs-full_Revenue' / 'Revenues'
    "value",                # float, native currency, native sign
    "currency",             # ISO 4217, e.g. 'KRW'
    "consolidated",         # bool: True=consolidated, False=separate/parent
    "accounting_standard",  # 'K-IFRS' | 'J-GAAP' | 'IFRS' | 'US-GAAP'
    "filing_date",          # ISO date str; drives amendment dedup (latest wins)
    "is_amendment",         # bool
    "mapped_via_anchor",    # bool; EU extension-tag-anchored fact (default False)
    "source_filing_id",     # stable per-filing id, e.g. 'us:0000320193-23-000106'
]

PERIOD_TYPES = {"FY", "HY", "Q1", "Q2", "Q3"}  # Q4 absorbed into FY, never emitted
STMTS = {"BS", "IS", "CF"}

# Target dtypes. We keep dates as strings (ISO) to avoid tz/parquet surprises;
# comparisons in this pipeline are lexicographic on ISO dates, which is correct.
_DTYPES = {
    "market": "string",
    "entity_id": "string",
    "entity_name": "string",
    "fiscal_year": "Int64",
    "period_type": "string",
    "period_start": "string",
    "period_end": "string",
    "stmt": "string",
    "concept": "string",
    "value": "float64",
    "currency": "string",
    "consolidated": "boolean",
    "accounting_standard": "string",
    "filing_date": "string",
    "is_amendment": "boolean",
    "mapped_via_anchor": "boolean",
    "source_filing_id": "string",
}


def empty_fact_frame() -> pd.DataFrame:
    """Return a zero-row DataFrame with the full fact schema and dtypes."""
    return pd.DataFrame({c: pd.Series(dtype=_DTYPES[c]) for c in FACT_COLUMNS})


def coerce_fact_frame(df: pd.DataFrame) -> pd.DataFrame:
    """Reorder to FACT_COLUMNS and cast to the target dtypes.

    Missing OPTIONAL columns (mapped_via_anchor) default to False; any other
    missing column is left absent so validate_fact_frame can report it.
    """
    df = df.copy()
    if "mapped_via_anchor" not in df.columns:
        df["mapped_via_anchor"] = False
    present = [c for c in FACT_COLUMNS if c in df.columns]
    df = df[present + [c for c in df.columns if c not in FACT_COLUMNS]]
    for c in present:
        try:
            df[c] = df[c].astype(_DTYPES[c])
        except (TypeError, ValueError):
            # Leave the column raw. This is safe only because
            # validate_fact_frame enforces the contract afterwards (numeric
            # value dtype, ISO date format, enums) and will surface the real
            # problem with a precise error instead of a generic cast failure.
            pass
    return df


_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_ISO_DATE_COLUMNS = ("period_start", "period_end", "filing_date")


def validate_fact_frame(df: pd.DataFrame) -> None:
    """Raise ValueError if df violates the fact-row contract. Returns None.

    Checks: all columns present; value column has a numeric dtype and is not
    entirely null; period_type/stmt enums; period_start/period_end/filing_date
    non-null entries are zero-padded ISO dates (YYYY-MM-DD, so lexicographic
    date comparison downstream is correct); BS-instant rows may have null
    period_start but every row needs period_end.
    """
    missing = [c for c in FACT_COLUMNS if c not in df.columns]
    if missing:
        raise ValueError(f"fact frame missing columns: {missing}")
    if len(df) == 0:
        return
    if not pd.api.types.is_numeric_dtype(df["value"]):
        raise ValueError(
            f"value column is not numeric (dtype={df['value'].dtype})"
        )
    bad_pt = set(df["period_type"].dropna().unique()) - PERIOD_TYPES
    if bad_pt:
        raise ValueError(f"invalid period_type values: {sorted(bad_pt)}")
    bad_stmt = set(df["stmt"].dropna().unique()) - STMTS
    if bad_stmt:
        raise ValueError(f"invalid stmt values: {sorted(bad_stmt)}")
    if df["value"].isna().all():
        raise ValueError("value column is entirely null")
    if df["period_end"].isna().any():
        raise ValueError("period_end must be non-null for every fact row")
    for col in _ISO_DATE_COLUMNS:
        non_null = df[col].dropna()
        bad_dates = non_null[~non_null.astype(str).str.match(_ISO_DATE_RE)]
        if len(bad_dates):
            raise ValueError(
                f"{col} contains non-ISO dates (need YYYY-MM-DD): "
                f"{sorted(bad_dates.unique())[:5]}"
            )
    # period_start may be null ONLY for BS rows (instant facts).
    bad_dur = df[(df["stmt"] != "BS") & (df["period_start"].isna())]
    if len(bad_dur):
        raise ValueError(
            f"{len(bad_dur)} non-BS rows have null period_start (duration required)"
        )


def fiscal_year_for(fy_start: str, fy_end: str) -> int:
    """Normative fiscal_year from the FULL fiscal-year span (spec rule).

    The calendar year containing the majority of [fy_start, fy_end], measured
    in CALENDAR MONTHS (not days). Month counting is what makes the spec's
    "exact 50/50 split" tie-break reachable: a June-30 year-end (Jul..Jun) is
    an exact 6/6 month tie, whereas day counting never ties (Jul-Dec has 184
    days vs 181/182 for Jan-Jun) and would wrongly assign June-30 year-ends
    to the START year. Tie-break: the calendar year of fy_end.

    IMPORTANT: callers must always pass the FULL fiscal-year span, not an
    interim period's span — interim rows (Q1/HY/Q3) inherit their parent
    fiscal year's fiscal_year so cumulative-minus joins group correctly.
    Example: Japan March year-end 2023-04-01..2024-03-31 -> 2023.
    """
    import datetime as _dt

    start = _dt.date.fromisoformat(fy_start)
    end = _dt.date.fromisoformat(fy_end)
    if start.year == end.year:
        return end.year
    # Count the span's calendar months per year (both end months inclusive).
    counts: dict[int, int] = {}
    y, m = start.year, start.month
    while (y, m) <= (end.year, end.month):
        counts[y] = counts.get(y, 0) + 1
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    best = max(counts.values())
    winners = [yr for yr, c in counts.items() if c == best]
    if len(winners) == 1:
        return winners[0]
    return end.year  # exact month tie (June-30 year-ends) -> year of period_end
