"""Reporting-period bounds for ingest requests.

Interim IS/CF rows are always CUMULATIVE from fiscal-year start (spec), so
every interim period's bounds begin on the fiscal year's first day.
"""
from __future__ import annotations

import datetime as dt

_PERIOD_END_MONTH_DAY = {"Q1": (3, 31), "HY": (6, 30), "Q3": (9, 30), "FY": (12, 31)}


def kr_period_bounds(year: int, period_type: str) -> tuple[str, str]:
    """Cumulative (period_start, period_end) for a DART request, assuming a
    CALENDAR fiscal year (bsns_year = calendar year).

    The overwhelming majority of KR filers use calendar fiscal years. For the
    rare non-calendar filer, the payload's `thstrm_dt` column carries the
    actual dates and kr.fetch prefers those when parseable — these computed
    bounds are the fallback. Documented approximation, not silent.
    """
    m, d = _PERIOD_END_MONTH_DAY[period_type]
    return f"{year}-01-01", f"{year}-{m:02d}-{d:02d}"


def full_year_span(fy_end: str) -> tuple[str, str]:
    """Full 12-month fiscal-year span ending at fy_end (inclusive).

    Used to compute the normative fiscal_year for interim rows: interim rows
    inherit the PARENT fiscal year, so schema.fiscal_year_for must be called
    on the FULL span, never the interim span. Example: fy_end 2024-03-31 ->
    (2023-04-01, 2024-03-31).
    """
    end = dt.date.fromisoformat(fy_end)
    start = end.replace(year=end.year - 1) + dt.timedelta(days=1)
    return start.isoformat(), fy_end
