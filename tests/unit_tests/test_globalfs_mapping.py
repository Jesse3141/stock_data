"""Unit tests for the CSV-driven mapping engine."""
import numpy as np
import pandas as pd
import pytest

from src.globalfs import mapping


def test_canonical_fields_list_matches_spec():
    assert mapping.CANONICAL_FIELDS == [
        "Revenue", "CostOfRevenue", "GrossProfit", "OperatingExpenses",
        "OperatingIncome", "NetIncome", "EPS_basic",
        "TotalAssets", "CurrentAssets", "Cash", "Inventories",
        "TotalLiabilities", "CurrentLiabilities", "LongTermDebt",
        "ShortTermDebt", "Equity", "SharesOutstanding",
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
    # 2 of 22 fields present
    assert mapping.coverage_score(resolved) == pytest.approx(2 / 22)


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
