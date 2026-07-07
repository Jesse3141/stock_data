"""Unit tests for the US secfsdstools bridge adapter.

Uses a small recorded joined-data fixture so the test needs no secfsdstools
data on disk and runs in CI. A separate @pytest.mark.live test exercises the
real collector against small_data/.
"""
from pathlib import Path

import pandas as pd
import pytest

from src.globalfs.adapters.us import joined_to_facts
from src.globalfs.schema import FACT_COLUMNS, validate_fact_frame
from src.globalfs import mapping

FIXTURE = Path(__file__).parent.parent / "fixtures" / "globalfs" / "us_joined_sample.parquet"


def _joined_sample() -> pd.DataFrame:
    # Minimal secfsdstools-joined shape: one Apple 10-K, FY, a few tags.
    return pd.DataFrame([
        # cik, adsh, tag, value, coreg, report(stmt), qtrs, ddate, form, fy, fp, filed, name, uom
        dict(cik=320193, adsh="0000320193-23-000106", tag="Revenues", value=383285e6,
             coreg="", report="IS", qtrs=4, ddate="20230930", form="10-K",
             fy=2023, fp="FY", filed="20231103", name="APPLE INC", uom="USD"),
        dict(cik=320193, adsh="0000320193-23-000106", tag="CostOfRevenue", value=214137e6,
             coreg="", report="IS", qtrs=4, ddate="20230930", form="10-K",
             fy=2023, fp="FY", filed="20231103", name="APPLE INC", uom="USD"),
        dict(cik=320193, adsh="0000320193-23-000106", tag="Assets", value=352583e6,
             coreg="", report="BS", qtrs=0, ddate="20230930", form="10-K",
             fy=2023, fp="FY", filed="20231103", name="APPLE INC", uom="USD"),
        dict(cik=320193, adsh="0000320193-23-000106", tag="Liabilities", value=290437e6,
             coreg="", report="BS", qtrs=0, ddate="20230930", form="10-K",
             fy=2023, fp="FY", filed="20231103", name="APPLE INC", uom="USD"),
        dict(cik=320193, adsh="0000320193-23-000106", tag="StockholdersEquity", value=62146e6,
             coreg="", report="BS", qtrs=0, ddate="20230930", form="10-K",
             fy=2023, fp="FY", filed="20231103", name="APPLE INC", uom="USD"),
    ])


def test_joined_to_facts_produces_valid_fact_frame():
    facts = joined_to_facts(_joined_sample())
    assert list(facts.columns) == FACT_COLUMNS
    validate_fact_frame(facts)
    assert (facts["market"] == "us").all()
    assert (facts["accounting_standard"] == "US-GAAP").all()
    assert (facts["consolidated"]).all()               # coreg == "" -> consolidated
    assert set(facts["period_type"]) == {"FY"}         # US emits FY only
    # BS rows carry null period_start; IS rows carry a duration
    bs = facts[facts["stmt"] == "BS"]
    assert bs["period_start"].isna().all()
    assert (bs["period_end"] == "2023-09-30").all()


def test_us_facts_map_to_canonical_apple_numbers():
    facts = joined_to_facts(_joined_sample())
    canon = mapping.map_facts_to_canonical(facts)
    assert len(canon) == 1
    row = canon.iloc[0]
    assert row["Revenue"] == pytest.approx(383285e6)
    assert row["GrossProfit"] == pytest.approx(383285e6 - 214137e6)
    assert row["TotalAssets"] == pytest.approx(352583e6)
    assert row["AssetsEqLiabEquity_cat"] == 0  # 352583 == 290437 + 62146


def test_normalize_joined_merges_sub_and_renames_stmt():
    """CI-safe shim test: fake JoinedDataBag with the REAL secfsdstools layout
    (numeric 'report' grouping + string 'stmt' codes in pre_num, sub-level
    fields only in sub_df)."""
    from src.globalfs.adapters.us import _normalize_joined

    pre_num = pd.DataFrame([
        dict(adsh="0000320193-23-000106", tag="Revenues", value=1.0, coreg="",
             report=3, stmt="IS", qtrs=4, ddate=20230930, uom="USD"),
        dict(adsh="0000320193-23-000106", tag="Assets", value=2.0, coreg="",
             report=5, stmt="BS", qtrs=0, ddate=20230930, uom="USD"),
    ])
    sub = pd.DataFrame([
        dict(adsh="0000320193-23-000106", cik=320193, name="APPLE INC",
             form="10-K", fy=2023, fp="FY", filed=20231103),
    ])

    class FakeBag:
        def get_pre_num_copy(self):
            return pre_num.copy()

        def get_sub_copy(self):
            return sub.copy()

    df = _normalize_joined(FakeBag())
    assert len(df) == 2                       # row count unchanged by the merge
    assert set(df["report"]) == {"IS", "BS"}  # stmt strings now live in 'report'
    for col in ["cik", "name", "form", "fy", "fp", "filed"]:
        assert col in df.columns              # sub-level fields merged in
    assert (df["cik"] == 320193).all()
    assert (df["fp"] == "FY").all()


def test_fixture_parquet_round_trips():
    """The recorded parquet (int64 ddate/filed, unlike _joined_sample's strings)
    must flow through joined_to_facts — locks in _iso's dual int/str handling."""
    joined = pd.read_parquet(FIXTURE)
    facts = joined_to_facts(joined)
    validate_fact_frame(facts)
    assert len(facts) == 5


@pytest.mark.live
def test_us_adapter_live_against_small_data():
    from src.globalfs.adapters.us import USAdapter
    facts = USAdapter().extract_facts_for_cik(320193)  # Apple, uses small_data/
    validate_fact_frame(facts)
    assert len(facts) > 0
