"""Unit tests for the Peter Lynch archetype screening layer (screening.py).

Every test builds synthetic canonical-shaped DataFrames in-line — zero file
or network I/O. Loader tests monkeypatch query._load / prices.load_prices
instead of touching real parquet.
"""
import numpy as np
import pandas as pd
import pytest

from src.globalfs import screening


# --------------------------------------------------------------------------- #
# fixtures / helpers
# --------------------------------------------------------------------------- #
def _row(entity_id="e1", market="us", fiscal_year=2022, **kw):
    base = dict(
        entity_id=entity_id, entity_name="ACME CORP", market=market,
        fiscal_year=fiscal_year, period_type="FY", currency="USD",
        Revenue=np.nan, CostOfRevenue=np.nan, GrossProfit=np.nan,
        OperatingExpenses=np.nan, OperatingIncome=np.nan, InterestExpense=np.nan,
        PretaxIncome=np.nan, IncomeTaxExpense=np.nan, NetIncome=np.nan,
        NetIncomeAttributableToParent=np.nan, EPS_basic=np.nan,
        TotalAssets=np.nan, CurrentAssets=np.nan, Cash=np.nan, Inventories=np.nan,
        AccountsReceivable=np.nan, Goodwill=np.nan, Intangibles=np.nan,
        TotalLiabilities=np.nan, CurrentLiabilities=np.nan, LongTermDebt=np.nan,
        ShortTermDebt=np.nan, Equity=np.nan, EquityAttributableToParent=np.nan,
        NonControllingInterest=np.nan, SharesOutstanding=np.nan,
        OCF=np.nan, ICF=np.nan, FinancingCF=np.nan, CapEx=np.nan, DividendsPaid=np.nan,
    )
    base.update(kw)
    return base


def _fin_df(rows):
    return pd.DataFrame(rows)


# --------------------------------------------------------------------------- #
# CAGR helper
# --------------------------------------------------------------------------- #
def test_cagr_normal_case():
    v = screening._cagr_from_pairs([(2020, 100.0), (2021, 110.0), (2022, 121.0)])
    assert v == pytest.approx(0.1, abs=1e-9)


def test_cagr_base_non_positive_is_nan():
    assert pd.isna(screening._cagr_from_pairs([(2020, 0.0), (2021, 10.0)]))
    assert pd.isna(screening._cagr_from_pairs([(2020, -5.0), (2021, 10.0)]))


def test_cagr_latest_non_positive_is_nan():
    # negative latest with positive base would take a fractional root of a
    # negative ratio -> complex number; must be NaN instead
    v = screening._cagr_from_pairs([(2020, 100.0), (2023, -50.0)])
    assert pd.isna(v)
    assert pd.isna(screening._cagr_from_pairs([(2020, 100.0), (2023, 0.0)]))


def test_cagr_single_year_is_nan():
    assert pd.isna(screening._cagr_from_pairs([(2020, 100.0)]))
    assert pd.isna(screening._cagr_from_pairs([(2020, np.nan), (2021, 100.0)]))


# --------------------------------------------------------------------------- #
# compute_metrics: growth
# --------------------------------------------------------------------------- #
def test_ni_cagr_falls_back_to_net_income_when_parent_missing():
    rows = [
        _row(fiscal_year=2020, NetIncome=100.0, NetIncomeAttributableToParent=np.nan),
        _row(fiscal_year=2021, NetIncome=121.0, NetIncomeAttributableToParent=np.nan),
    ]
    m = screening.compute_metrics(_fin_df(rows))
    assert m.iloc[0]["ni_cagr"] == pytest.approx(0.21, abs=1e-9)


def test_ni_cagr_prefers_attributable_to_parent():
    rows = [
        _row(fiscal_year=2020, NetIncome=999.0, NetIncomeAttributableToParent=100.0),
        _row(fiscal_year=2021, NetIncome=999.0, NetIncomeAttributableToParent=121.0),
    ]
    m = screening.compute_metrics(_fin_df(rows))
    assert m.iloc[0]["ni_cagr"] == pytest.approx(0.21, abs=1e-9)


def test_growth_prefers_eps_cagr_over_ni_cagr():
    rows = [
        _row(fiscal_year=2020, EPS_basic=1.0, NetIncome=100.0),
        _row(fiscal_year=2021, EPS_basic=1.5, NetIncome=1000.0),  # wildly different NI growth
    ]
    m = screening.compute_metrics(_fin_df(rows))
    assert m.iloc[0]["growth"] == pytest.approx(m.iloc[0]["eps_cagr"])
    assert m.iloc[0]["growth"] != pytest.approx(m.iloc[0]["ni_cagr"])


def test_growth_falls_back_to_ni_cagr_when_eps_cagr_nan():
    rows = [
        _row(fiscal_year=2020, EPS_basic=np.nan, NetIncome=100.0),
        _row(fiscal_year=2021, EPS_basic=np.nan, NetIncome=121.0),
    ]
    m = screening.compute_metrics(_fin_df(rows))
    assert pd.isna(m.iloc[0]["eps_cagr"])
    assert m.iloc[0]["growth"] == pytest.approx(m.iloc[0]["ni_cagr"])


def test_period_type_filters_to_fy_only():
    rows = [
        _row(fiscal_year=2020, period_type="FY", Revenue=100.0),
        _row(fiscal_year=2021, period_type="Q3", Revenue=99999.0),
        _row(fiscal_year=2021, period_type="FY", Revenue=121.0),
    ]
    m = screening.compute_metrics(_fin_df(rows))
    assert m.iloc[0]["n_years"] == 2
    assert m.iloc[0]["revenue_cagr"] == pytest.approx(0.21, abs=1e-9)


# --------------------------------------------------------------------------- #
# levels/ratios
# --------------------------------------------------------------------------- #
def test_net_cash_per_share():
    rows = [_row(Cash=1000.0, LongTermDebt=200.0, SharesOutstanding=100.0)]
    m = screening.compute_metrics(_fin_df(rows))
    assert m.iloc[0]["net_cash_per_share"] == pytest.approx(8.0)


def test_net_cash_per_share_zero_shares_is_nan():
    rows = [_row(Cash=1000.0, LongTermDebt=200.0, SharesOutstanding=0.0)]
    m = screening.compute_metrics(_fin_df(rows))
    assert pd.isna(m.iloc[0]["net_cash_per_share"])


def test_debt_to_equity_treats_missing_component_as_zero():
    rows = [_row(LongTermDebt=50.0, ShortTermDebt=np.nan, Equity=100.0)]
    m = screening.compute_metrics(_fin_df(rows))
    assert m.iloc[0]["debt_to_equity"] == pytest.approx(0.5)


def test_debt_to_equity_equity_non_positive_is_nan():
    rows = [_row(LongTermDebt=50.0, ShortTermDebt=10.0, Equity=0.0)]
    m = screening.compute_metrics(_fin_df(rows))
    assert pd.isna(m.iloc[0]["debt_to_equity"])

    rows2 = [_row(LongTermDebt=50.0, ShortTermDebt=10.0, Equity=-5.0)]
    m2 = screening.compute_metrics(_fin_df(rows2))
    assert pd.isna(m2.iloc[0]["debt_to_equity"])


def test_debt_to_equity_both_components_missing_is_nan():
    rows = [_row(LongTermDebt=np.nan, ShortTermDebt=np.nan, Equity=100.0)]
    m = screening.compute_metrics(_fin_df(rows))
    assert pd.isna(m.iloc[0]["debt_to_equity"])


def test_interest_coverage_zero_guard():
    rows = [_row(OperatingIncome=100.0, InterestExpense=0.0)]
    m = screening.compute_metrics(_fin_df(rows))
    assert pd.isna(m.iloc[0]["interest_coverage"])

    rows2 = [_row(OperatingIncome=100.0, InterestExpense=25.0)]
    m2 = screening.compute_metrics(_fin_df(rows2))
    assert m2.iloc[0]["interest_coverage"] == pytest.approx(4.0)


def test_margins_revenue_zero_is_nan():
    rows = [_row(Revenue=0.0, GrossProfit=10.0, OperatingIncome=5.0, NetIncome=2.0)]
    m = screening.compute_metrics(_fin_df(rows))
    assert pd.isna(m.iloc[0]["gross_margin"])
    assert pd.isna(m.iloc[0]["operating_margin"])
    assert pd.isna(m.iloc[0]["net_margin"])


def test_margins_normal_case():
    rows = [_row(Revenue=200.0, GrossProfit=100.0, OperatingIncome=50.0, NetIncome=20.0)]
    m = screening.compute_metrics(_fin_df(rows))
    assert m.iloc[0]["gross_margin"] == pytest.approx(0.5)
    assert m.iloc[0]["operating_margin"] == pytest.approx(0.25)
    assert m.iloc[0]["net_margin"] == pytest.approx(0.1)


# --------------------------------------------------------------------------- #
# dividends (stored negative)
# --------------------------------------------------------------------------- #
def test_dividends_negative_storage_handling():
    rows = [
        _row(fiscal_year=2020, DividendsPaid=-10.0),
        _row(fiscal_year=2021, DividendsPaid=-12.0),
        _row(fiscal_year=2022, DividendsPaid=np.nan),
    ]
    m = screening.compute_metrics(_fin_df(rows))
    assert m.iloc[0]["dividend_years"] == 2
    assert pd.isna(m.iloc[0]["dividends_latest"])  # latest FY (2022) has no dividend


def test_dividends_latest_is_positive_outflow_amount():
    rows = [_row(fiscal_year=2022, DividendsPaid=-15.0)]
    m = screening.compute_metrics(_fin_df(rows))
    assert m.iloc[0]["dividends_latest"] == pytest.approx(15.0)
    assert m.iloc[0]["dividend_years"] == 1


# --------------------------------------------------------------------------- #
# cyclical signals (YoY)
# --------------------------------------------------------------------------- #
def test_inventory_and_revenue_yoy_and_outpace():
    rows = [
        _row(fiscal_year=2020, Inventories=100.0, Revenue=1000.0),
        _row(fiscal_year=2021, Inventories=130.0, Revenue=1100.0),
    ]
    m = screening.compute_metrics(_fin_df(rows))
    assert m.iloc[0]["inventory_yoy"] == pytest.approx(0.3)
    assert m.iloc[0]["revenue_yoy"] == pytest.approx(0.1)
    assert m.iloc[0]["inventory_outpace"] == pytest.approx(0.2)


def test_cyclical_signals_nan_below_two_years():
    rows = [_row(fiscal_year=2020, Inventories=100.0, Revenue=1000.0)]
    m = screening.compute_metrics(_fin_df(rows))
    assert pd.isna(m.iloc[0]["inventory_yoy"])
    assert pd.isna(m.iloc[0]["revenue_yoy"])
    assert pd.isna(m.iloc[0]["inventory_outpace"])


# --------------------------------------------------------------------------- #
# price-derived metrics
# --------------------------------------------------------------------------- #
def _prices_df(global_id="us:e1", price=50.0, currency="USD", market_cap=5000.0,
               as_of="2026-07-01"):
    return pd.DataFrame([{
        "global_id": global_id, "ticker": "T", "yf_symbol": "T",
        "price": price, "currency": currency, "market_cap": market_cap,
        "as_of_date": as_of,
    }])


def test_currency_mismatch_nulls_all_price_ratios():
    rows = [
        _row(fiscal_year=2020, currency="USD", EPS_basic=1.0, NetIncome=100.0,
             DividendsPaid=-5.0, Cash=1000.0, LongTermDebt=0.0, SharesOutstanding=100.0),
        _row(fiscal_year=2021, currency="USD", EPS_basic=1.2, NetIncome=120.0,
             DividendsPaid=-5.0, Cash=1000.0, LongTermDebt=0.0, SharesOutstanding=100.0),
    ]
    px = _prices_df(currency="EUR")
    m = screening.compute_metrics(_fin_df(rows), px)
    r = m.iloc[0]
    assert r["currency_mismatch"] == True  # noqa: E712
    assert pd.isna(r["pe"])
    assert pd.isna(r["peg"])
    assert pd.isna(r["div_adj_peg"])
    assert pd.isna(r["dividend_yield"])
    assert r["price_below_net_cash"] == False  # noqa: E712


def test_pe_peg_div_adj_peg_normal_case():
    rows = [
        _row(fiscal_year=2020, currency="USD", EPS_basic=1.0,
             NetIncome=100.0, NetIncomeAttributableToParent=100.0, DividendsPaid=-10.0),
        _row(fiscal_year=2021, currency="USD", EPS_basic=1.2,
             NetIncome=120.0, NetIncomeAttributableToParent=120.0, DividendsPaid=-10.0),
    ]
    # market_cap 1200, earnings(parent) latest = 120 -> pe = 10
    px = _prices_df(market_cap=1200.0, currency="USD")
    m = screening.compute_metrics(_fin_df(rows), px)
    r = m.iloc[0]
    assert r["pe"] == pytest.approx(10.0)
    growth = r["growth"]
    assert r["peg"] == pytest.approx(10.0 / (growth * 100))
    div_yield = r["dividend_yield"]
    assert div_yield == pytest.approx(10.0 / 1200.0)
    assert r["div_adj_peg"] == pytest.approx(10.0 / ((growth + div_yield) * 100))


def test_pe_negative_earnings_is_nan():
    rows = [
        _row(fiscal_year=2020, currency="USD", NetIncome=-50.0, NetIncomeAttributableToParent=-50.0),
        _row(fiscal_year=2021, currency="USD", NetIncome=-60.0, NetIncomeAttributableToParent=-60.0),
    ]
    px = _prices_df(currency="USD")
    m = screening.compute_metrics(_fin_df(rows), px)
    assert pd.isna(m.iloc[0]["pe"])


def test_peg_zero_or_negative_growth_is_nan():
    rows = [
        _row(fiscal_year=2020, currency="USD", EPS_basic=1.0,
             NetIncome=100.0, NetIncomeAttributableToParent=100.0),
        _row(fiscal_year=2021, currency="USD", EPS_basic=1.0,   # flat -> 0 growth
             NetIncome=100.0, NetIncomeAttributableToParent=100.0),
    ]
    px = _prices_df(currency="USD", market_cap=1000.0)
    m = screening.compute_metrics(_fin_df(rows), px)
    assert m.iloc[0]["growth"] == pytest.approx(0.0, abs=1e-9)
    assert pd.isna(m.iloc[0]["peg"])


def test_price_below_net_cash():
    rows = [_row(fiscal_year=2022, currency="USD", Cash=10000.0, LongTermDebt=0.0,
                 SharesOutstanding=100.0)]  # net_cash_per_share = 100
    px_below = _prices_df(currency="USD", price=50.0)
    m_below = screening.compute_metrics(_fin_df(rows), px_below)
    assert m_below.iloc[0]["price_below_net_cash"] == True  # noqa: E712

    px_above = _prices_df(currency="USD", price=150.0)
    m_above = screening.compute_metrics(_fin_df(rows), px_above)
    assert m_above.iloc[0]["price_below_net_cash"] == False  # noqa: E712


def test_no_prices_df_means_no_price_columns():
    rows = [_row()]
    m = screening.compute_metrics(_fin_df(rows), None)
    for c in ["yf_price", "pe", "peg", "currency_mismatch"]:
        assert c not in m.columns


def test_empty_fin_df_returns_empty_with_expected_columns():
    m = screening.compute_metrics(pd.DataFrame(columns=["market", "entity_id", "period_type"]))
    assert m.empty
    assert "growth" in m.columns
    assert "pe" not in m.columns


# --------------------------------------------------------------------------- #
# archetype screens: fast_growers
# --------------------------------------------------------------------------- #
def _metrics_row(**kw):
    base = dict(
        entity_id="e", entity_name="E CORP", market="us", currency="USD",
        latest_fy=2022, n_years=5, eps_cagr=np.nan, ni_cagr=np.nan,
        revenue_cagr=np.nan, growth=np.nan, gross_margin=np.nan,
        operating_margin=np.nan, net_margin=np.nan, net_cash_per_share=np.nan,
        debt_to_equity=np.nan, interest_coverage=np.nan, inventory_yoy=np.nan,
        revenue_yoy=np.nan, inventory_outpace=np.nan, dividend_years=0,
        dividends_latest=np.nan,
    )
    base.update(kw)
    return base


def test_fast_growers_pass_and_fail_gates():
    rows = [
        _metrics_row(entity_id="pass", growth=0.20, debt_to_equity=0.3, n_years=5),
        _metrics_row(entity_id="growth_too_low", growth=0.05, debt_to_equity=0.3),
        _metrics_row(entity_id="growth_too_high", growth=0.50, debt_to_equity=0.3),
        _metrics_row(entity_id="debt_too_high", growth=0.20, debt_to_equity=0.9),
    ]
    m = pd.DataFrame(rows)
    out = screening.fast_growers(m)
    assert list(out["entity_id"]) == ["pass"]


def test_fast_growers_peg_gate_and_nan_peg_kept_with_flag():
    rows = [
        _metrics_row(entity_id="low_peg", growth=0.20, debt_to_equity=0.3, n_years=5),
        _metrics_row(entity_id="high_peg", growth=0.20, debt_to_equity=0.3, n_years=5),
        _metrics_row(entity_id="nan_peg", growth=0.20, debt_to_equity=0.3, n_years=5),
    ]
    m = pd.DataFrame(rows)
    m["peg"] = [0.8, 5.0, np.nan]
    out = screening.fast_growers(m)
    assert set(out["entity_id"]) == {"low_peg", "nan_peg"}
    nan_row = out[out["entity_id"] == "nan_peg"].iloc[0]
    assert "no_pe" in nan_row["flags"].split(";")
    # sorted by peg, NaN last
    assert list(out["entity_id"]) == ["low_peg", "nan_peg"]


def test_fast_growers_few_years_flag():
    rows = [_metrics_row(entity_id="e1", growth=0.20, debt_to_equity=0.3, n_years=2)]
    m = pd.DataFrame(rows)
    out = screening.fast_growers(m)
    assert "few_years" in out.iloc[0]["flags"].split(";")


# --------------------------------------------------------------------------- #
# archetype screens: stalwarts
# --------------------------------------------------------------------------- #
def test_stalwarts_pass_and_fail_gates():
    rows = [
        _metrics_row(entity_id="pass", growth=0.10, dividend_years=3, n_years=5),
        _metrics_row(entity_id="growth_out_of_band", growth=0.30, dividend_years=3),
        _metrics_row(entity_id="no_dividends", growth=0.10, dividend_years=0),
    ]
    m = pd.DataFrame(rows)
    out = screening.stalwarts(m)
    assert list(out["entity_id"]) == ["pass"]


def test_stalwarts_div_adj_peg_gate_and_nan_kept_with_flag():
    rows = [
        _metrics_row(entity_id="low_dap", growth=0.10, dividend_years=3, n_years=5),
        _metrics_row(entity_id="high_dap", growth=0.10, dividend_years=3, n_years=5),
        _metrics_row(entity_id="nan_dap", growth=0.10, dividend_years=3, n_years=5),
    ]
    m = pd.DataFrame(rows)
    m["div_adj_peg"] = [1.0, 3.0, np.nan]
    out = screening.stalwarts(m)
    assert set(out["entity_id"]) == {"low_dap", "nan_dap"}
    nan_row = out[out["entity_id"] == "nan_dap"].iloc[0]
    assert "no_pe" in nan_row["flags"].split(";")


# --------------------------------------------------------------------------- #
# archetype screens: cyclicals
# --------------------------------------------------------------------------- #
def test_cyclicals_inventory_signal_all_states():
    rows = [
        _metrics_row(entity_id="building", inventory_outpace=0.10, debt_to_equity=0.5),
        _metrics_row(entity_id="depleting", inventory_outpace=-0.10, debt_to_equity=0.5),
        _metrics_row(entity_id="stable", inventory_outpace=0.0, debt_to_equity=0.5),
        _metrics_row(entity_id="unknown", inventory_outpace=np.nan, debt_to_equity=0.5),
    ]
    m = pd.DataFrame(rows)
    out = screening.cyclicals(m)
    signals = dict(zip(out["entity_id"], out["inventory_signal"]))
    assert signals["building"] == "building"
    assert signals["depleting"] == "depleting"
    assert signals["stable"] == "stable"
    assert signals["unknown"] == "stable"


def test_cyclicals_pe_note_both_branches():
    rows = [
        _metrics_row(entity_id="peak_risk", debt_to_equity=0.5),
        _metrics_row(entity_id="trough_opportunity", debt_to_equity=0.5),
        _metrics_row(entity_id="mid", debt_to_equity=0.5),
    ]
    m = pd.DataFrame(rows)
    m["pe"] = [5.0, 30.0, 15.0]
    out = screening.cyclicals(m)
    notes = dict(zip(out["entity_id"], out["pe_note"]))
    assert notes["peak_risk"] == "low_pe_peak_risk"
    assert notes["trough_opportunity"] == "high_pe_trough_opportunity"
    assert notes["mid"] == ""


def test_cyclicals_survives_downturn():
    rows = [
        _metrics_row(entity_id="safe", debt_to_equity=0.3),
        _metrics_row(entity_id="risky", debt_to_equity=2.0),
        _metrics_row(entity_id="unknown", debt_to_equity=np.nan),
    ]
    m = pd.DataFrame(rows)
    out = screening.cyclicals(m, max_debt_to_equity=1.0)
    surv = dict(zip(out["entity_id"], out["survives_downturn"]))
    assert surv["safe"] == True  # noqa: E712
    assert surv["risky"] == False  # noqa: E712
    assert surv["unknown"] == False  # noqa: E712


def test_cyclicals_returns_all_rows_sorted_by_inventory_outpace_desc():
    rows = [
        _metrics_row(entity_id="a", inventory_outpace=0.01, debt_to_equity=0.5),
        _metrics_row(entity_id="b", inventory_outpace=0.20, debt_to_equity=0.5),
        _metrics_row(entity_id="c", inventory_outpace=np.nan, debt_to_equity=0.5),
    ]
    m = pd.DataFrame(rows)
    out = screening.cyclicals(m)
    assert len(out) == 3
    assert list(out["entity_id"])[:2] == ["b", "a"]  # NaN sorts last


# --------------------------------------------------------------------------- #
# load_metrics
# --------------------------------------------------------------------------- #
def test_load_metrics_reads_canonical_and_filters_market(monkeypatch, tmp_path):
    from src.globalfs import query as query_mod

    df = _fin_df([
        _row(entity_id="e1", market="us", fiscal_year=2022),
        _row(entity_id="e2", market="jp", fiscal_year=2022),
    ])
    monkeypatch.setattr(query_mod, "_load", lambda: df)

    absent = tmp_path / "no_prices.parquet"
    out = screening.load_metrics(market="us", prices_path=absent)
    assert set(out["market"]) == {"us"}
    assert "pe" not in out.columns  # no price cache -> no price columns


def test_load_metrics_attaches_prices_when_cache_present(monkeypatch, tmp_path):
    from src.globalfs import prices as prices_mod

    from src.globalfs import query as query_mod

    df = _fin_df([_row(entity_id="e1", market="us", fiscal_year=2022, currency="USD")])
    monkeypatch.setattr(query_mod, "_load", lambda: df)

    price_path = tmp_path / "prices.parquet"
    prices_mod.save_prices(_prices_df(global_id="us:e1"), path=price_path)

    out = screening.load_metrics(prices_path=price_path)
    assert "pe" in out.columns
    assert out.iloc[0]["yf_price"] == pytest.approx(50.0)


# --------------------------------------------------------------------------- #
# CLI dispatch: `screen --archetype ...`
# --------------------------------------------------------------------------- #
def test_cli_screen_archetype_dispatches_to_screening(monkeypatch, capsys):
    from src.globalfs.cli import main

    calls = {}

    def fake_load_metrics(market=None, prices_path=None):
        calls["load_metrics"] = market
        return pd.DataFrame([_metrics_row(entity_id="e1", growth=0.2, debt_to_equity=0.3)])

    def fake_fast_growers(m, **kw):
        calls["fast_growers"] = len(m)
        out = m.copy()
        out["flags"] = ""
        out["peg"] = np.nan
        return out

    monkeypatch.setattr(screening, "load_metrics", fake_load_metrics)
    monkeypatch.setattr(screening, "fast_growers", fake_fast_growers)

    main(["screen", "--archetype", "fast_growers", "--market", "us"])

    assert calls["load_metrics"] == "us"
    assert calls["fast_growers"] == 1
    out = capsys.readouterr().out
    assert "e1" in out


def test_cli_screen_archetype_writes_csv_when_out_given(monkeypatch, tmp_path):
    from src.globalfs.cli import main

    def fake_load_metrics(market=None, prices_path=None):
        return pd.DataFrame([_metrics_row(entity_id="e1", growth=0.2, debt_to_equity=0.3)])

    def fake_stalwarts(m, **kw):
        out = m.copy()
        out["flags"] = ""
        return out

    monkeypatch.setattr(screening, "load_metrics", fake_load_metrics)
    monkeypatch.setattr(screening, "stalwarts", fake_stalwarts)

    out_path = tmp_path / "out.csv"
    main(["screen", "--archetype", "stalwarts", "--out", str(out_path)])
    assert out_path.exists()


def test_cli_screen_requires_filters_or_archetype():
    from src.globalfs.cli import main

    with pytest.raises(SystemExit):
        main(["screen"])


def test_cli_screen_generic_dsl_still_works(monkeypatch, capsys):
    # Regression: extending the `screen` subparser for --archetype must not
    # break the pre-existing generic filter-DSL path.
    import src.globalfs.query as query_mod
    from src.globalfs.cli import main

    captured = {}

    def fake_screen(filters, **kw):
        captured.update(filters=filters, **kw)
        return pd.DataFrame([{"entity_id": "1"}])

    monkeypatch.setattr(query_mod, "screen", fake_screen)
    main(["screen", '{"TotalAssets__gte": 100000000000}'])
    assert captured["filters"] == {"TotalAssets__gte": 100000000000}
