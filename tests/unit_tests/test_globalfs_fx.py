"""Unit tests for FX conversion helpers."""
import pandas as pd
import pytest

from src.globalfs import fx


def _rates():
    # EUR is base (rate 1.0 by convention). Rates = units of currency per EUR.
    return pd.DataFrame([
        {"currency": "USD", "date": "2023-09-29", "rate": 1.0596},
        {"currency": "USD", "date": "2023-09-28", "rate": 1.0561},
        {"currency": "KRW", "date": "2023-09-29", "rate": 1436.5},
        {"currency": "KRW", "date": "2023-09-27", "rate": 1430.0},
    ])


def test_period_end_rate_exact_date(tmp_path):
    rp = fx._write(_rates(), tmp_path / "r.parquet")
    assert fx.period_end_rate("USD", "2023-09-29", rates_path=rp) == pytest.approx(1.0596)


def test_period_end_rate_falls_back_to_prior_business_day(tmp_path):
    # 2023-09-30 is a Saturday: no ECB fixing -> use latest on/before that date.
    rp = fx._write(_rates(), tmp_path / "r.parquet")
    assert fx.period_end_rate("KRW", "2023-09-30", rates_path=rp) == pytest.approx(1436.5)


def test_period_average_rate_over_window(tmp_path):
    rp = fx._write(_rates(), tmp_path / "r.parquet")
    avg = fx.period_average_rate("USD", "2023-09-28", "2023-09-29", rates_path=rp)
    assert avg == pytest.approx((1.0561 + 1.0596) / 2)


def test_convert_uses_period_end_for_bs(tmp_path):
    rp = fx._write(_rates(), tmp_path / "r.parquet")
    # 1,436,500,000 KRW of assets at 2023-09-30 -> EUR via period-end rate
    eur = fx.convert(1_436_500_000, "KRW", "EUR", stmt="BS",
                     period_end="2023-09-30", period_start=None, rates_path=rp)
    assert eur == pytest.approx(1_436_500_000 / 1436.5)


def test_convert_uses_period_average_for_is(tmp_path):
    rp = fx._write(_rates(), tmp_path / "r.parquet")
    avg = (1.0561 + 1.0596) / 2  # differs from the period-end rate (1.0596)
    got = fx.convert(1_000, "USD", "EUR", stmt="IS",
                     period_end="2023-09-29", period_start="2023-09-28",
                     rates_path=rp)
    assert got == pytest.approx(1_000 / avg)
    # Guard: must NOT be the period-end conversion.
    assert abs(got - 1_000 / 1.0596) > 1e-6


def test_convert_cross_rate_goes_via_eur(tmp_path):
    rp = fx._write(_rates(), tmp_path / "r.parquet")
    # KRW -> USD: amount / r_krw * r_usd (both quoted as units per EUR)
    got = fx.convert(1_000_000, "KRW", "USD", stmt="BS",
                     period_end="2023-09-29", period_start=None, rates_path=rp)
    assert got == pytest.approx(1_000_000 / 1436.5 * 1.0596)


def test_convert_raises_on_missing_currency(tmp_path):
    rp = fx._write(_rates(), tmp_path / "r.parquet")
    with pytest.raises(KeyError, match="JPY"):
        fx.period_end_rate("JPY", "2023-09-29", rates_path=rp)
