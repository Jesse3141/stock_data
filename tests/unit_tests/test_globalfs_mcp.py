"""Unit tests for the query layer backing the MCP tools."""
import pandas as pd
import pytest

from src.globalfs import query


def _canon(tmp_path, monkeypatch):
    monkeypatch.setattr("src.globalfs.storage.DATA_ROOT", tmp_path)
    from src.globalfs.storage import canonical_path, write_parquet
    df = pd.DataFrame([
        {"market": "us", "entity_id": "320193", "entity_name": "APPLE INC",
         "fiscal_year": 2023, "period_type": "FY", "consolidated": True,
         "Revenue": 383285e6, "NetIncome": 97000e6, "TotalAssets": 352583e6,
         "Equity": 62146e6, "coverage_score": 0.9, "AssetsEqLiabEquity_cat": 0,
         "currency": "USD"},
        {"market": "us", "entity_id": "789019", "entity_name": "MICROSOFT",
         "fiscal_year": 2023, "period_type": "FY", "consolidated": True,
         "Revenue": 211915e6, "NetIncome": 72361e6, "TotalAssets": 411976e6,
         "Equity": 206223e6, "coverage_score": 0.95, "AssetsEqLiabEquity_cat": 0,
         "currency": "USD"},
    ])
    write_parquet(df, canonical_path())
    return df


def test_get_financials_by_entity_and_years(tmp_path, monkeypatch):
    _canon(tmp_path, monkeypatch)
    out = query.get_financials(company="320193", market="us", years=[2023])
    assert len(out) == 1
    assert out.iloc[0]["entity_name"] == "APPLE INC"


def test_screen_filters_numeric_and_validation(tmp_path, monkeypatch):
    _canon(tmp_path, monkeypatch)
    out = query.screen({"market": "us", "period_type": "FY",
                        "Equity__gte": 100e9, "AssetsEqLiabEquity_cat__lte": 5})
    assert set(out["entity_id"]) == {"789019"}  # only Microsoft has Equity >= 100B


def test_screen_empty_when_no_match(tmp_path, monkeypatch):
    _canon(tmp_path, monkeypatch)
    out = query.screen({"market": "jp"})
    assert len(out) == 0


def test_with_margins_derives_not_stores():
    # Margins are a QUERY-LAYER derivation (spec: never stored in canonical).
    df = pd.DataFrame([{"Revenue": 200.0, "GrossProfit": 80.0,
                        "OperatingIncome": 40.0, "NetIncome": 20.0}])
    out = query.with_margins(df)
    assert out["GrossMargin"].iloc[0] == pytest.approx(0.40)
    assert out["OperatingMargin"].iloc[0] == pytest.approx(0.20)
    assert out["NetMargin"].iloc[0] == pytest.approx(0.10)


def test_with_margins_null_revenue_gives_null_margins():
    df = pd.DataFrame([{"Revenue": 0.0, "GrossProfit": 5.0,
                        "OperatingIncome": 1.0, "NetIncome": 1.0}])
    out = query.with_margins(df)
    assert out["GrossMargin"].isna().all()


def test_discrete_quarters_derived_from_cumulative():
    # Stored interim rows are CUMULATIVE; discrete quarters derive on demand:
    # Q3d = Q3cum - HYcum, Q4d = FY - Q3cum (Q4 is never stored — spec).
    base = {"market": "kr", "entity_id": "1", "fiscal_year": 2023,
            "consolidated": True, "currency": "KRW"}
    df = pd.DataFrame([
        {**base, "period_type": "HY", "Revenue": 100.0, "OCF": 10.0},
        {**base, "period_type": "Q3", "Revenue": 180.0, "OCF": 18.0},
        {**base, "period_type": "FY", "Revenue": 260.0, "OCF": 30.0},
    ])
    out = query.discrete_quarters(df)
    q3 = out[out["period"] == "Q3d"].iloc[0]
    q4 = out[out["period"] == "Q4d"].iloc[0]
    assert q3["Revenue"] == 80.0 and q3["OCF"] == 8.0
    assert q4["Revenue"] == 80.0 and q4["OCF"] == 12.0
    # HY alone (no Q1 row) cannot produce Q2d; missing inputs -> no row.
    assert "Q2d" not in set(out["period"])


def test_to_currency_converts_bs_at_period_end_rate(tmp_path):
    from src.globalfs import fx
    rates = pd.DataFrame([  # KRW per EUR; 12-31 is a holiday -> falls back to 12-29
        {"currency": "KRW", "date": "2023-12-29", "rate": 1433.66}])
    rp = fx._write(rates, tmp_path / "r.parquet")
    df = pd.DataFrame([{"market": "kr", "entity_id": "1", "fiscal_year": 2023,
                        "period_type": "FY", "consolidated": True,
                        "currency": "KRW", "period_start": "2023-01-01",
                        "period_end": "2023-12-31", "TotalAssets": 1433.66e9,
                        "Revenue": 1433.66e6}])
    out = query.to_currency(df, "EUR", rates_path=rp)
    assert out["TotalAssets"].iloc[0] == pytest.approx(1e9)   # period-end rate
    assert out["Revenue"].iloc[0] == pytest.approx(1e6)       # period-average
    assert out["currency"].iloc[0] == "EUR"


def test_mcp_module_exposes_two_tools():
    from src.globalfs import mcp_server
    names = mcp_server.tool_names()
    assert set(names) == {"get_financials", "screen"}


# --- hardening: JSON-safe records, dedup, input validation, clean errors ----


def test_mcp_records_are_json_safe(tmp_path, monkeypatch):
    # C1: to_dict("records") preserves float NaN -> invalid JSON (RFC 8259).
    # Absent canonical fields must serialize as null, and numpy scalars must
    # not break json.dumps either.
    import json
    from src.globalfs import mcp_server
    monkeypatch.setattr("src.globalfs.storage.DATA_ROOT", tmp_path)
    from src.globalfs.storage import canonical_path, write_parquet
    df = pd.DataFrame([
        {"market": "us", "entity_id": "320193", "entity_name": "APPLE INC",
         "fiscal_year": 2023, "period_type": "FY", "consolidated": True,
         "Revenue": 383285e6, "TotalAssets": None, "currency": "USD"},
        {"market": "us", "entity_id": "789019", "entity_name": "MICROSOFT",
         "fiscal_year": 2023, "period_type": "FY", "consolidated": True,
         "Revenue": None, "TotalAssets": 411976e6, "currency": "USD"},
    ])
    write_parquet(df, canonical_path())

    recs = mcp_server.get_financials("320193", "us")
    json.dumps(recs, allow_nan=False)          # must not raise
    assert recs[0]["TotalAssets"] is None

    recs2 = mcp_server.screen({"market": "us"})
    json.dumps(recs2, allow_nan=False)         # must not raise
    assert recs2[0]["TotalAssets"] is None
    assert recs2[1]["Revenue"] is None


def test_get_financials_blank_company_raises(tmp_path, monkeypatch):
    # I3: empty/blank company would match the whole market.
    _canon(tmp_path, monkeypatch)
    with pytest.raises(ValueError, match="non-empty"):
        query.get_financials(company="   ", market="us")


def test_get_financials_ambiguous_name_raises_listing_matches(tmp_path, monkeypatch):
    # I3: a substring hitting several entities must not silently concatenate
    # mixed companies; the error lists the candidates for disambiguation.
    _canon(tmp_path, monkeypatch)
    with pytest.raises(ValueError) as ei:
        query.get_financials(company="i", market="us")  # APPLE INC + MICROSOFT
    msg = str(ei.value)
    assert "APPLE INC" in msg and "MICROSOFT" in msg
    assert "320193" in msg and "789019" in msg


def test_screen_unknown_op_raises(tmp_path, monkeypatch):
    _canon(tmp_path, monkeypatch)
    with pytest.raises(ValueError, match="gte, lte, gt, lt"):
        query.screen({"Equity__zzz": 1})


def test_screen_unknown_column_raises(tmp_path, monkeypatch):
    _canon(tmp_path, monkeypatch)
    with pytest.raises(ValueError, match="NoSuchCol"):
        query.screen({"NoSuchCol__gte": 1})
    with pytest.raises(ValueError, match="NoSuchCol"):
        query.screen({"NoSuchCol": 1})


def test_missing_canonical_gives_actionable_error(tmp_path, monkeypatch):
    # I4: pyarrow's raw FileNotFoundError is opaque at the MCP boundary.
    monkeypatch.setattr("src.globalfs.storage.DATA_ROOT", tmp_path)
    with pytest.raises(FileNotFoundError, match=r"python -m src\.globalfs map"):
        query.screen({"market": "us"})


def test_discrete_quarters_amended_row_latest_filing_wins():
    # I2: duplicate period_type rows (amendments). Policy: latest filing_date
    # wins, and Q3d/Q4d must both derive from the SAME chosen row (no mixing).
    base = {"market": "kr", "entity_id": "1", "fiscal_year": 2023,
            "consolidated": True}
    df = pd.DataFrame([
        {**base, "period_type": "HY", "filing_date": "2023-08-14", "Revenue": 100.0},
        {**base, "period_type": "Q3", "filing_date": "2023-12-01", "Revenue": 185.0},  # amendment
        {**base, "period_type": "Q3", "filing_date": "2023-11-14", "Revenue": 180.0},  # original, later in frame
        {**base, "period_type": "FY", "filing_date": "2024-03-20", "Revenue": 260.0},
    ])
    out = query.discrete_quarters(df)
    assert (out["period"] == "Q3d").sum() == 1  # one derived row despite dupes
    q3 = out[out["period"] == "Q3d"].iloc[0]
    q4 = out[out["period"] == "Q4d"].iloc[0]
    assert q3["Revenue"] == 85.0   # amended Q3cum 185 - HY 100
    assert q4["Revenue"] == 75.0   # FY 260 - amended Q3cum 185 (same row as Q3d)


def test_discrete_quarters_duplicates_without_filing_date_keep_last():
    # I2 fallback: no filing_date column -> documented keep-last-in-frame-order.
    base = {"market": "kr", "entity_id": "1", "fiscal_year": 2023,
            "consolidated": True}
    df = pd.DataFrame([
        {**base, "period_type": "HY", "Revenue": 100.0},
        {**base, "period_type": "Q3", "Revenue": 180.0},
        {**base, "period_type": "Q3", "Revenue": 185.0},  # last in frame wins
        {**base, "period_type": "FY", "Revenue": 260.0},
    ])
    out = query.discrete_quarters(df)
    assert out[out["period"] == "Q3d"].iloc[0]["Revenue"] == 85.0
    assert out[out["period"] == "Q4d"].iloc[0]["Revenue"] == 75.0


def test_to_currency_skips_rows_with_missing_currency(tmp_path):
    # M6: one NA-currency row must not kill the whole batch; it passes
    # through unconverted.
    from src.globalfs import fx
    rates = pd.DataFrame([
        {"currency": "KRW", "date": "2023-12-29", "rate": 1433.66}])
    rp = fx._write(rates, tmp_path / "r.parquet")
    df = pd.DataFrame([
        {"market": "kr", "entity_id": "1", "fiscal_year": 2023,
         "period_type": "FY", "consolidated": True, "currency": "KRW",
         "period_start": "2023-01-01", "period_end": "2023-12-31",
         "TotalAssets": 1433.66e9},
        {"market": "kr", "entity_id": "2", "fiscal_year": 2023,
         "period_type": "FY", "consolidated": True, "currency": None,
         "period_start": "2023-01-01", "period_end": "2023-12-31",
         "TotalAssets": 5.0e9},
    ])
    out = query.to_currency(df, "EUR", rates_path=rp)
    assert out["TotalAssets"].iloc[0] == pytest.approx(1e9)   # converted
    assert out["currency"].iloc[0] == "EUR"
    assert out["TotalAssets"].iloc[1] == pytest.approx(5.0e9)  # untouched
    assert pd.isna(out["currency"].iloc[1])                    # not stamped EUR
