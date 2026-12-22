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


# --- screen(): currency normalization, period filter, quality flags ---------


def _rates_krw_usd(tmp_path):
    """ECB parquet with KRW+USD per EUR (12-31 holiday -> falls back to 12-29)."""
    from src.globalfs import fx
    rates = pd.DataFrame([
        {"currency": "KRW", "date": "2023-12-29", "rate": 1400.0},
        {"currency": "USD", "date": "2023-12-29", "rate": 1.08},
    ])
    return fx._write(rates, tmp_path / "r.parquet")


def _canon_mixed(tmp_path, monkeypatch):
    """One USD giant + one KRW small-cap whose NATIVE TotalAssets clears a
    native threshold but whose USD-converted value does not."""
    monkeypatch.setattr("src.globalfs.storage.DATA_ROOT", tmp_path)
    from src.globalfs.storage import canonical_path, write_parquet
    df = pd.DataFrame([
        {"market": "us", "entity_id": "apple", "entity_name": "APPLE INC",
         "fiscal_year": 2023, "period_type": "FY", "consolidated": True,
         "currency": "USD", "period_start": "2023-01-01",
         "period_end": "2023-12-31", "TotalAssets": 3.5e11,
         "AssetsEqLiabEquity_cat": 0},
        {"market": "kr", "entity_id": "smallcap", "entity_name": "TINY KR CO",
         "fiscal_year": 2023, "period_type": "FY", "consolidated": True,
         "currency": "KRW", "period_start": "2023-01-01",
         "period_end": "2023-12-31", "TotalAssets": 1e11,
         "AssetsEqLiabEquity_cat": 0},
    ])
    write_parquet(df, canonical_path())


def test_screen_converts_to_common_currency_before_threshold(tmp_path, monkeypatch):
    # CRITICAL: native-currency mixing. 1e11 KRW (~7.7e7 USD) must NOT clear a
    # 1e11 threshold just because the raw KRW number does; only the USD giant does.
    _canon_mixed(tmp_path, monkeypatch)
    rp = _rates_krw_usd(tmp_path)
    out = query.screen({"TotalAssets__gte": 1e11}, currency="USD", rates_path=rp)
    assert set(out["entity_id"]) == {"apple"}
    assert (out["currency"] == "USD").all()
    assert out.iloc[0]["native_currency"] == "USD"


def test_screen_excludes_interim_rows_by_default(tmp_path, monkeypatch):
    # HIGH: US emits FY only; KR/JP emit FY + interim (HY/Q1/Q3). Default
    # period_type='FY' so a company's cumulative Q1 revenue never ranks beside FY.
    monkeypatch.setattr("src.globalfs.storage.DATA_ROOT", tmp_path)
    from src.globalfs.storage import canonical_path, write_parquet
    base = {"market": "kr", "entity_id": "1", "entity_name": "KR CO",
            "consolidated": True, "currency": "USD", "fiscal_year": 2023,
            "period_start": "2023-01-01", "period_end": "2023-12-31",
            "AssetsEqLiabEquity_cat": 0}
    df = pd.DataFrame([
        {**base, "period_type": "FY", "Revenue": 100.0},
        {**base, "period_type": "Q1", "Revenue": 25.0},
        {**base, "period_type": "HY", "Revenue": 55.0},
    ])
    write_parquet(df, canonical_path())
    out = query.screen({"market": "kr"})              # default period_type='FY'
    assert set(out["period_type"]) == {"FY"}
    assert len(out) == 1
    # opt-in: include interim
    out_all = query.screen({"market": "kr"}, period_type=None)
    assert set(out_all["period_type"]) == {"FY", "Q1", "HY"}


def _canon_quality(tmp_path, monkeypatch):
    monkeypatch.setattr("src.globalfs.storage.DATA_ROOT", tmp_path)
    from src.globalfs.storage import canonical_path, write_parquet
    base = {"market": "us", "fiscal_year": 2023, "period_type": "FY",
            "consolidated": True, "currency": "USD",
            "period_start": "2023-01-01", "period_end": "2023-12-31",
            "TotalAssets": 1e9}
    df = pd.DataFrame([
        {**base, "entity_id": "clean", "entity_name": "CLEAN", "AssetsEqLiabEquity_cat": 0},
        {**base, "entity_id": "badcat", "entity_name": "BADCAT", "AssetsEqLiabEquity_cat": 100},
        {**base, "entity_id": "nanval", "entity_name": "NANVAL", "AssetsEqLiabEquity_cat": None},
    ])
    write_parquet(df, canonical_path())


def test_screen_attaches_quality_flag_warn_not_drop(tmp_path, monkeypatch):
    # HIGH (design: warn-not-drop): low-quality rows stay in output but carry a
    # quality_flag; clean rows carry an empty flag.
    _canon_quality(tmp_path, monkeypatch)
    out = query.screen({"market": "us"})
    flags = dict(zip(out["entity_id"], out["quality_flag"]))
    assert flags["clean"] == ""
    assert "balance_cat_high" in flags["badcat"]
    assert "validation_missing" in flags["nanval"]
    assert set(out["entity_id"]) == {"clean", "badcat", "nanval"}  # nothing dropped


def test_screen_optional_max_cat_gate_drops_low_quality(tmp_path, monkeypatch):
    _canon_quality(tmp_path, monkeypatch)
    out = query.screen({"market": "us"}, max_cat=5)
    assert set(out["entity_id"]) == {"clean"}  # badcat(100) + nanval(NaN) gated out


def test_screen_missing_fx_row_does_not_crash_and_is_flagged(tmp_path, monkeypatch):
    # CRITICAL resilience: a row whose currency has no ECB rate must not crash
    # the batch; it is flagged fx_missing and its monetary value nulled so a
    # native number can't spuriously satisfy a threshold.
    monkeypatch.setattr("src.globalfs.storage.DATA_ROOT", tmp_path)
    from src.globalfs.storage import canonical_path, write_parquet
    rp = _rates_krw_usd(tmp_path)                      # has KRW+USD, NOT JPY
    df = pd.DataFrame([
        {"market": "us", "entity_id": "usd", "entity_name": "USD CO",
         "fiscal_year": 2023, "period_type": "FY", "consolidated": True,
         "currency": "USD", "period_start": "2023-01-01",
         "period_end": "2023-12-31", "TotalAssets": 5e9, "AssetsEqLiabEquity_cat": 0},
        {"market": "jp", "entity_id": "jpy", "entity_name": "JPY CO",
         "fiscal_year": 2023, "period_type": "FY", "consolidated": True,
         "currency": "JPY", "period_start": "2023-01-01",
         "period_end": "2023-12-31", "TotalAssets": 9e11, "AssetsEqLiabEquity_cat": 0},
    ])
    write_parquet(df, canonical_path())
    out = query.screen({}, currency="USD", period_type=None, rates_path=rp)
    flags = dict(zip(out["entity_id"], out["quality_flag"]))
    assert "fx_missing" in flags["jpy"]
    jpy = out[out["entity_id"] == "jpy"].iloc[0]
    assert pd.isna(jpy["TotalAssets"])                 # nulled: can't compare natively
    assert out[out["entity_id"] == "usd"].iloc[0]["TotalAssets"] == pytest.approx(5e9)


def test_get_financials_converts_when_currency_given(tmp_path, monkeypatch):
    # to_currency reachable through get_financials(currency=...).
    monkeypatch.setattr("src.globalfs.storage.DATA_ROOT", tmp_path)
    from src.globalfs.storage import canonical_path, write_parquet
    rp = _rates_krw_usd(tmp_path)
    df = pd.DataFrame([{"market": "kr", "entity_id": "1", "entity_name": "KR CO",
                        "fiscal_year": 2023, "period_type": "FY",
                        "consolidated": True, "currency": "KRW",
                        "period_start": "2023-01-01", "period_end": "2023-12-31",
                        "TotalAssets": 1400.0}])
    write_parquet(df, canonical_path())
    out = query.get_financials("1", "kr", currency="USD", rates_path=rp)
    assert out.iloc[0]["TotalAssets"] == pytest.approx(1400.0 / 1400.0 * 1.08)
    assert out.iloc[0]["currency"] == "USD"


def test_mcp_screen_and_get_financials_accept_currency(monkeypatch):
    # HIGH: currency must flow through the MCP tool surface end-to-end.
    from src.globalfs import mcp_server
    captured = {}
    monkeypatch.setattr(query, "screen",
                        lambda filters, **kw: captured.update(screen=kw) or pd.DataFrame())
    monkeypatch.setattr(query, "get_financials",
                        lambda c, m, y=None, **kw: captured.update(gf=kw) or pd.DataFrame())
    mcp_server.screen({"market": "us"}, currency="JPY", period_type="FY", max_cat=5)
    mcp_server.get_financials("320193", "us", currency="EUR")
    assert captured["screen"]["currency"] == "JPY"
    assert captured["screen"]["max_cat"] == 5
    assert captured["gf"]["currency"] == "EUR"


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


def _registry(tmp_path, monkeypatch):
    from src.globalfs import registry
    path = tmp_path / "global_companies.csv"
    pd.DataFrame([{"global_id": "us:320193", "market": "us", "local_id": "320193",
                   "name": "APPLE INC", "ticker": "AAPL", "sector_code": "3571",
                   "sector_scheme": "SIC"},
                  {"global_id": "us:999", "market": "us", "local_id": "999",
                   "name": "NOT MAPPED", "ticker": "NOPE", "sector_code": "",
                   "sector_scheme": "SIC"}]).to_csv(path, index=False)
    monkeypatch.setattr(registry, "DEFAULT_PATH", path)


def test_get_financials_resolves_ticker_via_registry(tmp_path, monkeypatch):
    _canon(tmp_path, monkeypatch)
    _registry(tmp_path, monkeypatch)
    out = query.get_financials(company="aapl", market="us")
    assert len(out) == 1
    assert out.iloc[0]["entity_id"] == "320193"


def test_get_financials_unknown_ticker_raises(tmp_path, monkeypatch):
    _canon(tmp_path, monkeypatch)
    _registry(tmp_path, monkeypatch)
    with pytest.raises(ValueError, match="matches no entity_id"):
        query.get_financials(company="ZZZZ", market="us")


def test_get_financials_ticker_without_canonical_rows_raises(tmp_path, monkeypatch):
    _canon(tmp_path, monkeypatch)
    _registry(tmp_path, monkeypatch)
    with pytest.raises(ValueError, match="us:999"):
        query.get_financials(company="NOPE", market="us")
