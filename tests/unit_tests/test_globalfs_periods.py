"""Unit tests for reporting-period bounds (src/globalfs/periods.py)."""
from src.globalfs import periods


def test_kr_period_bounds_cumulative_from_fy_start():
    # Interim IS/CF rows are always CUMULATIVE from fiscal-year start (spec), so
    # every period_type's bounds begin Jan 1 of the calendar fiscal year.
    assert periods.kr_period_bounds(2023, "Q1") == ("2023-01-01", "2023-03-31")
    assert periods.kr_period_bounds(2023, "HY") == ("2023-01-01", "2023-06-30")
    assert periods.kr_period_bounds(2023, "Q3") == ("2023-01-01", "2023-09-30")
    assert periods.kr_period_bounds(2023, "FY") == ("2023-01-01", "2023-12-31")


def test_full_year_span_march_year_end():
    # A 12-month fiscal year ending 2024-03-31 spans 2023-04-01..2024-03-31.
    assert periods.full_year_span("2024-03-31") == ("2023-04-01", "2024-03-31")


def test_full_year_span_calendar_year_end():
    assert periods.full_year_span("2023-12-31") == ("2023-01-01", "2023-12-31")
