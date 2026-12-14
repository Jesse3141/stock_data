"""Peter Lynch archetype screening (fast growers / stalwarts / cyclicals).

Pure functions over DataFrames: `compute_metrics` turns canonical-shaped FY
rows into one row of Lynch metrics per (market, entity_id), and the three
archetype screens filter+annotate that metrics frame. No file or network I/O
happens in this module except `load_metrics`, which is a thin convenience
wrapper around the real canonical parquet + price cache.

Ratios computed here are NATIVE-FILING-CURRENCY (growth/margin/debt ratios
are currency-free; price-derived ratios like P/E require the yfinance quote's
currency to match the filing currency — see `currency_mismatch` below). For
cross-market SIZE comparisons, use query.screen(..., currency="USD") instead —
this module never converts currencies.

Reminder from mapping.py: CapEx and DividendsPaid are stored NEGATIVE
(outflows); NetIncome is including-NCI, NetIncomeAttributableToParent holds
the parent-only figure where reported.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

_METRICS_BASE_COLUMNS = [
    "entity_id", "entity_name", "market", "currency", "latest_fy", "n_years",
    "eps_cagr", "ni_cagr", "revenue_cagr", "growth",
    "gross_margin", "operating_margin", "net_margin",
    "net_cash_per_share", "debt_to_equity", "interest_coverage",
    "inventory_yoy", "revenue_yoy", "inventory_outpace",
    "dividend_years", "dividends_latest",
]
_METRICS_PRICE_COLUMNS = [
    "yf_price", "yf_currency", "yf_market_cap", "yf_as_of",
    "currency_mismatch", "pe", "dividend_yield", "peg", "div_adj_peg",
    "price_below_net_cash",
]


def _col(g: pd.DataFrame, name: str) -> pd.Series:
    """Column access that degrades to all-NaN when `name` is absent, so a
    synthetic test frame (or a future canonical schema missing a field) never
    raises a bare KeyError."""
    return g[name] if name in g.columns else pd.Series(np.nan, index=g.index)


def _cagr_from_pairs(pairs) -> float:
    """CAGR between the earliest and latest NON-NULL (year, value) observation.

    Needs >= 2 non-null observations spanning >= 1 year and strictly
    positive base AND latest values; anything else (a single non-null year,
    a zero/negative endpoint, a zero year span) returns NaN rather than
    dividing by zero or taking a fractional root of a negative ratio
    (which yields a complex number in Python).
    """
    obs = sorted((y, v) for y, v in pairs if pd.notna(v))
    if len(obs) < 2:
        return np.nan
    (y0, v0), (y1, v1) = obs[0], obs[-1]
    span = y1 - y0
    if span <= 0 or pd.isna(v0) or v0 <= 0 or pd.isna(v1) or v1 <= 0:
        return np.nan
    return (v1 / v0) ** (1.0 / span) - 1.0


def _ratio(num, den, *, guard: str = "positive") -> float:
    """num/den, NaN-safe against a missing/degenerate denominator (or numerator).

    guard='positive' (default): den <= 0 or NaN -> NaN — for denominators that
    must be strictly positive to be meaningful (Revenue-free margins excepted;
    see below). guard='nonzero': only den == 0 or NaN -> NaN — for
    denominators the mapping layer expects >= 0 but where a sign violation
    should not silently mask an otherwise-computable ratio (Revenue,
    SharesOutstanding, InterestExpense per the spec's literal "0/NaN" wording).
    """
    if pd.isna(den) or pd.isna(num):
        return np.nan
    if guard == "positive" and den <= 0:
        return np.nan
    if guard == "nonzero" and den == 0:
        return np.nan
    return num / den


def compute_metrics(fin_df: pd.DataFrame, prices_df: pd.DataFrame | None = None) -> pd.DataFrame:
    """One row of Lynch screening metrics per (market, entity_id).

    `fin_df` is canonical-shaped: many entities, FY rows (filtered to
    `period_type == "FY"` defensively when that column is present — interim
    rows are cumulative YTD and would corrupt YoY/CAGR math). Output columns:

      entity_id, entity_name, market, currency (latest FY filing currency),
      latest_fy, n_years (count of FY rows)

      eps_cagr / ni_cagr / revenue_cagr (CAGR over each field's own available
      non-null span; NaN below 2 observations or a non-positive base) —
      ni_cagr uses NetIncomeAttributableToParent where non-null else
      NetIncome per row. growth = eps_cagr if notna else ni_cagr.

      gross_margin / operating_margin / net_margin (latest FY, ratio to
      Revenue; Revenue 0/NaN -> NaN)
      net_cash_per_share = (Cash - LongTermDebt) / SharesOutstanding
      debt_to_equity = (LongTermDebt + ShortTermDebt) / Equity (a present
      component's missing sibling counts as 0; Equity <= 0/NaN -> NaN)
      interest_coverage = OperatingIncome / InterestExpense

      inventory_yoy / revenue_yoy (latest FY vs the FY immediately before it;
      NaN below 2 years) and inventory_outpace = inventory_yoy - revenue_yoy

      dividend_years (count of FY rows with DividendsPaid < 0 — remember
      DividendsPaid is stored NEGATIVE) and dividends_latest (positive
      outflow amount, -DividendsPaid of the latest FY)

    When `prices_df` is given (a prices.PRICE_COLUMNS-shaped frame), also
    joins on global_id (registry.make_global_id) and adds: yf_price,
    yf_currency, yf_market_cap, yf_as_of, currency_mismatch, pe,
    dividend_yield, peg, div_adj_peg, price_below_net_cash. When True,
    currency_mismatch nulls every price-ratio (pe/peg/div_adj_peg/
    dividend_yield -> NaN, price_below_net_cash -> False) since a mixed
    filing/quote currency makes those ratios meaningless; native-currency
    ratios (margins/debt/CAGR) are unaffected.
    """
    df = fin_df
    if "period_type" in df.columns:
        df = df[df["period_type"] == "FY"]
    df = df.reset_index(drop=True)

    price_cols = ["_ni_for_pe"] if prices_df is not None else []
    if df.empty:
        cols = _METRICS_BASE_COLUMNS + (_METRICS_PRICE_COLUMNS if prices_df is not None else [])
        return pd.DataFrame(columns=cols)

    rows = []
    for (market, entity_id), g in df.groupby(["market", "entity_id"], sort=False):
        g = g.drop_duplicates(subset="fiscal_year", keep="last").sort_values("fiscal_year")
        years = g["fiscal_year"].tolist()
        n_years = len(g)
        latest = g.iloc[-1]
        prior = g.iloc[-2] if n_years >= 2 else None

        ni_parent_col = _col(g, "NetIncomeAttributableToParent")
        ni_col = _col(g, "NetIncome")
        ni_series = ni_parent_col.where(ni_parent_col.notna(), ni_col)

        eps_cagr = _cagr_from_pairs(zip(years, _col(g, "EPS_basic")))
        ni_cagr = _cagr_from_pairs(zip(years, ni_series))
        revenue_cagr = _cagr_from_pairs(zip(years, _col(g, "Revenue")))
        growth = eps_cagr if pd.notna(eps_cagr) else ni_cagr

        revenue_latest = latest.get("Revenue")
        gross_margin = _ratio(latest.get("GrossProfit"), revenue_latest, guard="nonzero")
        operating_margin = _ratio(latest.get("OperatingIncome"), revenue_latest, guard="nonzero")
        net_margin = _ratio(latest.get("NetIncome"), revenue_latest, guard="nonzero")

        cash = latest.get("Cash")
        ltd = latest.get("LongTermDebt")
        shares = latest.get("SharesOutstanding")
        if pd.notna(cash) and pd.notna(ltd):
            net_cash_per_share = _ratio(cash - ltd, shares, guard="nonzero")
        else:
            net_cash_per_share = np.nan

        std = latest.get("ShortTermDebt")
        equity = latest.get("Equity")
        if pd.isna(ltd) and pd.isna(std):
            debt_sum = np.nan
        else:
            debt_sum = (ltd if pd.notna(ltd) else 0.0) + (std if pd.notna(std) else 0.0)
        debt_to_equity = _ratio(debt_sum, equity, guard="positive")

        interest_coverage = _ratio(latest.get("OperatingIncome"), latest.get("InterestExpense"),
                                    guard="nonzero")

        if prior is not None:
            inv_latest, inv_prior = latest.get("Inventories"), prior.get("Inventories")
            inventory_yoy = (_ratio(inv_latest - inv_prior, inv_prior, guard="positive")
                              if pd.notna(inv_latest) and pd.notna(inv_prior) else np.nan)
            rev_latest, rev_prior = revenue_latest, prior.get("Revenue")
            revenue_yoy = (_ratio(rev_latest - rev_prior, rev_prior, guard="positive")
                           if pd.notna(rev_latest) and pd.notna(rev_prior) else np.nan)
        else:
            inventory_yoy = np.nan
            revenue_yoy = np.nan
        inventory_outpace = (inventory_yoy - revenue_yoy
                              if pd.notna(inventory_yoy) and pd.notna(revenue_yoy) else np.nan)

        dividends_paid_col = _col(g, "DividendsPaid")
        dividend_years = int((dividends_paid_col < 0).sum())
        dp_latest = latest.get("DividendsPaid")
        dividends_latest = -dp_latest if pd.notna(dp_latest) else np.nan

        row = {
            "entity_id": entity_id, "entity_name": latest.get("entity_name"),
            "market": market, "currency": latest.get("currency"),
            "latest_fy": latest.get("fiscal_year"), "n_years": n_years,
            "eps_cagr": eps_cagr, "ni_cagr": ni_cagr, "revenue_cagr": revenue_cagr,
            "growth": growth,
            "gross_margin": gross_margin, "operating_margin": operating_margin,
            "net_margin": net_margin,
            "net_cash_per_share": net_cash_per_share, "debt_to_equity": debt_to_equity,
            "interest_coverage": interest_coverage,
            "inventory_yoy": inventory_yoy, "revenue_yoy": revenue_yoy,
            "inventory_outpace": inventory_outpace,
            "dividend_years": dividend_years, "dividends_latest": dividends_latest,
        }
        if prices_df is not None:
            ni_parent_latest = latest.get("NetIncomeAttributableToParent")
            row["_ni_for_pe"] = (ni_parent_latest if pd.notna(ni_parent_latest)
                                  else latest.get("NetIncome"))
        rows.append(row)

    m = pd.DataFrame(rows, columns=_METRICS_BASE_COLUMNS + price_cols)
    if prices_df is not None:
        m = _attach_price_metrics(m, prices_df)
    return m.reset_index(drop=True)


def _attach_price_metrics(m: pd.DataFrame, prices_df: pd.DataFrame) -> pd.DataFrame:
    from src.globalfs import registry

    out = m.copy()
    out["global_id"] = [registry.make_global_id(mk, eid)
                         for mk, eid in zip(out["market"], out["entity_id"])]
    px = prices_df.reindex(columns=["global_id", "price", "currency", "market_cap", "as_of_date"])
    px = px.rename(columns={
        "price": "yf_price", "currency": "yf_currency",
        "market_cap": "yf_market_cap", "as_of_date": "yf_as_of",
    })
    out = out.merge(px, on="global_id", how="left").drop(columns=["global_id"])

    fcur = out["currency"].astype(str).str.upper()
    pcur = out["yf_currency"].astype(str).str.upper()
    out["currency_mismatch"] = (out["yf_currency"].notna() & out["currency"].notna()
                                 & (fcur != pcur))

    earnings = out["_ni_for_pe"]
    out["pe"] = [_ratio(mc, e, guard="positive")
                 for mc, e in zip(out["yf_market_cap"], earnings)]
    out["dividend_yield"] = [_ratio(dl, mc, guard="positive")
                              for dl, mc in zip(out["dividends_latest"], out["yf_market_cap"])]
    out["peg"] = [_ratio(pe, g * 100 if pd.notna(g) else np.nan, guard="positive")
                  for pe, g in zip(out["pe"], out["growth"])]
    out["div_adj_peg"] = [
        _ratio(pe, (g + dy) * 100 if pd.notna(g) and pd.notna(dy) else np.nan, guard="positive")
        for pe, g, dy in zip(out["pe"], out["growth"], out["dividend_yield"])
    ]
    out["price_below_net_cash"] = [
        bool(p < ncps) if pd.notna(p) and pd.notna(ncps) else False
        for p, ncps in zip(out["yf_price"], out["net_cash_per_share"])
    ]

    mism = out["currency_mismatch"]
    for c in ["pe", "peg", "div_adj_peg", "dividend_yield"]:
        out.loc[mism, c] = np.nan
    out.loc[mism, "price_below_net_cash"] = False

    return out.drop(columns=["_ni_for_pe"])


def _flags(out: pd.DataFrame, no_pe: pd.Series | None = None) -> pd.Series:
    """Per-row ';'-joined flag tokens shared by every archetype screen.

    no_pe: caller-supplied mask for the archetype's own "no usable PE/PEG"
    condition (fast_growers keys off peg, stalwarts off div_adj_peg, cyclicals
    off pe). currency_mismatch / few_years are derived straight from the
    metrics frame when those columns are present.
    """
    def tokens_for(i):
        toks = []
        if no_pe is not None and bool(no_pe.get(i, False)):
            toks.append("no_pe")
        if "currency_mismatch" in out.columns and bool(out.at[i, "currency_mismatch"]):
            toks.append("currency_mismatch")
        if "n_years" in out.columns and pd.notna(out.at[i, "n_years"]) and out.at[i, "n_years"] < 3:
            toks.append("few_years")
        return ";".join(toks)

    return pd.Series([tokens_for(i) for i in out.index], index=out.index, dtype=object)


def fast_growers(m: pd.DataFrame, *, min_growth: float = 0.15, max_growth: float = 0.35,
                  max_peg: float = 1.2, max_debt_to_equity: float = 0.5) -> pd.DataFrame:
    """Lynch 'fast grower' screen: rapid, sustainably-financed earnings growth.

    Lynch's own sweet spot is ~20-25% sustained growth; above ~35% tends to be
    a hot-industry fad that cannot compound for long, hence the default band
    caps growth rather than just flooring it. PEG <= 1 is Lynch's classic
    "fairly priced growth" bar; the default here (1.2) is a touch looser.
    Rows with no usable PEG (no price cache, non-positive earnings/growth, or
    a filing/quote currency mismatch) are KEPT — a fast grower is still a fast
    grower without price data — but flagged "no_pe". Sorted by PEG (NaN last);
    falls back to growth descending when no price data was attached at all.
    """
    out = m.copy()
    has_peg = "peg" in out.columns

    growth_ok = out["growth"].notna() & out["growth"].between(min_growth, max_growth)
    debt_ok = out["debt_to_equity"].notna() & (out["debt_to_equity"] <= max_debt_to_equity)
    if has_peg:
        no_pe = out["peg"].isna()
        peg_ok = no_pe | (out["peg"] <= max_peg)
    else:
        no_pe = pd.Series(True, index=out.index)
        peg_ok = pd.Series(True, index=out.index)

    out = out[growth_ok & debt_ok & peg_ok].copy()
    out["flags"] = _flags(out, no_pe=no_pe.loc[out.index])
    out = (out.sort_values("peg", na_position="last") if has_peg
           else out.sort_values("growth", ascending=False))
    return out.reset_index(drop=True)


def stalwarts(m: pd.DataFrame, *, min_growth: float = 0.05, max_growth: float = 0.15,
              min_dividend_years: int = 1, max_div_adj_peg: float = 1.5) -> pd.DataFrame:
    """Lynch 'stalwart' screen: moderate, reliable growers with a dividend record.

    Judged on the dividend-adjusted PEG (pe / ((growth + dividend_yield)*100))
    rather than plain PEG, since a stalwart's total shareholder return leans
    on its dividend as much as its (modest) growth. Same NaN-keep+"no_pe"-flag
    convention as fast_growers, keyed off div_adj_peg. Sorted by div_adj_peg
    (NaN last); falls back to dividend_years descending with no price data.
    """
    out = m.copy()
    has_dap = "div_adj_peg" in out.columns

    growth_ok = out["growth"].notna() & out["growth"].between(min_growth, max_growth)
    div_ok = out["dividend_years"].notna() & (out["dividend_years"] >= min_dividend_years)
    if has_dap:
        no_pe = out["div_adj_peg"].isna()
        dap_ok = no_pe | (out["div_adj_peg"] <= max_div_adj_peg)
    else:
        no_pe = pd.Series(True, index=out.index)
        dap_ok = pd.Series(True, index=out.index)

    out = out[growth_ok & div_ok & dap_ok].copy()
    out["flags"] = _flags(out, no_pe=no_pe.loc[out.index])
    out = (out.sort_values("div_adj_peg", na_position="last") if has_dap
           else out.sort_values("dividend_years", ascending=False))
    return out.reset_index(drop=True)


def cyclicals(m: pd.DataFrame, *, max_debt_to_equity: float = 1.0) -> pd.DataFrame:
    """Lynch 'cyclical' annotator — NOT a buy/sell filter, a state annotator.

    Returns EVERY row (pre-filter by sector yourself if you want just one
    cyclical industry) with three added columns:
      inventory_signal: "building" (inventory_outpace > 0.05 — inventory
        growing faster than sales, Lynch's cyclical sell-signal), "depleting"
        (< -0.05), else "stable" (includes unknown/NaN — no signal without
        2 years of data).
      survives_downturn: debt_to_equity <= max_debt_to_equity (NaN -> False;
        a cyclical with unknown leverage should not be assumed safe).
      pe_note: Lynch's INVERTED cyclical P/E logic — "low_pe_peak_risk"
        (pe < 8: earnings are likely at a cyclical peak about to roll over)
        or "high_pe_trough_opportunity" (pe > 25: earnings are likely
        depressed near a trough), else "".
    Sorted by inventory_outpace descending (NaN last, i.e. the "most building"
    inventory situations first).
    """
    out = m.copy()

    out["inventory_signal"] = np.select(
        [out["inventory_outpace"] > 0.05, out["inventory_outpace"] < -0.05],
        ["building", "depleting"], default="stable")
    out["survives_downturn"] = (out["debt_to_equity"].notna()
                                 & (out["debt_to_equity"] <= max_debt_to_equity))

    has_pe = "pe" in out.columns
    if has_pe:
        out["pe_note"] = np.select(
            [out["pe"] < 8, out["pe"] > 25],
            ["low_pe_peak_risk", "high_pe_trough_opportunity"], default="")
        no_pe = out["pe"].isna()
    else:
        out["pe_note"] = ""
        no_pe = pd.Series(True, index=out.index)

    out["flags"] = _flags(out, no_pe=no_pe)
    out = out.sort_values("inventory_outpace", ascending=False, na_position="last")
    return out.reset_index(drop=True)


def load_metrics(market: str | None = None, prices_path=None) -> pd.DataFrame:
    """Read canonical/all.parquet (+ the price cache if present) and return
    compute_metrics() output, optionally narrowed to one market.

    Ratios are computed in NATIVE FILING CURRENCY — growth/margin/debt ratios
    are currency-free and comparable across markets as-is, but price-derived
    ratios (pe/peg/div_adj_peg/dividend_yield) only make sense when the
    filing currency and the yfinance quote currency agree (see
    compute_metrics' currency_mismatch guard). For cross-market SIZE
    comparisons (e.g. ranking by TotalAssets across markets), use
    query.screen(..., currency="USD") instead — this loader never converts.

    Price cache is read OFFLINE-ONLY: an absent knowledge/prices.parquet
    cache is not an error — metrics come back without the price-derived
    columns. NEVER fetches over the network; run `python -m src.globalfs
    prices` first to populate the cache.
    """
    from src.globalfs import query
    from src.globalfs import prices as prices_mod

    df = query._load()
    if "period_type" in df.columns:
        df = df[df["period_type"] == "FY"]
    if market is not None and "market" in df.columns:
        df = df[df["market"] == market]
    df = df.reset_index(drop=True)

    path = Path(prices_path) if prices_path is not None else prices_mod.DEFAULT_PRICES_PATH
    px = prices_mod.load_prices(path) if path.exists() else None

    return compute_metrics(df, px)
