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


def test_resolve_fields_applies_weight_sign_flip():
    facts = _facts([_base("PaymentsToAcquirePropertyPlantAndEquipment", 40.0, stmt="CF")])
    resolved = mapping.resolve_fields(facts, "us_gaap")
    assert resolved["CapEx"] == -40.0  # weight -1


def test_resolve_fields_absent_field_is_nan():
    facts = _facts([_base("Revenues", 100.0)])
    resolved = mapping.resolve_fields(facts, "us_gaap")
    assert pd.isna(resolved["Inventories"])
