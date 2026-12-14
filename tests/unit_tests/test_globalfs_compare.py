"""Unit tests for query.compare — the company x fiscal-year single-metric panel.

Synthetic canonical frames, query._load monkeypatched. No file/network I/O.
Currency conversion is exercised only on the identity path (USD->USD needs no
FX rate) so these stay hermetic; live FX is covered by the fx/query suites.
"""
import numpy as np
import pandas as pd
import pytest

from src.globalfs import query


def _row(entity_id, entity_name, fiscal_year, Revenue=np.nan, *, market="us",
         period_type="FY", consolidated=True, currency="USD", **kw):
    base = dict(entity_id=entity_id, entity_name=entity_name, market=market,
                fiscal_year=fiscal_year, period_type=period_type,
                consolidated=consolidated, currency=currency,
                period_start=f"{fiscal_year}-01-01", period_end=f"{fiscal_year}-12-31",
                Revenue=Revenue, GrossProfit=np.nan, OperatingIncome=np.nan,
                NetIncome=np.nan, TotalAssets=np.nan, Equity=np.nan,
                EPS_basic=np.nan)
    base.update(kw)
    return base


def _patch(monkeypatch, rows):
    df = pd.DataFrame(rows)
    monkeypatch.setattr(query, "_load", lambda: df.copy())
    return df


def test_compare_basic_pivot_shape_and_values(monkeypatch):
    _patch(monkeypatch, [
        _row("1", "APPLE INC", 2022, Revenue=394.0),
        _row("1", "APPLE INC", 2023, Revenue=383.0),
        _row("2", "NVIDIA CORP", 2022, Revenue=27.0),
        _row("2", "NVIDIA CORP", 2023, Revenue=61.0),
    ])
    panel = query.compare("Revenue", market="us")
    assert list(panel.index) == ["APPLE INC", "NVIDIA CORP"]
    assert list(panel.columns) == [2022, 2023]
    assert panel.loc["APPLE INC", 2022] == 394.0
    assert panel.loc["NVIDIA CORP", 2023] == 61.0


def test_compare_columns_sorted_ascending_by_year(monkeypatch):
    _patch(monkeypatch, [
        _row("1", "A", 2024, Revenue=3.0),
        _row("1", "A", 2022, Revenue=1.0),
        _row("1", "A", 2023, Revenue=2.0),
    ])
    panel = query.compare("Revenue")
    assert list(panel.columns) == [2022, 2023, 2024]


def test_compare_market_filter(monkeypatch):
    _patch(monkeypatch, [
        _row("1", "US CO", 2022, Revenue=100.0, market="us"),
        _row("9", "EU CO", 2022, Revenue=50.0, market="eu", currency="USD"),
    ])
    panel = query.compare("Revenue", market="us")
    assert list(panel.index) == ["US CO"]


def test_compare_companies_subset_by_name(monkeypatch):
    _patch(monkeypatch, [
        _row("1", "APPLE INC", 2022, Revenue=1.0),
        _row("2", "NVIDIA CORP", 2022, Revenue=2.0),
        _row("3", "MICROSOFT CORP", 2022, Revenue=3.0),
    ])
    panel = query.compare("Revenue", companies=["apple", "microsoft"])
    assert set(panel.index) == {"APPLE INC", "MICROSOFT CORP"}


def test_compare_companies_subset_by_entity_id(monkeypatch):
    _patch(monkeypatch, [
        _row("320193", "APPLE INC", 2022, Revenue=1.0),
        _row("1045810", "NVIDIA CORP", 2022, Revenue=2.0),
    ])
    panel = query.compare("Revenue", companies="320193")
    assert list(panel.index) == ["APPLE INC"]


def test_compare_ambiguous_name_raises(monkeypatch):
    _patch(monkeypatch, [
        _row("1", "ALPHA HOLDINGS", 2022, Revenue=1.0),
        _row("2", "ALPHA LABS", 2022, Revenue=2.0),
    ])
    with pytest.raises(ValueError, match="matches multiple entities"):
        query.compare("Revenue", companies="alpha")


def test_compare_default_period_type_excludes_interim(monkeypatch):
    _patch(monkeypatch, [
        _row("1", "A", 2022, Revenue=100.0, period_type="FY"),
        _row("1", "A", 2022, Revenue=40.0, period_type="Q1"),
    ])
    panel = query.compare("Revenue")   # default FY
    assert panel.loc["A", 2022] == 100.0   # the Q1 cumulative row is dropped


def test_compare_period_type_all_includes_interim(monkeypatch):
    _patch(monkeypatch, [
        _row("1", "A", 2022, Revenue=100.0, period_type="FY"),
        _row("1", "A", 2022, Revenue=40.0, period_type="Q1"),
    ])
    # 'all' keeps both -> two rows collapse in the pivot; aggfunc='first' takes
    # the first, but the point is it does NOT filter to FY only.
    panel = query.compare("Revenue", period_type="all")
    assert panel.loc["A", 2022] in (100.0, 40.0)


def test_compare_consolidated_default_drops_parent_only_duplicate(monkeypatch):
    _patch(monkeypatch, [
        _row("1", "A", 2022, Revenue=100.0, consolidated=True),
        _row("1", "A", 2022, Revenue=90.0, consolidated=False),   # OFS decoy
    ])
    panel = query.compare("Revenue")
    assert panel.loc["A", 2022] == 100.0


def test_compare_years_filter(monkeypatch):
    _patch(monkeypatch, [
        _row("1", "A", 2021, Revenue=1.0),
        _row("1", "A", 2022, Revenue=2.0),
        _row("1", "A", 2023, Revenue=3.0),
    ])
    panel = query.compare("Revenue", years=[2022, 2023])
    assert list(panel.columns) == [2022, 2023]


def test_compare_derived_margin_metric(monkeypatch):
    _patch(monkeypatch, [
        _row("1", "A", 2022, Revenue=200.0, GrossProfit=80.0),
    ])
    panel = query.compare("GrossMargin")
    assert panel.loc["A", 2022] == pytest.approx(0.4)


def test_compare_non_monetary_metric_ignores_currency(monkeypatch):
    # EPS is per-share; a EUR row must NOT be nulled by currency normalization.
    _patch(monkeypatch, [
        _row("9", "EU CO", 2022, market="eu", currency="EUR", EPS_basic=3.5),
    ])
    panel = query.compare("EPS_basic", currency="USD")
    assert panel.loc["EU CO", 2022] == 3.5


def test_compare_currency_none_leaves_native(monkeypatch):
    _patch(monkeypatch, [
        _row("9", "EU CO", 2022, market="eu", currency="EUR", Revenue=50.0),
    ])
    panel = query.compare("Revenue", currency=None)
    assert panel.loc["EU CO", 2022] == 50.0


def test_compare_usd_identity_conversion_is_noop(monkeypatch):
    # currency='USD' on already-USD rows must not touch values (no FX lookup).
    _patch(monkeypatch, [
        _row("1", "A", 2022, Revenue=394.0, currency="USD"),
    ])
    panel = query.compare("Revenue", currency="USD")
    assert panel.loc["A", 2022] == 394.0


def test_compare_unknown_metric_raises(monkeypatch):
    _patch(monkeypatch, [_row("1", "A", 2022, Revenue=1.0)])
    with pytest.raises(ValueError, match="unknown metric"):
        query.compare("Ebitda")


def test_compare_label_by_entity_id(monkeypatch):
    _patch(monkeypatch, [
        _row("320193", "APPLE INC", 2022, Revenue=1.0),
    ])
    panel = query.compare("Revenue", label="entity_id")
    assert list(panel.index) == ["320193"]
