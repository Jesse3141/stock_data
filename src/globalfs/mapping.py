"""Declarative CSV-driven mapping: native facts -> canonical rows.

Pipeline per (entity, fiscal_year, period_type, consolidated) group:
  1. priority resolve: for each canonical_field, first-present native concept wins
  2. weight: multiply the winning value by +1/-1 to normalise sign
  3. derive: ordered derivation rules fill fields not reported directly
  4. dedup: latest filing_date wins for the WHOLE row (never mix filings)
  5. validate: expected-sign check + AssetsEqLiabEquity_cat bucket
  6. score: coverage_score = fraction of the 22 fields non-null

Mapping tables are CSV (mapping/<taxonomy>.csv). Sums-of-siblings and any
arithmetic live ONLY in DERIVATIONS below, never in the CSV.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

_MAPPING_DIR = Path(__file__).resolve().parent.parent.parent / "mapping"

CANONICAL_FIELDS = [
    # Income
    "Revenue", "CostOfRevenue", "GrossProfit", "OperatingExpenses",
    "OperatingIncome", "NetIncome", "EPS_basic",
    # Balance
    "TotalAssets", "CurrentAssets", "Cash", "Inventories",
    "TotalLiabilities", "CurrentLiabilities", "LongTermDebt",
    "ShortTermDebt", "Equity", "SharesOutstanding",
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
    "OperatingExpenses": "+", "OperatingIncome": "any", "NetIncome": "any",
    "EPS_basic": "any",
    "TotalAssets": "+", "CurrentAssets": "+", "Cash": "+", "Inventories": "+",
    "TotalLiabilities": "+", "CurrentLiabilities": "+", "LongTermDebt": "+",
    "ShortTermDebt": "+", "Equity": "any", "SharesOutstanding": "+",
    "OCF": "any", "ICF": "any", "FinancingCF": "any",
    "CapEx": "-", "DividendsPaid": "-",
}

_MAPPING_COLUMNS = ["taxonomy", "native_concept", "canonical_field", "priority", "weight"]
_cache: dict[str, pd.DataFrame] = {}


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


def resolve_fields(facts: pd.DataFrame, taxonomy: str) -> dict[str, float]:
    """Resolve one homogeneous fact group into {canonical_field: value}.

    `facts` must already be a single (entity, fiscal_year, period_type,
    consolidated) group AND a single filing (dedup happens upstream). For each
    canonical_field, pick the present native concept with the lowest priority
    number, then multiply by its weight. Absent fields -> NaN.
    """
    m = load_mapping_table(taxonomy)
    present = dict(zip(facts["concept"], facts["value"]))
    out: dict[str, float] = {f: np.nan for f in CANONICAL_FIELDS}
    for field in CANONICAL_FIELDS:
        rules = m[m["canonical_field"] == field].sort_values("priority")
        for _, r in rules.iterrows():
            concept = r["native_concept"]
            if concept in present and pd.notna(present[concept]):
                out[field] = float(present[concept]) * int(r["weight"])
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
            self._values = {
                c: float(v) for c, v in zip(facts["concept"], facts["value"])
                if pd.notna(v)
            }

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


def _derive_operating_income(r: dict, ctx: DerivationContext) -> None:
    if (pd.isna(r["OperatingIncome"]) and pd.notna(r["GrossProfit"])
            and pd.notna(r["OperatingExpenses"])):
        r["OperatingIncome"] = r["GrossProfit"] - r["OperatingExpenses"]


# Per-taxonomy component lists for summed fields. Task 11 extends these when it
# completes the mapping CSVs (kifrs/jppfs component names noted there).
_SHORT_TERM_DEBT_COMPONENTS = {
    "us_gaap": ["ShortTermBorrowings", "LongTermDebtCurrent"],
    # Task 11 adds e.g.:
    # "kifrs": ["ifrs-full_ShorttermBorrowings", "ifrs-full_CurrentPortionOfLongtermBorrowings"],
    # "jppfs": ["jppfs_cor:ShortTermLoansPayable", "jppfs_cor:CurrentPortionOfLongTermLoansPayable"],
}

_CAPEX_COMPONENTS: dict[str, list[str]] = {
    # Components are OUTFLOWS in source data; the sum is negated (sign=-1) to
    # match the canonical CapEx convention, mirroring the CSV's weight -1 for
    # single-concept picks. Task 11 fills per-taxonomy lists, e.g.:
    # "us_gaap": ["PaymentsToAcquirePropertyPlantAndEquipment",
    #             "PaymentsToAcquireIntangibleAssets"],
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


# Rules run top-to-bottom; order matters (sums before GrossProfit before
# OperatingIncome, since later arithmetic may consume summed fields).
DERIVATIONS = [
    _derive_short_term_debt,
    _derive_capex,
    _derive_gross_profit,
    _derive_operating_income,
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
