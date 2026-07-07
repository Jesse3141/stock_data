"""Unit tests for the intermediate fact-row schema and validation helpers."""
import pandas as pd
import pytest

from src.globalfs.schema import (
    FACT_COLUMNS,
    PERIOD_TYPES,
    STMTS,
    empty_fact_frame,
    validate_fact_frame,
    coerce_fact_frame,
    fiscal_year_for,
)


def test_fact_columns_are_the_17_spec_fields():
    assert FACT_COLUMNS == [
        "market", "entity_id", "entity_name", "fiscal_year",
        "period_type", "period_start", "period_end", "stmt",
        "concept", "value", "currency", "consolidated",
        "accounting_standard", "filing_date", "is_amendment",
        "mapped_via_anchor", "source_filing_id",
    ]


def test_empty_fact_frame_has_all_columns_and_zero_rows():
    df = empty_fact_frame()
    assert list(df.columns) == FACT_COLUMNS
    assert len(df) == 0


def _valid_row():
    return {
        "market": "us", "entity_id": "320193", "entity_name": "APPLE INC",
        "fiscal_year": 2023, "period_type": "FY",
        "period_start": "2022-09-25", "period_end": "2023-09-30",
        "stmt": "IS", "concept": "Revenues", "value": 383285000000.0,
        "currency": "USD", "consolidated": True,
        "accounting_standard": "US-GAAP", "filing_date": "2023-11-03",
        "is_amendment": False, "mapped_via_anchor": False,
        "source_filing_id": "us:0000320193-23-000106",
    }


def test_validate_accepts_a_good_frame():
    df = coerce_fact_frame(pd.DataFrame([_valid_row()]))
    validate_fact_frame(df)  # must not raise


def test_validate_rejects_bad_period_type():
    row = _valid_row()
    row["period_type"] = "Q4"  # Q4 is never a valid period_type
    df = pd.DataFrame([row])
    with pytest.raises(ValueError, match="period_type"):
        validate_fact_frame(coerce_fact_frame(df))


def test_validate_rejects_bad_stmt():
    row = _valid_row()
    row["stmt"] = "XX"
    with pytest.raises(ValueError, match="stmt"):
        validate_fact_frame(coerce_fact_frame(pd.DataFrame([row])))


def test_validate_rejects_missing_column():
    df = pd.DataFrame([{k: v for k, v in _valid_row().items() if k != "value"}])
    with pytest.raises(ValueError, match="missing columns"):
        validate_fact_frame(df)


def test_bs_fact_may_have_null_period_start():
    row = _valid_row()
    row["stmt"] = "BS"
    row["period_start"] = None  # balance-sheet facts are instant
    df = coerce_fact_frame(pd.DataFrame([row]))
    validate_fact_frame(df)  # must not raise


def test_period_types_and_stmts_constants():
    assert PERIOD_TYPES == {"FY", "HY", "Q1", "Q2", "Q3"}
    assert STMTS == {"BS", "IS", "CF"}


def test_fiscal_year_for_calendar_year():
    assert fiscal_year_for("2023-01-01", "2023-12-31") == 2023


def test_fiscal_year_for_japan_march_year_end():
    # Toyota FY spans 2023-04-01..2024-03-31: 9 months fall in 2023 -> 2023.
    assert fiscal_year_for("2023-04-01", "2024-03-31") == 2023


def test_fiscal_year_for_us_late_september_year_end():
    # Apple FY2023 spans 2022-09-25..2023-09-30: majority in 2023 -> 2023.
    assert fiscal_year_for("2022-09-25", "2023-09-30") == 2023


def test_fiscal_year_for_exact_split_tie_breaks_to_period_end_year():
    # June-30 year-end: 2023-07-01..2024-06-30 is an exact 6/6 MONTH tie
    # (majority is counted in calendar months, not days) -> year of period_end.
    assert fiscal_year_for("2023-07-01", "2024-06-30") == 2024


def test_validate_rejects_non_numeric_value():
    row = _valid_row()
    row["value"] = "not_a_number"
    with pytest.raises(ValueError, match="numeric"):
        validate_fact_frame(coerce_fact_frame(pd.DataFrame([row])))


def test_validate_rejects_non_iso_dates():
    row = _valid_row()
    row["filing_date"] = "2023-1-5"  # not zero-padded ISO
    with pytest.raises(ValueError, match="filing_date"):
        validate_fact_frame(coerce_fact_frame(pd.DataFrame([row])))


def test_parquet_round_trip(tmp_path):
    from src.globalfs.storage import read_parquet, write_parquet

    df = coerce_fact_frame(pd.DataFrame([_valid_row()]))
    path = write_parquet(df, tmp_path / "facts" / "round_trip.parquet")
    back = read_parquet(path)
    assert list(back.columns) == FACT_COLUMNS
    assert len(back) == 1
