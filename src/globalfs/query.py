"""Read-only query layer over canonical/all.parquet.

Two primitives back the MCP tools:
  * get_financials(company, market, years) — one entity's canonical rows.
  * screen(filters)                         — DSL filter over the whole table.

Filter DSL: {"col__op": value} where op in {gte, lte, gt, lt}; a bare
{"col": value} means equality. NOTE: nothing here filters on the balance
validation column (AssetsEqLiabEquity_cat) or coverage_score by default —
callers pass those explicitly (e.g. {"AssetsEqLiabEquity_cat__lte": 5,
"coverage_score__gte": 0.6}) when they want quality gating.

The query-layer derivations (margins, discrete quarters, FX conversion) are
computed here ON DEMAND and are NEVER stored in canonical — the parquet holds
only as-reported cumulative native-currency values.
"""
from __future__ import annotations

import pandas as pd

from src.globalfs import storage

_OPS = {
    "gte": lambda s, v: s >= v,
    "lte": lambda s, v: s <= v,
    "gt": lambda s, v: s > v,
    "lt": lambda s, v: s < v,
}


def _load() -> pd.DataFrame:
    path = storage.canonical_path()
    if not path.exists():
        raise FileNotFoundError(
            f"no canonical dataset at {path} — run `python -m src.globalfs map` first")
    return storage.read_parquet(path)


def get_financials(company: str, market: str, years=None) -> pd.DataFrame:
    """Canonical rows for one entity (match on entity_id OR name substring).

    An exact entity_id match wins outright; otherwise the name substring must
    resolve to exactly one entity — an ambiguous match raises with the list of
    candidates rather than silently concatenating mixed companies.
    """
    if not str(company).strip():
        raise ValueError("company must be a non-empty entity_id or name substring")
    df = _load()
    df = df[df["market"] == market]
    exact = df[df["entity_id"].astype(str) == str(company)]
    if not exact.empty:
        df = exact
    else:
        df = df[df["entity_name"].str.contains(str(company), case=False, na=False)]
        matches = sorted({(str(i), str(n))
                          for i, n in zip(df["entity_id"], df["entity_name"])})
        if len(matches) > 1:
            listing = "; ".join(f"{i} ({n})" for i, n in matches)
            raise ValueError(
                f"company {company!r} matches multiple entities: {listing} "
                f"— pass an entity_id to disambiguate")
    if years:
        df = df[df["fiscal_year"].isin(list(years))]
    return df.reset_index(drop=True)


def screen(filters: dict) -> pd.DataFrame:
    """Filter the canonical table with the filter DSL. Returns matching rows."""
    df = _load()
    for key, val in filters.items():
        # NOTE: `__` is reserved by the DSL — a hypothetical literal column
        # named `foo__bar` is unreachable for equality (rsplit always parses
        # the suffix as an op).
        if "__" in key:
            col, op = key.rsplit("__", 1)
            if op not in _OPS:
                raise ValueError(
                    f"unknown filter op {op!r} in {key!r}; "
                    f"valid ops: gte, lte, gt, lt")
        else:
            col, op = key, None
        if col not in df.columns:
            raise ValueError(
                f"unknown column {col!r} in filter {key!r}; valid columns are "
                f"the canonical fields (mapping.CANONICAL_FIELDS) plus the "
                f"key/metadata columns of canonical/all.parquet")
        df = df[_OPS[op](df[col], val)] if op else df[df[col] == val]
    return df.reset_index(drop=True)


# ---------------------------------------------------------------------------
# Query-layer derivations (spec: margins, discrete quarters, FX conversion).
# DERIVED here on demand; never stored in canonical.
# ---------------------------------------------------------------------------

# FX treats balance-sheet stocks at the period-END rate and income/cash-flow
# flows at the period-AVERAGE rate. EPS_basic / SharesOutstanding are
# per-share / count quantities and are left untouched by conversion.
_BS_FIELDS = [
    "TotalAssets", "CurrentAssets", "Cash", "Inventories",
    "TotalLiabilities", "CurrentLiabilities", "LongTermDebt",
    "ShortTermDebt", "Equity",
]
_FLOW_FIELDS = [
    "Revenue", "CostOfRevenue", "GrossProfit", "OperatingExpenses",
    "OperatingIncome", "NetIncome", "OCF", "ICF", "FinancingCF",
    "CapEx", "DividendsPaid",
]


def with_margins(df: pd.DataFrame) -> pd.DataFrame:
    """Add GrossMargin / OperatingMargin / NetMargin columns.

    Margins are ratios to Revenue; a zero (or missing) Revenue yields NA
    rather than an inf/blowup.
    """
    out = df.copy()
    rev = out["Revenue"].replace(0, pd.NA).astype("Float64")
    out["GrossMargin"] = (out["GrossProfit"] / rev).astype("Float64")
    out["OperatingMargin"] = (out["OperatingIncome"] / rev).astype("Float64")
    out["NetMargin"] = (out["NetIncome"] / rev).astype("Float64")
    return out


def discrete_quarters(df: pd.DataFrame) -> pd.DataFrame:
    """Derive discrete-quarter FLOW rows from stored cumulative interim rows.

    Stored interim IS/CF rows are cumulative from fiscal-year start; Q4 is
    absorbed into FY (spec). Derivations per (market, entity, fiscal_year,
    consolidated) group, each emitted only when its inputs exist:
        Q1d = Q1cum
        Q2d = HYcum - Q1cum
        Q3d = Q3cum - HYcum
        Q4d = FY    - Q3cum
    Only flow fields are differenced — BS stocks are point-in-time and have no
    discrete-quarter meaning. Returns group keys + `period` (Q1d..Q4d) + flows.
    """
    keys = ["market", "entity_id", "fiscal_year", "consolidated"]
    flow_cols = [c for c in _FLOW_FIELDS if c in df.columns]
    pairs = [("Q1d", "Q1", None), ("Q2d", "HY", "Q1"),
             ("Q3d", "Q3", "HY"), ("Q4d", "FY", "Q3")]
    rows = []
    for key, g in df.groupby(keys):
        # Dedup duplicate period_type rows (amendments/refilings) BEFORE
        # differencing, or Q3d/Q4d could mix values from different filings.
        # Policy: latest filing_date wins (matches mapping.py's canonical
        # dedup; nulls sort lowest); without a filing_date column, keep the
        # last row in frame order. The stable ascending sort makes the dict
        # comprehension's keep-last implement both.
        if "filing_date" in g.columns:
            g = g.sort_values("filing_date", key=lambda s: s.fillna(""),
                              kind="stable")
        by_pt = {r["period_type"]: r for _, r in g.iterrows()}
        for name, hi, lo in pairs:
            if hi not in by_pt or (lo is not None and lo not in by_pt):
                continue
            row = dict(zip(keys, key))
            row["period"] = name
            for c in flow_cols:
                hv = by_pt[hi].get(c)
                lv = by_pt[lo].get(c) if lo is not None else 0.0
                row[c] = (hv - lv) if pd.notna(hv) and pd.notna(lv) else pd.NA
            rows.append(row)
    return pd.DataFrame(rows, columns=keys + ["period"] + flow_cols)


def to_currency(df: pd.DataFrame, target: str,
                rates_path=None) -> pd.DataFrame:
    """Convert native-currency financial columns to `target` via explicit ECB FX.

    BS stocks convert at the period-END rate; IS/CF flows at the
    period-AVERAGE rate over [period_start, period_end]. EPS_basic and
    SharesOutstanding are per-share/count quantities and are left unchanged.
    Each row's source currency is its own `currency` column.
    """
    from src.globalfs import fx
    out = df.copy()
    for i, row in out.iterrows():
        src = row["currency"]
        if pd.isna(src):
            # Unknown source currency: leave the row unconverted (and do NOT
            # stamp it with `target`) rather than failing the whole batch.
            continue
        for c in _BS_FIELDS:
            if c in out.columns and pd.notna(row[c]):
                out.at[i, c] = fx.convert(
                    row[c], src, target, stmt="BS",
                    period_end=row["period_end"], period_start=None,
                    rates_path=rates_path)
        for c in _FLOW_FIELDS:
            if c in out.columns and pd.notna(row[c]):
                out.at[i, c] = fx.convert(
                    row[c], src, target, stmt="IS",
                    period_end=row["period_end"],
                    period_start=row["period_start"], rates_path=rates_path)
        out.at[i, "currency"] = target
    return out
