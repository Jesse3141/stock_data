"""Unit tests for the CSV-driven mapping engine."""
import warnings

import numpy as np
import pandas as pd
import pytest

from src.globalfs import mapping


def test_canonical_fields_list_matches_spec():
    assert mapping.CANONICAL_FIELDS == [
        "Revenue", "CostOfRevenue", "GrossProfit", "OperatingExpenses",
        "OperatingIncome", "InterestExpense", "PretaxIncome",
        "IncomeTaxExpense", "NetIncome", "NetIncomeAttributableToParent",
        "EPS_basic",
        "TotalAssets", "CurrentAssets", "Cash", "Inventories",
        "AccountsReceivable", "Goodwill", "Intangibles",
        "TotalLiabilities", "CurrentLiabilities", "LongTermDebt",
        "ShortTermDebt", "Equity", "EquityAttributableToParent",
        "NonControllingInterest", "SharesOutstanding",
        "OCF", "ICF", "FinancingCF", "CapEx", "DividendsPaid",
    ]


def test_load_mapping_table_us_gaap_has_required_columns():
    m = mapping.load_mapping_table("us_gaap")
    assert list(m.columns) == [
        "taxonomy", "native_concept", "canonical_field", "priority", "weight"
    ]
    assert (m["taxonomy"] == "us_gaap").all()
    assert set(m["canonical_field"]).issubset(set(mapping.CANONICAL_FIELDS))
    assert set(m["weight"]).issubset({-1, 1})


def test_us_gaap_maps_revenue_and_capex():
    m = mapping.load_mapping_table("us_gaap")
    rev = m[m["canonical_field"] == "Revenue"]
    assert "Revenues" in set(rev["native_concept"])
    capex = m[m["canonical_field"] == "CapEx"]
    assert (capex["weight"] == -1).all()  # CapEx tagged as outflow → sign flip


def test_expected_sign_registry_covers_all_fields():
    for f in mapping.CANONICAL_FIELDS:
        assert f in mapping.EXPECTED_SIGN
        assert mapping.EXPECTED_SIGN[f] in {"+", "-", "any"}


def _facts(rows):
    from src.globalfs.schema import coerce_fact_frame
    return coerce_fact_frame(pd.DataFrame(rows))


def _base(concept, value, stmt="IS"):
    return {
        "market": "us", "entity_id": "1", "entity_name": "X",
        "fiscal_year": 2023, "period_type": "FY",
        "period_start": "2022-01-01", "period_end": "2022-12-31",
        "stmt": stmt, "concept": concept, "value": value, "currency": "USD",
        "consolidated": True, "accounting_standard": "US-GAAP",
        "filing_date": "2023-02-01", "is_amendment": False,
        "mapped_via_anchor": False, "source_filing_id": "us:f1",
    }


def test_resolve_fields_first_present_priority_wins():
    # Both Revenues (prio 1) and SalesRevenueNet (prio 4) present -> prio 1 wins.
    facts = _facts([_base("Revenues", 100.0), _base("SalesRevenueNet", 999.0)])
    resolved = mapping.resolve_fields(facts, "us_gaap")
    assert resolved["Revenue"] == 100.0


def test_resolve_fields_falls_through_to_lower_priority():
    facts = _facts([_base("SalesRevenueNet", 250.0)])  # only prio 4 present
    resolved = mapping.resolve_fields(facts, "us_gaap")
    assert resolved["Revenue"] == 250.0


def test_esef_revenue_from_net_trading_income():
    # Market-makers (Flow Traders N.V.) report no ifrs-full:Revenue; the top line
    # is net trading income ifrs-full:TradingIncomeExpense. It must map to Revenue
    # so query.to_currency and coverage see a value (real hit: FY2021).
    facts = _facts([_base("ifrs-full:TradingIncomeExpense", 384041000.0)])
    resolved = mapping.resolve_fields(facts, "esef")
    assert resolved["Revenue"] == 384041000.0


def test_esef_revenue_prefers_total_income_over_trading_income():
    # When both are reported (FY2022) the true top line ifrs-full:RevenueAndOperatingIncome
    # (net trading income + other gains/losses) wins over TradingIncomeExpense.
    facts = _facts([
        _base("ifrs-full:TradingIncomeExpense", 460191000.0),
        _base("ifrs-full:RevenueAndOperatingIncome", 458673000.0),
    ])
    resolved = mapping.resolve_fields(facts, "esef")
    assert resolved["Revenue"] == 458673000.0


def test_esef_revenue_prefers_standard_revenue_over_trading_income():
    # A normal ESEF filer that DOES report ifrs-full:Revenue keeps it (prio 1);
    # the trading-income fallbacks never override the standard top line.
    facts = _facts([
        _base("ifrs-full:Revenue", 1000.0),
        _base("ifrs-full:TradingIncomeExpense", 42.0),
    ])
    resolved = mapping.resolve_fields(facts, "esef")
    assert resolved["Revenue"] == 1000.0


def test_resolve_fields_applies_weight_sign_flip():
    facts = _facts([_base("PaymentsToAcquirePropertyPlantAndEquipment", 40.0, stmt="CF")])
    resolved = mapping.resolve_fields(facts, "us_gaap")
    assert resolved["CapEx"] == -40.0  # weight -1


def test_resolve_fields_absent_field_is_nan():
    facts = _facts([_base("Revenues", 100.0)])
    resolved = mapping.resolve_fields(facts, "us_gaap")
    assert pd.isna(resolved["Inventories"])


def test_derive_gross_profit_when_absent():
    resolved = {f: np.nan for f in mapping.CANONICAL_FIELDS}
    resolved["Revenue"] = 100.0
    resolved["CostOfRevenue"] = 60.0
    out = mapping.apply_derivations(resolved)
    assert out["GrossProfit"] == 40.0


def test_derive_does_not_overwrite_reported_gross_profit():
    resolved = {f: np.nan for f in mapping.CANONICAL_FIELDS}
    resolved["Revenue"] = 100.0
    resolved["CostOfRevenue"] = 60.0
    resolved["GrossProfit"] = 38.0  # reported directly (rounding/other)
    out = mapping.apply_derivations(resolved)
    assert out["GrossProfit"] == 38.0


def test_derive_gross_profit_stays_null_for_bank_without_cost():
    resolved = {f: np.nan for f in mapping.CANONICAL_FIELDS}
    resolved["Revenue"] = 100.0  # no CostOfRevenue -> cannot derive
    out = mapping.apply_derivations(resolved)
    assert pd.isna(out["GrossProfit"])


def test_sibling_sum_short_term_debt_overrides_single_pick():
    # Filer reports BOTH ShortTermBorrowings (30) and LongTermDebtCurrent (20).
    # Priority resolution alone would pick only LongTermDebtCurrent (prio 1);
    # the sibling-sum derivation must produce 50 from the raw fact group.
    facts = _facts([
        _base("ShortTermBorrowings", 30.0, stmt="BS"),
        _base("LongTermDebtCurrent", 20.0, stmt="BS"),
    ])
    resolved = mapping.resolve_fields(facts, "us_gaap")
    out = mapping.apply_derivations(resolved, facts=facts, taxonomy="us_gaap")
    assert out["ShortTermDebt"] == 50.0


def test_sibling_sum_single_component_keeps_csv_pick():
    facts = _facts([_base("ShortTermBorrowings", 30.0, stmt="BS")])
    resolved = mapping.resolve_fields(facts, "us_gaap")
    out = mapping.apply_derivations(resolved, facts=facts, taxonomy="us_gaap")
    assert out["ShortTermDebt"] == 30.0  # only one component -> CSV pick stands


def test_derive_total_liabilities_from_current_plus_noncurrent_esef():
    # Task 13 follow-up (real ASML FY2023 recording): ESEF filers commonly tag
    # ifrs-full:CurrentLiabilities + ifrs-full:NoncurrentLiabilities but NOT a
    # total ifrs-full:Liabilities. Without the total the balance check can
    # never bucket. Both components present -> derive the total.
    facts = _facts([
        _base("ifrs-full:CurrentLiabilities", 16273.7, stmt="BS"),
        _base("ifrs-full:NoncurrentLiabilities", 10595.4, stmt="BS"),
    ])
    resolved = mapping.resolve_fields(facts, "esef")
    out = mapping.apply_derivations(resolved, facts=facts, taxonomy="esef")
    assert out["TotalLiabilities"] == pytest.approx(26869.1)


def test_derive_total_liabilities_requires_both_components():
    # A lone CurrentLiabilities is NOT a total; the derivation must not fire.
    facts = _facts([_base("ifrs-full:CurrentLiabilities", 16273.7, stmt="BS")])
    resolved = mapping.resolve_fields(facts, "esef")
    out = mapping.apply_derivations(resolved, facts=facts, taxonomy="esef")
    assert pd.isna(out["TotalLiabilities"])


def test_derive_total_liabilities_does_not_overwrite_reported_total():
    # A directly-reported ifrs-full:Liabilities is authoritative and must win
    # over the arithmetic (unlike sibling sums, which beat single picks).
    facts = _facts([
        _base("ifrs-full:Liabilities", 26900.0, stmt="BS"),
        _base("ifrs-full:CurrentLiabilities", 16273.7, stmt="BS"),
        _base("ifrs-full:NoncurrentLiabilities", 10595.4, stmt="BS"),
    ])
    resolved = mapping.resolve_fields(facts, "esef")
    out = mapping.apply_derivations(resolved, facts=facts, taxonomy="esef")
    assert out["TotalLiabilities"] == 26900.0


def test_map_facts_to_canonical_one_row_per_key():
    facts = _facts([
        _base("Revenues", 100.0),
        _base("CostOfRevenue", 60.0),
        _base("Assets", 500.0, stmt="BS"),
    ])
    canon = mapping.map_facts_to_canonical(facts)
    assert len(canon) == 1
    row = canon.iloc[0]
    assert row["Revenue"] == 100.0
    assert row["GrossProfit"] == 40.0  # derived
    assert row["TotalAssets"] == 500.0
    assert row["market"] == "us"
    assert row["fiscal_year"] == 2023
    assert row["period_type"] == "FY"
    assert bool(row["consolidated"]) is True


def test_map_facts_dedup_latest_filing_wins_whole_row():
    original = [_base("Revenues", 100.0), _base("Assets", 500.0, stmt="BS")]
    amended = []
    for r in [_base("Revenues", 111.0), _base("Assets", 555.0, stmt="BS")]:
        r["filing_date"] = "2023-06-01"  # later
        r["is_amendment"] = True
        r["source_filing_id"] = "us:f2"
        amended.append(r)
    canon = mapping.map_facts_to_canonical(_facts(original + amended))
    assert len(canon) == 1
    assert canon.iloc[0]["Revenue"] == 111.0     # amended value
    assert canon.iloc[0]["TotalAssets"] == 555.0  # from SAME amended filing
    assert canon.iloc[0]["source_filing_id"] == "us:f2"


def test_map_facts_currency_ignores_non_currency_uom():
    # The FIRST fact in the group carries a non-currency uom ('shares'). A naive
    # iloc[0] picker would stamp currency='shares'; the canonical row must use
    # the real monetary reporting currency (USD) of the monetary facts.
    shares = _base("CommonStockSharesOutstanding", 1_000_000.0, stmt="BS")
    shares["currency"] = "shares"
    rev = _base("Revenues", 100.0)          # USD monetary
    assets = _base("Assets", 500.0, stmt="BS")  # USD monetary
    canon = mapping.map_facts_to_canonical(_facts([shares, rev, assets]))
    assert len(canon) == 1
    assert canon.iloc[0]["currency"] == "USD"


def test_map_facts_separate_consolidated_are_distinct_rows():
    con = [_base("Revenues", 100.0)]
    sep = [_base("Revenues", 90.0)]
    for r in sep:
        r["consolidated"] = False
    canon = mapping.map_facts_to_canonical(_facts(con + sep))
    assert len(canon) == 2


def test_coverage_score_is_fraction_non_null():
    resolved = {f: np.nan for f in mapping.CANONICAL_FIELDS}
    resolved["Revenue"] = 1.0
    resolved["TotalAssets"] = 1.0
    # 2 of len(CANONICAL_FIELDS) fields present
    assert mapping.coverage_score(resolved) == pytest.approx(
        2 / len(mapping.CANONICAL_FIELDS))


def test_assets_eq_liab_equity_cat_buckets():
    # exact: Assets == Liabilities + Equity
    exact = {f: np.nan for f in mapping.CANONICAL_FIELDS}
    exact.update(TotalAssets=100.0, TotalLiabilities=60.0, Equity=40.0)
    assert mapping.assets_eq_liab_equity_cat(exact) == 0
    # ~4% error -> bucket 5
    near = dict(exact); near["Equity"] = 44.0  # 104 vs 100 -> 4%
    assert mapping.assets_eq_liab_equity_cat(near) == 5
    # missing inputs -> NaN
    miss = {f: np.nan for f in mapping.CANONICAL_FIELDS}
    assert pd.isna(mapping.assets_eq_liab_equity_cat(miss))


def test_sign_violations_flags_wrong_signs_both_directions():
    resolved = {f: np.nan for f in mapping.CANONICAL_FIELDS}
    resolved["Revenue"] = -5.0        # expected '+' -> violation
    resolved["CapEx"] = -10.0         # outflow after weight -1 -> expected '-' -> ok
    resolved["DividendsPaid"] = 3.0   # POSITIVE after weight -> violates '-'
    viol = mapping.sign_violations(resolved)
    assert "Revenue" in viol
    assert "CapEx" not in viol
    assert "DividendsPaid" in viol


def test_map_facts_all_null_filing_date_does_not_crash():
    rows = [_base("Revenues", 100.0), _base("Assets", 500.0, stmt="BS")]
    for r in rows:
        r["filing_date"] = None
    canon = mapping.map_facts_to_canonical(_facts(rows))
    assert len(canon) == 1
    assert canon.iloc[0]["Revenue"] == 100.0
    assert pd.isna(canon.iloc[0]["filing_date"])


def test_duplicate_concept_first_wins_and_warns():
    facts = _facts([_base("Revenues", 100.0), _base("Revenues", 777.0)])
    with pytest.warns(UserWarning):
        resolved = mapping.resolve_fields(facts, "us_gaap")
    assert resolved["Revenue"] == 100.0


def test_duplicate_concept_same_value_no_warning():
    import warnings as _warnings
    facts = _facts([_base("Revenues", 100.0), _base("Revenues", 100.0)])
    with _warnings.catch_warnings():
        _warnings.simplefilter("error", UserWarning)  # any UserWarning -> fail
        resolved = mapping.resolve_fields(facts, "us_gaap")
    assert resolved["Revenue"] == 100.0


def test_map_facts_empty_frame_returns_empty_canonical():
    from src.globalfs.schema import empty_fact_frame
    canon = mapping.map_facts_to_canonical(empty_fact_frame())
    assert len(canon) == 0
    assert list(canon.columns) == mapping._canonical_columns()


def test_taxonomy_for_group_selection():
    def g(market, std):
        return pd.DataFrame([{"market": market, "accounting_standard": std}])

    assert mapping._taxonomy_for_group(g("jp", "IFRS")) == "jpigp"
    assert mapping._taxonomy_for_group(g("jp", "J-GAAP")) == "jppfs"
    assert mapping._taxonomy_for_group(g("us", "US-GAAP")) == "us_gaap"
    assert mapping._taxonomy_for_group(g("kr", "K-IFRS")) == "kifrs"
    assert mapping._taxonomy_for_group(g("eu", "IFRS")) == "esef"
    assert mapping._taxonomy_for_group(g("eu", "SOMETHING-ELSE")) == "esef"


import pytest as _pytest


@_pytest.mark.parametrize("taxonomy,min_fields", [
    ("us_gaap", 20), ("kifrs", 18), ("jppfs", 18), ("jpigp", 16), ("esef", 18),
])
def test_mapping_tables_cover_most_canonical_fields(taxonomy, min_fields):
    m = mapping.load_mapping_table(taxonomy)
    covered = set(m["canonical_field"])
    assert len(covered) >= min_fields, (
        f"{taxonomy} covers only {sorted(covered)}"
    )


# --------------------------------------------------------------------------- #
# Schema-gap fields (interest coverage, tangible book value, receivables)
# --------------------------------------------------------------------------- #
_NEW_SCHEMA_FIELDS = [
    "InterestExpense", "Goodwill", "Intangibles", "AccountsReceivable",
    "NetIncomeAttributableToParent", "EquityAttributableToParent",
    "NonControllingInterest",
]


def test_new_canonical_fields_present_in_schema_and_sign_registry():
    for f in _NEW_SCHEMA_FIELDS:
        assert f in mapping.CANONICAL_FIELDS
        assert f in mapping.EXPECTED_SIGN


@_pytest.mark.parametrize("taxonomy", ["us_gaap", "esef", "kifrs", "jppfs", "jpigp"])
def test_schema_gap_fields_mapped_every_market(taxonomy):
    covered = set(mapping.load_mapping_table(taxonomy)["canonical_field"])
    for f in ["InterestExpense", "Goodwill", "Intangibles", "AccountsReceivable"]:
        assert f in covered, f"{taxonomy} missing {f}"


def test_us_interest_expense_and_tangible_fields_resolve():
    facts = _facts([
        _base("InterestExpense", 42.0),
        _base("Goodwill", 300.0, stmt="BS"),
        _base("IntangibleAssetsNetExcludingGoodwill", 120.0, stmt="BS"),
        _base("AccountsReceivableNetCurrent", 75.0, stmt="BS"),
    ])
    resolved = mapping.resolve_fields(facts, "us_gaap")
    assert resolved["InterestExpense"] == 42.0
    assert resolved["Goodwill"] == 300.0
    assert resolved["Intangibles"] == 120.0
    assert resolved["AccountsReceivable"] == 75.0


# --------------------------------------------------------------------------- #
# Cross-market semantic consistency: NetIncome / Equity on an incl-NCI basis
# --------------------------------------------------------------------------- #
def test_us_net_income_prefers_incl_nci_total_and_records_parent():
    # ProfitLoss (incl-NCI total) must win over NetIncomeLoss (parent-only) so
    # canonical NetIncome is on the SAME basis as ESEF/K-IFRS/JP (ProfitLoss).
    facts = _facts([
        _base("ProfitLoss", 100.0),       # incl NCI
        _base("NetIncomeLoss", 90.0),     # parent-only
    ])
    resolved = mapping.resolve_fields(facts, "us_gaap")
    assert resolved["NetIncome"] == 100.0
    assert resolved["NetIncomeAttributableToParent"] == 90.0


def test_us_net_income_falls_back_to_net_income_loss():
    # A filer with NO minority interest reports only NetIncomeLoss; it must
    # still populate NetIncome (fallback), not go NaN.
    facts = _facts([_base("NetIncomeLoss", 90.0)])
    resolved = mapping.resolve_fields(facts, "us_gaap")
    assert resolved["NetIncome"] == 90.0


def test_us_nci_filer_balance_check_passes_with_total_equity():
    # A US filer WITH non-controlling interest: total equity (incl NCI) must be
    # canonical Equity so Assets == Liabilities + Equity holds and the row is
    # bucketed 0 (exact) rather than wrongly failing by ~NCI/Assets.
    facts = _facts([
        _base("Assets", 1000.0, stmt="BS"),
        _base("Liabilities", 600.0, stmt="BS"),
        _base("StockholdersEquity", 350.0, stmt="BS"),  # parent-only
        _base("StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest",
              400.0, stmt="BS"),                          # total incl NCI
        _base("MinorityInterest", 50.0, stmt="BS"),
    ])
    row = mapping.map_facts_to_canonical(facts).iloc[0]
    assert row["Equity"] == 400.0
    assert row["EquityAttributableToParent"] == 350.0
    assert row["NonControllingInterest"] == 50.0
    assert row["AssetsEqLiabEquity_cat"] == 0


# --------------------------------------------------------------------------- #
# Field-level dedup: a narrow amendment must not wipe unrelated fields
# --------------------------------------------------------------------------- #
def test_field_level_dedup_is_only_amendment_keeps_original_bs():
    original = [_base("Revenues", 100.0), _base("Assets", 500.0, stmt="BS")]
    amend = _base("Revenues", 111.0)          # 10-K/A restating ONLY the IS
    amend["filing_date"] = "2023-06-01"
    amend["is_amendment"] = True
    amend["source_filing_id"] = "us:f2"
    canon = mapping.map_facts_to_canonical(_facts(original + [amend]))
    assert len(canon) == 1
    row = canon.iloc[0]
    assert row["Revenue"] == 111.0        # latest filing supplies Revenue
    assert row["TotalAssets"] == 500.0    # original BS preserved, NOT wiped
    assert row["source_filing_id"] == "us:f2"


# --------------------------------------------------------------------------- #
# ESEF short-term debt sibling sum (current borrowings + current portion)
# --------------------------------------------------------------------------- #
def test_esef_short_term_debt_sums_both_components():
    facts = _facts([
        _base("ifrs-full:CurrentBorrowings", 30.0, stmt="BS"),
        _base("ifrs-full:CurrentPortionOfLongtermBorrowings", 20.0, stmt="BS"),
    ])
    resolved = mapping.resolve_fields(facts, "esef")
    out = mapping.apply_derivations(resolved, facts=facts, taxonomy="esef")
    assert out["ShortTermDebt"] == 50.0


# --------------------------------------------------------------------------- #
# Japan mapping holes: shares/EPS (jppfs) and shares/debt (jpigp)
# --------------------------------------------------------------------------- #
def test_jppfs_maps_shares_and_eps():
    facts = _facts([
        _base("jppfs_cor:NumberOfIssuedShares", 1_000_000.0, stmt="BS"),
        _base("jppfs_cor:BasicEarningsLossPerShare", 12.5),
    ])
    resolved = mapping.resolve_fields(facts, "jppfs")
    assert resolved["SharesOutstanding"] == 1_000_000.0
    assert resolved["EPS_basic"] == 12.5


def test_jpigp_maps_shares_and_debt():
    facts = _facts([
        _base("jpigp_cor:NumberOfIssuedSharesIFRS", 2_000_000.0, stmt="BS"),
        _base("jpigp_cor:LongTermBorrowingsIFRS", 500.0, stmt="BS"),
        _base("jpigp_cor:ShortTermBorrowingsIFRS", 100.0, stmt="BS"),
    ])
    resolved = mapping.resolve_fields(facts, "jpigp")
    assert resolved["SharesOutstanding"] == 2_000_000.0
    assert resolved["LongTermDebt"] == 500.0
    assert resolved["ShortTermDebt"] == 100.0


# --------------------------------------------------------------------------- #
# CostsAndExpenses must not double-count COGS into OperatingExpenses
# --------------------------------------------------------------------------- #
def test_operating_expenses_from_costs_and_expenses_excludes_cogs():
    facts = _facts([
        _base("Revenues", 1000.0),
        _base("CostOfRevenue", 600.0),
        _base("CostsAndExpenses", 900.0),   # total = 600 COGS + 300 opex
    ])
    resolved = mapping.resolve_fields(facts, "us_gaap")
    out = mapping.apply_derivations(resolved, facts=facts, taxonomy="us_gaap")
    assert out["OperatingExpenses"] == 300.0   # COGS stripped out
    assert out["GrossProfit"] == 400.0
    assert out["OperatingIncome"] == 100.0     # 1000 - 900, not 400 - 900


# --------------------------------------------------------------------------- #
# sign_violations() must actually run inside the pipeline (advertised step 5)
# --------------------------------------------------------------------------- #
def test_map_facts_to_canonical_flags_sign_violation():
    facts = _facts([_base("Revenues", -5.0)])  # Revenue expected '+' -> violation
    with pytest.warns(UserWarning, match="sign violation"):
        mapping.map_facts_to_canonical(facts)


# --------------------------------------------------------------------------- #
# Core-field coverage gaps (real hits: Air Products CIK 2969 missing OCF,
# American Express CIK 4962 + American Water Works CIK 1410636 missing
# Revenue). Each filer reports a legitimate top-line/OCF concept that had no
# mapping row, so map_facts_to_canonical warned "missing core field(s)" on
# every filing despite the data being present in the native facts.
# --------------------------------------------------------------------------- #
def test_us_ocf_maps_from_continuing_operations_variant():
    # Air Products tags OCF as NetCashProvidedByUsedInOperatingActivities-
    # ContinuingOperations instead of the plain NetCashProvidedByUsedIn-
    # OperatingActivities the CSV already covered (prio 1).
    facts = _facts([
        _base("NetCashProvidedByUsedInOperatingActivitiesContinuingOperations",
              2_969_900.0, stmt="CF"),
    ])
    resolved = mapping.resolve_fields(facts, "us_gaap")
    assert resolved["OCF"] == 2_969_900.0


def test_us_ocf_plain_tag_still_wins_over_continuing_operations_variant():
    # Priority order: NetCashProvidedByUsedInOperatingActivities (prio 1) beats
    # the ContinuingOperations variant (prio 2) when a filer reports both.
    facts = _facts([
        _base("NetCashProvidedByUsedInOperatingActivities", 100.0, stmt="CF"),
        _base("NetCashProvidedByUsedInOperatingActivitiesContinuingOperations",
              999.0, stmt="CF"),
    ])
    resolved = mapping.resolve_fields(facts, "us_gaap")
    assert resolved["OCF"] == 100.0


def test_us_revenue_maps_from_revenues_net_of_interest_expense():
    # American Express (a financial-sector filer) has no Revenues/SalesRevenue-
    # Net/RevenueFromContractWithCustomer* tag; its top line is
    # RevenuesNetOfInterestExpense.
    facts = _facts([_base("RevenuesNetOfInterestExpense", 60_515_000_000.0)])
    resolved = mapping.resolve_fields(facts, "us_gaap")
    assert resolved["Revenue"] == 60_515_000_000.0


def test_us_revenue_maps_from_regulated_and_unregulated_operating_revenue():
    # American Water Works (a regulated utility) tags revenue as Regulated-
    # AndUnregulatedOperatingRevenue rather than any of the generic tags.
    facts = _facts([_base("RegulatedAndUnregulatedOperatingRevenue", 4_234_000_000.0)])
    resolved = mapping.resolve_fields(facts, "us_gaap")
    assert resolved["Revenue"] == 4_234_000_000.0


def test_us_revenue_standard_tag_still_wins_over_sector_variants():
    # A normal filer that DOES report Revenues (prio 1) must keep it; the new
    # financial/utility fallbacks (prio 5/6) never override the standard tag.
    facts = _facts([
        _base("Revenues", 1000.0),
        _base("RevenuesNetOfInterestExpense", 42.0),
        _base("RegulatedAndUnregulatedOperatingRevenue", 43.0),
    ])
    resolved = mapping.resolve_fields(facts, "us_gaap")
    assert resolved["Revenue"] == 1000.0


def test_map_facts_to_canonical_no_core_field_warning_for_amex_style_filer():
    # Regression for the CIK 4962 warning: a bank/financial filer with
    # RevenuesNetOfInterestExpense + the other core fields must NOT trigger
    # "missing core field(s)" for Revenue any more.
    facts = _facts([
        _base("RevenuesNetOfInterestExpense", 60_515_000_000.0),
        _base("NetIncomeLoss", 8_374_000_000.0),
        _base("Assets", 261_108_000_000.0, stmt="BS"),
        _base("StockholdersEquity", 28_057_000_000.0, stmt="BS"),
        _base("NetCashProvidedByUsedInOperatingActivities", 18_559_000_000.0, stmt="CF"),
    ])
    with warnings.catch_warnings(record=True) as wrec:
        warnings.simplefilter("always")
        mapping.map_facts_to_canonical(facts)
    assert not any("missing core field" in str(w.message) for w in wrec)


# --------------------------------------------------------------------------- #
# Core-field gap closures: NetIncome-from-pretax-minus-tax, Equity-from-
# balance-sheet-identity, extended us_gaap TotalLiabilities sum, bank-formula
# Revenue, and REIT single-concept Revenue (audit batch closing 97/122
# "missing core field(s)" warnings across the 497-company US ingest).
# --------------------------------------------------------------------------- #

def _empty_resolved():
    return {f: np.nan for f in mapping.CANONICAL_FIELDS}


def test_derive_net_income_from_pretax_minus_tax():
    # Target-style filer: only PretaxIncome + IncomeTaxExpense tagged, no bare
    # NetIncomeLoss/ProfitLoss. NetIncome = PretaxIncome - IncomeTaxExpense.
    resolved = _empty_resolved()
    resolved["PretaxIncome"] = 9_251.0
    resolved["IncomeTaxExpense"] = 2_305.0
    out = mapping.apply_derivations(resolved)
    assert out["NetIncome"] == pytest.approx(6_946.0)  # real Target FY2021 net income ($M)


def test_derive_net_income_does_not_overwrite_reported_value():
    # A directly-reported NetIncomeLoss/ProfitLoss (via resolve_fields) is
    # authoritative; the pretax-minus-tax arithmetic must never override it.
    resolved = _empty_resolved()
    resolved["NetIncome"] = 100.0
    resolved["PretaxIncome"] = 150.0
    resolved["IncomeTaxExpense"] = 999.0  # would give a wildly different result
    out = mapping.apply_derivations(resolved)
    assert out["NetIncome"] == 100.0


def test_derive_net_income_requires_both_pretax_and_tax():
    # Only PretaxIncome present (no IncomeTaxExpense tag) -> must not fire.
    resolved = _empty_resolved()
    resolved["PretaxIncome"] = 150.0
    out = mapping.apply_derivations(resolved)
    assert pd.isna(out["NetIncome"])


def test_derive_equity_from_balance_sheet_identity():
    # WEC Energy Group-style filer: never tags StockholdersEquity at all, but
    # both TotalAssets and TotalLiabilities are present (the latter itself via
    # _derive_total_liabilities). Equity = Assets - Liabilities.
    resolved = _empty_resolved()
    resolved["TotalAssets"] = 1000.0
    resolved["TotalLiabilities"] = 600.0
    out = mapping.apply_derivations(resolved)
    assert out["Equity"] == pytest.approx(400.0)


def test_derive_equity_from_balance_sheet_chains_after_liabilities_sum():
    # End-to-end: LiabilitiesCurrent + LiabilitiesNoncurrent (us_gaap) sum into
    # TotalLiabilities first, then Equity = Assets - (derived) TotalLiabilities.
    resolved = _empty_resolved()
    resolved["TotalAssets"] = 1000.0
    facts = _facts([
        _base("LiabilitiesCurrent", 250.0, stmt="BS"),
        _base("LiabilitiesNoncurrent", 350.0, stmt="BS"),
    ])
    out = mapping.apply_derivations(resolved, facts=facts, taxonomy="us_gaap")
    assert out["TotalLiabilities"] == pytest.approx(600.0)
    assert out["Equity"] == pytest.approx(400.0)


def test_derive_equity_does_not_overwrite_reported_value():
    # A directly-reported Equity (e.g. StockholdersEquity...IncludingPortion-
    # AttributableToNoncontrollingInterest) is authoritative over the identity.
    resolved = _empty_resolved()
    resolved["Equity"] = 350.0
    resolved["TotalAssets"] = 1000.0
    resolved["TotalLiabilities"] = 600.0  # identity would give 400.0
    out = mapping.apply_derivations(resolved)
    assert out["Equity"] == 350.0


def test_derive_equity_requires_both_assets_and_liabilities():
    resolved = _empty_resolved()
    resolved["TotalAssets"] = 1000.0  # no TotalLiabilities
    out = mapping.apply_derivations(resolved)
    assert pd.isna(out["Equity"])


def test_derive_total_liabilities_from_current_plus_noncurrent_us_gaap():
    # WEC Energy Group tags LiabilitiesCurrent + LiabilitiesNoncurrent but no
    # bare Liabilities total (same pattern already covered for esef).
    facts = _facts([
        _base("LiabilitiesCurrent", 3_500.0, stmt="BS"),
        _base("LiabilitiesNoncurrent", 12_800.0, stmt="BS"),
    ])
    resolved = mapping.resolve_fields(facts, "us_gaap")
    out = mapping.apply_derivations(resolved, facts=facts, taxonomy="us_gaap")
    assert out["TotalLiabilities"] == pytest.approx(16_300.0)


def test_derive_total_liabilities_us_gaap_requires_both_components():
    facts = _facts([_base("LiabilitiesCurrent", 3_500.0, stmt="BS")])
    resolved = mapping.resolve_fields(facts, "us_gaap")
    out = mapping.apply_derivations(resolved, facts=facts, taxonomy="us_gaap")
    assert pd.isna(out["TotalLiabilities"])


def test_derive_bank_revenue_from_net_interest_plus_noninterest_income():
    # US Bancorp-style filer: no Revenues/SalesRevenueNet tag at all; top line
    # is net interest income + noninterest income (bank/thrift convention).
    facts = _facts([
        _base("InterestIncomeExpenseNet", 12_500_000_000.0),
        _base("NoninterestIncome", 15_513_000_000.0),
    ])
    resolved = mapping.resolve_fields(facts, "us_gaap")
    out = mapping.apply_derivations(resolved, facts=facts, taxonomy="us_gaap")
    assert out["Revenue"] == pytest.approx(28_013_000_000.0)  # ~USB FY2023


def test_derive_bank_revenue_does_not_overwrite_reported_revenue():
    # A filer that DOES report a standard Revenues tag keeps it; the bank
    # formula must never override a directly-reported top line.
    facts = _facts([
        _base("Revenues", 1000.0),
        _base("InterestIncomeExpenseNet", 500.0),
        _base("NoninterestIncome", 700.0),  # would give 1200.0 if it fired
    ])
    resolved = mapping.resolve_fields(facts, "us_gaap")
    out = mapping.apply_derivations(resolved, facts=facts, taxonomy="us_gaap")
    assert out["Revenue"] == 1000.0


def test_derive_bank_revenue_requires_both_components():
    # Only net interest income tagged, no NoninterestIncome -> must not fire.
    facts = _facts([_base("InterestIncomeExpenseNet", 500.0)])
    resolved = mapping.resolve_fields(facts, "us_gaap")
    out = mapping.apply_derivations(resolved, facts=facts, taxonomy="us_gaap")
    assert pd.isna(out["Revenue"])


def test_derive_reit_revenue_from_operating_lease_lease_income():
    # Equity Residential-style filer (post-ASC-842): total revenue line is
    # tagged OperatingLeaseLeaseIncome, no Revenues/RevenueFromContract* tag.
    facts = _facts([_base("OperatingLeaseLeaseIncome", 2_980_108_000.0)])
    resolved = mapping.resolve_fields(facts, "us_gaap")
    out = mapping.apply_derivations(resolved, facts=facts, taxonomy="us_gaap")
    assert out["Revenue"] == pytest.approx(2_980_108_000.0)  # real Equity Residential FY2024


def test_derive_reit_revenue_falls_back_to_pre_842_concept():
    # Invitation Homes FY2020 (transition-era filer) tags the older pre-842
    # OperatingLeasesIncomeStatementLeaseRevenue concept instead.
    facts = _facts([_base("OperatingLeasesIncomeStatementLeaseRevenue", 1_822_828_000.0)])
    resolved = mapping.resolve_fields(facts, "us_gaap")
    out = mapping.apply_derivations(resolved, facts=facts, taxonomy="us_gaap")
    assert out["Revenue"] == pytest.approx(1_822_828_000.0)


def test_derive_reit_revenue_does_not_overwrite_reported_revenue():
    facts = _facts([
        _base("Revenues", 1000.0),
        _base("OperatingLeaseLeaseIncome", 42.0),
    ])
    resolved = mapping.resolve_fields(facts, "us_gaap")
    out = mapping.apply_derivations(resolved, facts=facts, taxonomy="us_gaap")
    assert out["Revenue"] == 1000.0


def test_derive_bank_revenue_wins_over_reit_tag_for_bank_with_leasing_subsidiary():
    # KeyCorp/Regions-style filer: a bank that ALSO carries a small
    # OperatingLeaseLeaseIncome tag for an equipment-leasing subsidiary. The
    # bank formula must fire first and win; the REIT single-concept fallback
    # must never clobber it with the much smaller subsidiary figure.
    facts = _facts([
        _base("InterestIncomeExpenseNet", 2_000_000_000.0),
        _base("NoninterestIncome", 900_000_000.0),
        _base("OperatingLeaseLeaseIncome", 55_000_000.0),  # leasing subsidiary only
    ])
    resolved = mapping.resolve_fields(facts, "us_gaap")
    out = mapping.apply_derivations(resolved, facts=facts, taxonomy="us_gaap")
    assert out["Revenue"] == pytest.approx(2_900_000_000.0)


def test_map_facts_to_canonical_no_core_field_warning_for_bank_style_filer():
    # End-to-end regression: a US Bancorp-style bank filer with net interest
    # income + noninterest income + the other core fields must not trigger
    # "missing core field(s)" for Revenue any more.
    facts = _facts([
        _base("InterestIncomeExpenseNet", 12_500_000_000.0),
        _base("NoninterestIncome", 15_513_000_000.0),
        _base("IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest",
              7_500_000_000.0),
        _base("IncomeTaxExpenseBenefit", 1_700_000_000.0),
        _base("Assets", 680_000_000_000.0, stmt="BS"),
        _base("LiabilitiesCurrent", 0.0, stmt="BS"),
        _base("LiabilitiesNoncurrent", 620_000_000_000.0, stmt="BS"),
        _base("NetCashProvidedByUsedInOperatingActivities", 9_000_000_000.0, stmt="CF"),
    ])
    with warnings.catch_warnings(record=True) as wrec:
        warnings.simplefilter("always")
        mapping.map_facts_to_canonical(facts)
    assert not any("missing core field" in str(w.message) for w in wrec)
