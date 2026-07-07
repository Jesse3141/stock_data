"""Unit tests for the CSV-driven mapping engine."""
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
