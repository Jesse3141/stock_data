"""Declarative CSV-driven mapping: native facts -> canonical rows.

Pipeline per (entity, fiscal_year, period_type, consolidated) group:
  1. priority resolve: for each canonical_field, first-present native concept wins
  2. weight: multiply the winning value by +1/-1 to normalise sign
  3. derive: ordered derivation rules fill fields not reported directly
  4. dedup: FIELD-LEVEL — each canonical field takes its latest non-null value
     across the key's filings (a narrow amendment cannot wipe unrelated fields)
  5. validate: expected-sign check (sign_violations, surfaced as a warning) +
     AssetsEqLiabEquity_cat bucket
  6. score: coverage_score = fraction of the canonical fields non-null

Mapping tables are CSV (mapping/<taxonomy>.csv). Sums-of-siblings and any
arithmetic live ONLY in DERIVATIONS below, never in the CSV.
"""
from __future__ import annotations

import re
import warnings
from pathlib import Path

import numpy as np
import pandas as pd

_MAPPING_DIR = Path(__file__).resolve().parent.parent.parent / "mapping"

CANONICAL_FIELDS = [
    # Income
    "Revenue", "CostOfRevenue", "GrossProfit", "OperatingExpenses",
    "OperatingIncome", "InterestExpense", "PretaxIncome", "IncomeTaxExpense",
    # NetIncome is on an INCLUDING-NCI basis on EVERY market (see the NetIncome
    # comment in resolve_fields / the CSVs); NetIncomeAttributableToParent holds
    # the parent-only figure where the filer reports it.
    "NetIncome", "NetIncomeAttributableToParent",
    "EPS_basic",
    # Balance
    "TotalAssets", "CurrentAssets", "Cash", "Inventories",
    "AccountsReceivable", "Goodwill", "Intangibles",
    "TotalLiabilities", "CurrentLiabilities", "LongTermDebt",
    "ShortTermDebt",
    # Equity is TOTAL equity (INCLUDING NCI) on every market so that
    # Assets == Liabilities + Equity holds for filers with a minority interest;
    # EquityAttributableToParent / NonControllingInterest split it where reported.
    "Equity", "EquityAttributableToParent", "NonControllingInterest",
    "SharesOutstanding",
    # Cash flow
    "OCF", "ICF", "FinancingCF", "CapEx", "DividendsPaid",
]

# Expected sign AFTER weight is applied. '+' = should be >= 0, '-' = <= 0,
# 'any' = sign not constrained (e.g. NetIncome/OperatingIncome can be losses,
# cash-flow subtotals can be negative). Violations are flagged, not dropped.
# CapEx/DividendsPaid: source tags carry positive OUTFLOW amounts; their CSV
# weight of -1 makes the canonical value NEGATIVE, so the expected sign is '-'
# (a POSITIVE canonical CapEx would mean a mis-signed source tag or mapping).
EXPECTED_SIGN = {
    "Revenue": "+", "CostOfRevenue": "+", "GrossProfit": "any",
    "OperatingExpenses": "+", "OperatingIncome": "any",
    "InterestExpense": "+",
    "PretaxIncome": "any", "IncomeTaxExpense": "any", "NetIncome": "any",
    "NetIncomeAttributableToParent": "any",
    "EPS_basic": "any",
    "TotalAssets": "+", "CurrentAssets": "+", "Cash": "+", "Inventories": "+",
    "AccountsReceivable": "+", "Goodwill": "+", "Intangibles": "+",
    "TotalLiabilities": "+", "CurrentLiabilities": "+", "LongTermDebt": "+",
    "ShortTermDebt": "+", "Equity": "any", "EquityAttributableToParent": "any",
    "NonControllingInterest": "any", "SharesOutstanding": "+",
    "OCF": "any", "ICF": "any", "FinancingCF": "any",
    "CapEx": "-", "DividendsPaid": "-",
}

_MAPPING_COLUMNS = ["taxonomy", "native_concept", "canonical_field", "priority", "weight"]
_cache: dict[str, pd.DataFrame] = {}

# The fields a canonical row is useless without. No threshold config -- any
# one of these missing after resolve is worth an operator's attention, every
# time. Checked once per (entity, fiscal_year, period_type, consolidated) key
# in map_facts_to_canonical, never per filing (that would spam on every
# amendment).
_CORE_FIELDS = ["Revenue", "NetIncome", "TotalAssets", "Equity", "OCF"]


def load_mapping_table(taxonomy: str) -> pd.DataFrame:
    """Load and cache mapping/<taxonomy>.csv. Validates columns and values."""
    if taxonomy not in _cache:
        path = _MAPPING_DIR / f"{taxonomy}.csv"
        if not path.exists():
            raise FileNotFoundError(f"no mapping table for taxonomy '{taxonomy}': {path}")
        m = pd.read_csv(path)
        if list(m.columns) != _MAPPING_COLUMNS:
            raise ValueError(f"{path} columns must be {_MAPPING_COLUMNS}, got {list(m.columns)}")
        bad = set(m["canonical_field"]) - set(CANONICAL_FIELDS)
        if bad:
            raise ValueError(f"{path} references unknown canonical_field(s): {sorted(bad)}")
        if not set(m["weight"]).issubset({-1, 1}):
            raise ValueError(f"{path} weight must be +1/-1")
        m["priority"] = m["priority"].astype(int)
        m["weight"] = m["weight"].astype(int)
        _cache[taxonomy] = m
    return _cache[taxonomy]


def _concept_values(facts: pd.DataFrame, warn: bool = True) -> dict[str, float]:
    """First-wins map of native concept -> non-null value for one filing group.

    A concept repeating within the group keeps its FIRST value deterministically.
    If a duplicate carries a DIFFERENT value, a UserWarning is emitted once for
    the group (same-value repeats are silently deduped). `warn=False` suppresses
    the warning for secondary consumers of the same group (DerivationContext),
    so the pipeline warns once per group, not once per consumer.
    """
    values: dict[str, float] = {}
    conflicts: set[str] = set()
    for c, v in zip(facts["concept"], facts["value"]):
        if pd.isna(v):
            continue
        fv = float(v)
        if c in values:
            if values[c] != fv:
                conflicts.add(c)
            continue
        values[c] = fv
    if warn and conflicts:
        warnings.warn(
            "duplicate native concept(s) with conflicting values in one filing "
            f"group (first value kept): {sorted(conflicts)}",
            UserWarning,
        )
    return values


def resolve_fields(facts: pd.DataFrame, taxonomy: str) -> dict[str, float]:
    """Resolve one homogeneous fact group into {canonical_field: value}.

    `facts` must already be a single (entity, fiscal_year, period_type,
    consolidated) group AND a single filing (dedup happens upstream). For each
    canonical_field, pick the present native concept with the lowest priority
    number, then multiply by its weight. Absent fields -> NaN.
    """
    m = load_mapping_table(taxonomy)
    present = _concept_values(facts)
    out: dict[str, float] = {f: np.nan for f in CANONICAL_FIELDS}
    for field in CANONICAL_FIELDS:
        rules = m[m["canonical_field"] == field].sort_values("priority")
        for _, r in rules.iterrows():
            concept = r["native_concept"]
            if concept in present:
                out[field] = present[concept] * int(r["weight"])
                break
    return out


class DerivationContext:
    """Gives derivation rules read access to the group's NATIVE facts.

    Priority resolution picks exactly ONE concept per canonical field, so
    sibling sums (CapEx components, ShortTermDebt components) are impossible
    from the resolved dict alone. Rules receive this context to look up any
    native concept in the fact group. facts may be None (pure-arithmetic unit
    paths) — ctx.native() then returns NaN and sum rules are no-ops.
    """

    def __init__(self, facts: pd.DataFrame | None = None, taxonomy: str | None = None):
        self.taxonomy = taxonomy
        self._values: dict[str, float] = {}
        if facts is not None and len(facts):
            # warn=False: resolve_fields already warned for this same group in
            # the pipeline; duplicate policy (first-wins) is identical.
            self._values = _concept_values(facts, warn=False)

    def native(self, concept: str) -> float:
        """Value of a native concept in this fact group, or NaN if absent."""
        return self._values.get(concept, np.nan)


# Ordered derivation rules (secfsdstools-standardizer style). Arithmetic rules
# only fill their target when it is NaN and all inputs are present. Sibling-SUM
# rules override the single-concept CSV pick when >= 2 components are present
# natively (a lone component is already correctly picked by the CSV).
# All sums live here, NEVER in the mapping CSV.
def _derive_gross_profit(r: dict, ctx: DerivationContext) -> None:
    if pd.isna(r["GrossProfit"]) and pd.notna(r["Revenue"]) and pd.notna(r["CostOfRevenue"]):
        r["GrossProfit"] = r["Revenue"] - r["CostOfRevenue"]


# A "total costs and expenses" native concept bundles COGS together with
# operating expenses. Mapping it straight to OperatingExpenses double-counts
# COGS (it inflates OperatingExpenses AND makes _derive_operating_income
# subtract COGS twice). Instead derive OperatingExpenses = total - COGS so the
# GrossProfit - OperatingExpenses identity stays COGS-consistent.
_TOTAL_COSTS_CONCEPT: dict[str, str] = {"us_gaap": "CostsAndExpenses"}


def _derive_operating_expenses(r: dict, ctx: DerivationContext) -> None:
    if pd.notna(r["OperatingExpenses"]):
        return
    concept = _TOTAL_COSTS_CONCEPT.get(ctx.taxonomy or "")
    if not concept:
        return
    total = ctx.native(concept)
    if pd.notna(total) and pd.notna(r["CostOfRevenue"]):
        r["OperatingExpenses"] = float(total) - r["CostOfRevenue"]


def _derive_operating_income(r: dict, ctx: DerivationContext) -> None:
    if (pd.isna(r["OperatingIncome"]) and pd.notna(r["GrossProfit"])
            and pd.notna(r["OperatingExpenses"])):
        r["OperatingIncome"] = r["GrossProfit"] - r["OperatingExpenses"]


def _derive_pretax_income(r: dict, ctx: DerivationContext) -> None:
    # PretaxIncome = NetIncome + IncomeTaxExpense when not reported directly.
    # IncomeTaxExpense carries weight +1 (positive = expense), so adding it
    # back to NetIncome reconstructs income-before-tax. A tax BENEFIT is a
    # negative IncomeTaxExpense and this identity still holds.
    if (pd.isna(r["PretaxIncome"]) and pd.notna(r["NetIncome"])
            and pd.notna(r["IncomeTaxExpense"])):
        r["PretaxIncome"] = r["NetIncome"] + r["IncomeTaxExpense"]


# Mirror image of _derive_pretax_income: some filers (Target, Sysco, Booking
# Holdings, Paychex, Edwards Lifesciences, Rollins, Thermo Fisher, ...) tag
# IncomeLossFromContinuingOperations...NoncontrollingInterest (-> PretaxIncome)
# and IncomeTaxExpenseBenefit but never a bare NetIncomeLoss/ProfitLoss tag —
# only a "...AvailableToCommonStockholdersBasic" variant, which is NOT mapped
# to NetIncome because for filers WITH preferred dividends/NCI it is a smaller
# number than true (including-NCI) net income and would silently understate
# it. PretaxIncome is already on the including-NCI basis (see the comment
# above and in resolve_fields), so subtracting tax reconstructs NetIncome on
# the same including-NCI basis the rest of the pipeline expects. Verified
# against reported figures for Target FY2021 ($6.946B), Sysco FY2021
# ($524.2M), and Booking Holdings FY2024 ($5.882B) -- all exact.
def _derive_net_income(r: dict, ctx: DerivationContext) -> None:
    if (pd.isna(r["NetIncome"]) and pd.notna(r["PretaxIncome"])
            and pd.notna(r["IncomeTaxExpense"])):
        r["NetIncome"] = r["PretaxIncome"] - r["IncomeTaxExpense"]


# Per-taxonomy component lists for summed fields. Task 11 extends these when it
# completes the mapping CSVs (kifrs/jppfs component names noted there).
# Concept-name form MUST match what each adapter emits into the fact frame:
# us_gaap bare tags, kifrs 'ifrs-full_' underscore (DART account_id form),
# jppfs 'jppfs_cor:' colon form. A mismatched prefix silently disables the sum.
_SHORT_TERM_DEBT_COMPONENTS = {
    "us_gaap": ["ShortTermBorrowings", "LongTermDebtCurrent"],
    "kifrs": ["ifrs-full_ShorttermBorrowings",
              "ifrs-full_CurrentPortionOfLongtermBorrowings"],
    "jppfs": ["jppfs_cor:ShortTermLoansPayable",
              "jppfs_cor:CurrentPortionOfLongTermLoansPayable"],
    # ESEF filers routinely tag BOTH current borrowings AND the current portion
    # of long-term borrowings; without the sum only the CSV prio-1 pick
    # (CurrentBorrowings) is kept and the current portion is dropped.
    "esef": ["ifrs-full:CurrentBorrowings",
             "ifrs-full:CurrentPortionOfLongtermBorrowings"],
    "jpigp": ["jpigp_cor:ShortTermBorrowingsIFRS",
              "jpigp_cor:CurrentPortionOfLongTermBorrowingsIFRS"],
}

_CAPEX_COMPONENTS: dict[str, list[str]] = {
    # Components are OUTFLOWS in source data; the sum is negated (sign=-1) to
    # match the canonical CapEx convention, mirroring the CSV's weight -1 for
    # single-concept picks. The sum only fires when BOTH are reported; the
    # common one-component case is covered by the CSV single-concept pick.
    "us_gaap": ["PaymentsToAcquirePropertyPlantAndEquipment",
                "PaymentsToAcquireIntangibleAssets"],
}


def _sum_components(r: dict, ctx: DerivationContext, field: str,
                    registry: dict, sign: int = 1) -> None:
    comps = registry.get(ctx.taxonomy or "", [])
    present = [ctx.native(c) for c in comps if pd.notna(ctx.native(c))]
    if len(present) >= 2:  # sum of siblings beats the single-concept CSV pick
        r[field] = sign * float(sum(present))


def _derive_short_term_debt(r: dict, ctx: DerivationContext) -> None:
    _sum_components(r, ctx, "ShortTermDebt", _SHORT_TERM_DEBT_COMPONENTS)


def _derive_capex(r: dict, ctx: DerivationContext) -> None:
    _sum_components(r, ctx, "CapEx", _CAPEX_COMPONENTS, sign=-1)


# Task 13 follow-up (real ASML FY2023 recording): ESEF filers commonly tag
# ifrs-full:CurrentLiabilities + ifrs-full:NoncurrentLiabilities but NOT a
# total ifrs-full:Liabilities (ASML does exactly this). Without the total,
# AssetsEqLiabEquity_cat can never bucket. Unlike the sibling sums above, a
# DIRECTLY-reported total is authoritative and wins over the arithmetic, and
# BOTH components must be present — a lone CurrentLiabilities is not a total.
# us_gaap: WEC Energy Group (and similar utilities) tag LiabilitiesCurrent +
# LiabilitiesNoncurrent but never a bare Liabilities total; same pattern.
_TOTAL_LIABILITIES_COMPONENTS: dict[str, list[str]] = {
    "esef": ["ifrs-full:CurrentLiabilities", "ifrs-full:NoncurrentLiabilities"],
    "us_gaap": ["LiabilitiesCurrent", "LiabilitiesNoncurrent"],
}


def _derive_total_liabilities(r: dict, ctx: DerivationContext) -> None:
    if pd.notna(r["TotalLiabilities"]):
        return
    comps = _TOTAL_LIABILITIES_COMPONENTS.get(ctx.taxonomy or "", [])
    vals = [ctx.native(c) for c in comps]
    if comps and all(pd.notna(v) for v in vals):
        r["TotalLiabilities"] = float(sum(vals))


# Balance-sheet identity fallback: Equity = TotalAssets - TotalLiabilities.
# Only fires when Equity is not directly reported (e.g. WEC Energy Group,
# which never tags StockholdersEquity[IncludingPortionAttributableTo...] at
# all) and BOTH TotalAssets and TotalLiabilities are available -- the latter
# frequently via _derive_total_liabilities just above, which must run first.
# Assets == Liabilities + Equity is the fundamental accounting identity, not
# an approximation, so this is safe whenever both inputs are present; it is
# still gated on non-null inputs and never overrides a directly-reported
# Equity value. Verified against WEC Energy Group FY2019 and FY2024: the
# derived value matches (Assets - Liabilities) exactly and independently
# matches summing CommonStock + AdditionalPaidInCapital + RetainedEarnings +
# AOCI + PreferredStock + NonControllingInterest line items.
def _derive_equity_from_balance_sheet(r: dict, ctx: DerivationContext) -> None:
    if (pd.isna(r["Equity"]) and pd.notna(r["TotalAssets"])
            and pd.notna(r["TotalLiabilities"])):
        r["Equity"] = r["TotalAssets"] - r["TotalLiabilities"]


# Bank/thrift filers routinely report NO single "total revenue" tag at all;
# their income statement leads with gross interest income, interest expense,
# net interest income, and noninterest income as separate lines. The industry
# convention for "total revenue" is net interest income + noninterest income
# (NOT gross interest income + noninterest income, which double-counts the
# interest expense side and overstates revenue by the interest-expense
# amount). Gated on BOTH tags being present natively; the co-occurrence of
# InterestIncomeExpenseNet + NoninterestIncome is itself a strong bank/thrift
# signal (non-financial filers essentially never tag NoninterestIncome).
# Verified against reported FY2024 total revenue: US Bancorp ~$27.3B, M&T
# Bank ~$9.3B, Bank of NY Mellon ~$18.6B, Capital One ~$39.1B -- all in line
# with public figures.
_BANK_REVENUE_COMPONENTS = {"us_gaap": ("InterestIncomeExpenseNet", "NoninterestIncome")}


def _derive_bank_revenue(r: dict, ctx: DerivationContext) -> None:
    if pd.notna(r["Revenue"]):
        return
    comps = _BANK_REVENUE_COMPONENTS.get(ctx.taxonomy or "")
    if not comps:
        return
    vals = [ctx.native(c) for c in comps]
    if all(pd.notna(v) for v in vals):
        r["Revenue"] = float(sum(vals))


# Real-estate filers whose entire business is lease income (residential
# REITs such as Equity Residential, Invitation Homes) tag their total revenue
# line as OperatingLeaseLeaseIncome (post-ASC-842 filers) or
# OperatingLeasesIncomeStatementLeaseRevenue (pre-842/transition filers), and
# report NO Revenues/RevenueFromContractWithCustomer tag at all. This is a
# single-concept fallback, not a sum, so it must run AFTER _derive_bank_revenue:
# a few bank filers (KeyCorp, Regions) also carry a small OperatingLeaseLeaseIncome
# tag for an equipment-leasing subsidiary -- nowhere near their total revenue
# -- but for those filers _derive_bank_revenue already fills Revenue first, so
# this fallback is a no-op for them. Verified exact: Equity Residential FY2024
# $2,980,108,000 == public reported total revenue; Invitation Homes FY2020
# $1,822,828,000 == public reported total revenue.
_REIT_REVENUE_CONCEPTS = {"us_gaap": ["OperatingLeaseLeaseIncome",
                                       "OperatingLeasesIncomeStatementLeaseRevenue"]}


def _derive_reit_revenue(r: dict, ctx: DerivationContext) -> None:
    if pd.notna(r["Revenue"]):
        return
    for concept in _REIT_REVENUE_CONCEPTS.get(ctx.taxonomy or "", []):
        v = ctx.native(concept)
        if pd.notna(v):
            r["Revenue"] = float(v)
            return


# Rules run top-to-bottom; order matters (sums before GrossProfit before
# OperatingIncome, since later arithmetic may consume summed fields; bank
# revenue before REIT revenue, since a bank match must win over a same-filer
# equipment-leasing subsidiary tag; total-liabilities before the equity
# balance-sheet identity, which consumes it).
DERIVATIONS = [
    _derive_short_term_debt,
    _derive_capex,
    _derive_total_liabilities,
    _derive_equity_from_balance_sheet,
    _derive_bank_revenue,
    _derive_reit_revenue,
    _derive_gross_profit,
    _derive_operating_expenses,   # strip COGS from a total-costs concept first
    _derive_operating_income,
    _derive_pretax_income,
    _derive_net_income,
]


def apply_derivations(resolved: dict[str, float],
                      facts: pd.DataFrame | None = None,
                      taxonomy: str | None = None) -> dict[str, float]:
    """Run ordered derivation rules on a copy; return the filled dict.

    facts/taxonomy give sibling-sum rules access to native concepts; both are
    optional so pure-arithmetic callers stay valid.
    """
    r = dict(resolved)
    ctx = DerivationContext(facts, taxonomy)
    for rule in DERIVATIONS:
        rule(r, ctx)
    return r


_TAXONOMY_FOR_STANDARD = {
    "US-GAAP": "us_gaap",
    "K-IFRS": "kifrs",
    "IFRS": "esef",     # EU IFRS filings; overridden for JP below by adapter-set concept prefix
}

_KEY = ["market", "entity_id", "fiscal_year", "period_type", "consolidated"]
_META_CARRY = ["entity_name", "currency", "market", "accounting_standard"]

# A reporting currency is an ISO-4217-style bare 3-letter code (USD, EUR, KRW).
# Non-monetary XBRL units the adapters stamp into the fact-level `currency`
# column — 'shares', 'pure', or compound units like 'USD/shares' — must NEVER
# become a canonical row's currency, or query.to_currency() breaks on that row.
_CURRENCY_RE = re.compile(r"^[A-Z]{3}$")


def _pick_currency(g: pd.DataFrame):
    """Pick a real reporting currency for a fact group, ignoring non-currency uoms.

    The fact-level `currency` column holds the native unit-of-measure, which for
    non-monetary facts (share counts, ratios) is 'shares'/'pure'/'USD/shares'.
    Selecting `iloc[0]` blindly can therefore stamp e.g. currency='shares' when
    the first fact happens to be a share count (real hit: Guardant Health FY2020).
    Choose the first bare 3-letter code among the group's units; fall back to the
    first raw unit only if the group has no monetary fact at all (degrade
    gracefully rather than crash).
    """
    units = g["currency"].dropna().astype(str)
    monetary = units[units.str.match(_CURRENCY_RE)]
    if len(monetary):
        return monetary.iloc[0]
    return units.iloc[0] if len(units) else None


def _taxonomy_for_group(g: pd.DataFrame) -> str:
    """Pick the mapping taxonomy for a fact group.

    JP is special: J-GAAP filers use jppfs, IFRS filers use jpigp — both carry
    accounting_standard but differ by concept prefix. Everything else keys off
    accounting_standard directly.
    """
    market = g["market"].iloc[0]
    std = g["accounting_standard"].iloc[0]
    if market == "jp":
        return "jpigp" if std == "IFRS" else "jppfs"
    return _TAXONOMY_FOR_STANDARD.get(std, "esef")


def map_facts_to_canonical(facts: pd.DataFrame) -> pd.DataFrame:
    """Map an arbitrary FactFrame into the canonical table (one row per key).

    Dedup is FIELD-LEVEL, not whole-filing: within each canonical key, filings
    are resolved independently and merged so that each canonical field takes its
    latest non-null value. A later filing overrides a field it re-reports (the
    old whole-filing-latest-wins behaviour for that field), but a narrow
    amendment that restates only, say, the income statement no longer wipes the
    balance-sheet fields carried by the original filing.

    Row-level metadata (source_filing_id, filing_date, currency, entity_name…)
    is taken from the LATEST filing in the key. sign_violations() is run on the
    merged row and surfaced as a UserWarning (advertised validation step 5).
    """
    from src.globalfs.schema import validate_fact_frame
    validate_fact_frame(facts)
    if len(facts) == 0:
        return pd.DataFrame(columns=_canonical_columns())

    rows = []
    for key, g in facts.groupby(_KEY, dropna=False):
        # Order this key's filings oldest -> newest. A filing is one
        # source_filing_id; ties on filing_date break by source_filing_id.
        # Null filing_dates sort lowest via fillna(""). All-null dates keep a
        # stable, deterministic order.
        filings = []
        for fid, fg in g.groupby("source_filing_id", dropna=False):
            fdate = fg["filing_date"].fillna("").max()
            filings.append((fdate, "" if pd.isna(fid) else str(fid), fg))
        filings.sort(key=lambda t: (t[0], t[1]))

        # FIELD-LEVEL merge: later filings overwrite only the fields they
        # actually supply (non-null), so unrelated fields survive an amendment.
        merged = {f: np.nan for f in CANONICAL_FIELDS}
        for _fdate, _fid, fg in filings:
            taxonomy = _taxonomy_for_group(fg)
            resolved = apply_derivations(resolve_fields(fg, taxonomy), fg, taxonomy)
            for f in CANONICAL_FIELDS:
                if pd.notna(resolved[f]):
                    merged[f] = resolved[f]

        missing_core = [f for f in _CORE_FIELDS if pd.isna(merged.get(f))]
        if missing_core:
            warnings.warn(
                f"canonical row {key}: missing core field(s) {missing_core}",
                UserWarning,
            )

        latest_fg = filings[-1][2]
        latest_date = filings[-1][0]
        row = dict(zip(_KEY, key))
        row.update(merged)
        for c in _META_CARRY:
            row[c] = latest_fg[c].iloc[0]
        # currency from the latest filing; fall back to the whole key group if
        # the latest filing carries no monetary fact (e.g. an EPS-only refiling).
        row["currency"] = _pick_currency(latest_fg) or _pick_currency(g)
        row["source_filing_id"] = latest_fg["source_filing_id"].iloc[0]
        row["filing_date"] = latest_date if latest_date else None
        row["period_start"] = g["period_start"].dropna().min()
        row["period_end"] = g["period_end"].max()
        row["coverage_score"] = coverage_score(merged)
        row["AssetsEqLiabEquity_cat"] = assets_eq_liab_equity_cat(merged)
        viol = sign_violations(merged)
        if viol:
            warnings.warn(
                f"sign violation(s) in canonical row {key}: {viol}",
                UserWarning,
            )
        rows.append(row)
    return pd.DataFrame(rows)[_canonical_columns()]


def _canonical_columns() -> list[str]:
    return (
        _KEY[:1] + ["entity_id", "entity_name", "fiscal_year", "period_type",
                    "consolidated"]
        + CANONICAL_FIELDS
        + ["currency", "accounting_standard", "period_start", "period_end",
           "filing_date", "source_filing_id", "coverage_score",
           "AssetsEqLiabEquity_cat"]
    )


def coverage_score(resolved: dict[str, float]) -> float:
    """Fraction of the canonical statement fields that are non-null.

    NOTE (spec limitation): conflates not-applicable (a bank with no Inventories)
    with genuinely-missing. No per-sector weighting in v1.
    """
    present = sum(1 for f in CANONICAL_FIELDS if pd.notna(resolved.get(f)))
    return present / len(CANONICAL_FIELDS)


def assets_eq_liab_equity_cat(resolved: dict[str, float]) -> float:
    """Error bucket for TotalAssets == TotalLiabilities + Equity.

    Buckets mirror secfsdstools: 0 (exact), 1 (<1%), 5 (<5%), 10 (<10%),
    100 (>=10%). Returns NaN if any of the three inputs is missing.
    """
    a, l, e = resolved.get("TotalAssets"), resolved.get("TotalLiabilities"), resolved.get("Equity")
    if pd.isna(a) or pd.isna(l) or pd.isna(e) or a == 0:
        return np.nan
    err = abs(a - (l + e)) / abs(a)
    if err == 0:
        return 0
    for thr, cat in [(0.01, 1), (0.05, 5), (0.10, 10)]:
        if err < thr:
            return cat
    return 100


def sign_violations(resolved: dict[str, float]) -> list[str]:
    """Return canonical fields whose value violates its EXPECTED_SIGN."""
    out = []
    for f in CANONICAL_FIELDS:
        v = resolved.get(f)
        if pd.isna(v):
            continue
        sign = EXPECTED_SIGN[f]
        if sign == "+" and v < 0:
            out.append(f)
        elif sign == "-" and v > 0:
            out.append(f)
    return out
