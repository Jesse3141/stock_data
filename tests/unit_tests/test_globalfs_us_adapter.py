"""Unit tests for the US secfsdstools bridge adapter.

Uses a small recorded joined-data fixture so the test needs no secfsdstools
data on disk and runs in CI. A separate @pytest.mark.live test exercises the
real collector against the local secfsdstools cache.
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
def test_us_adapter_live_against_local_cache():
    from src.globalfs.adapters.us import USAdapter
    facts = USAdapter().extract_facts_for_cik(320193)  # Apple, uses the local SEC cache
    validate_fact_frame(facts)
    assert len(facts) > 0


@pytest.mark.live
def test_us_golden_apple_fy2022_2024_against_local_cache():
    """Golden: Apple 10-K consolidated totals from the local secfsdstools cache
    (~/.secfsdstools.cfg). Deselected by default (needs the cache); locks the real
    FY2022-2024 figures that the segment/qtrs leak used to corrupt — before the
    fix FY2022 Equity resolved to a -3.068B equity component and FY2023/2024
    Revenue to product segments, and only 2/15 US rows balanced.
    """
    from src.globalfs.adapters.us import USAdapter
    facts = USAdapter().extract_facts_for_cik(320193)
    facts = facts[facts["fiscal_year"].between(2022, 2025)]
    canon = mapping.map_facts_to_canonical(facts)
    us = canon[canon["market"] == "us"].set_index("fiscal_year")

    # published Apple 10-K consolidated totals (USD)
    expected = {
        2022: dict(Revenue=394.328e9, TotalAssets=352.755e9, Equity=50.672e9),
        2023: dict(Revenue=383.285e9, Equity=62.146e9),
        2024: dict(Revenue=391.035e9, Equity=56.950e9),
    }
    for fy, fields in expected.items():
        row = us.loc[fy]
        for field, val in fields.items():
            assert row[field] == pytest.approx(val, rel=1e-4), f"{fy} {field}"
        # every Apple FY balances after the fix
        assert row["AssetsEqLiabEquity_cat"] == 0, f"{fy} balance"


# --------------------------------------------------------------------------- #
# Regression lock: segment (dimensional) + qtrs (duration) leak.
#
# The real secfsdstools joined frame carries a `segments` column (dimensional
# member breakdowns reuse the consolidated tag) and a `qtrs` column (Q4 flow
# partials share the annual ddate). default_postloadfilter omits
# NoSegmentInfoRawFilter and never separates durations, so both leak into
# joined_to_facts and the mapping's first-wins picker can grab a decoy. The two
# tests below lock the consolidated-annual value in and would have caught the
# real-data corruption (Apple FY equity coming out as a -3.068B equity
# component, revenue coming out as a product segment) generically.
# --------------------------------------------------------------------------- #
def _joined_sample_with_decoys() -> pd.DataFrame:
    """One filing whose consolidated-annual rows balance exactly, plus decoys
    (same native tag, different value) that must be filtered out:

      * a dimensional Revenue row (segments != '') — product-segment breakdown
      * a Q4-partial Revenue row (qtrs == 1, same ddate as the annual row)
      * a dimensional StockholdersEquity row (equity-components axis member)

    Consolidated truth: Assets 364,980 = Liabilities 308,030 + Equity 56,950
    (Apple FY2024, USD millions). Every decoy would break either the value
    assertions or the balance identity if it leaked.
    """
    base = dict(cik=320193, adsh="0000320193-24-000123", form="10-K",
                fy=2024, fp="FY", filed="20241101", name="APPLE INC", uom="USD")
    # DECOYS ARE LISTED FIRST ON PURPOSE: the mapping picker is first-wins in
    # DataFrame order, so an unfiltered frame would resolve to these wrong
    # values. This makes the canonical/balance assertions genuine regression
    # locks (they fail pre-fix, not just the raw fact-count test).
    rows = [
        # dimensional decoy: iPhone product-segment revenue, SAME tag
        dict(tag="Revenues", value=201183e6, coreg="", report="IS", qtrs=4,
             ddate="20240930",
             segments="ProductOrServiceAxis=IPhoneMember", **base),
        # duration decoy: Q4 partial, SAME tag+ddate but qtrs==1
        dict(tag="Revenues", value=94930e6, coreg="", report="IS", qtrs=1,
             ddate="20240930", segments="", **base),
        # consolidated annual revenue — the truth
        dict(tag="Revenues", value=391035e6, coreg="", report="IS", qtrs=4,
             ddate="20240930", segments="", **base),
        # dimensional decoy: retained-earnings equity component, SAME tag as the
        # consolidated equity total (this is the real -3.068B corruption source)
        dict(tag="StockholdersEquity", value=-3068e6, coreg="", report="BS",
             qtrs=0, ddate="20240930",
             segments="StatementEquityComponentsAxis="
                      "RetainedEarningsMember", **base),
        # consolidated balance sheet (instant, qtrs==0)
        dict(tag="Assets", value=364980e6, coreg="", report="BS", qtrs=0,
             ddate="20240930", segments="", **base),
        dict(tag="Liabilities", value=308030e6, coreg="", report="BS", qtrs=0,
             ddate="20240930", segments="", **base),
        dict(tag="StockholdersEquity", value=56950e6, coreg="", report="BS",
             qtrs=0, ddate="20240930", segments="", **base),
    ]
    return pd.DataFrame(rows)


def test_segment_and_qtrs_decoys_do_not_leak_into_facts():
    """The produced facts keep the consolidated-annual value only; the
    dimensional and Q4-partial decoys are dropped."""
    facts = joined_to_facts(_joined_sample_with_decoys())
    validate_fact_frame(facts)

    rev = facts[facts["concept"] == "Revenues"]
    assert len(rev) == 1                       # decoys dropped
    assert rev["value"].iloc[0] == pytest.approx(391035e6)

    eq = facts[facts["concept"] == "StockholdersEquity"]
    assert len(eq) == 1                        # equity-component decoy dropped
    assert eq["value"].iloc[0] == pytest.approx(56950e6)


def test_decoys_map_to_consolidated_annual_canonical():
    """Canonical mapping selects the consolidated ANNUAL value for every field,
    not the segment/partial decoys."""
    facts = joined_to_facts(_joined_sample_with_decoys())
    canon = mapping.map_facts_to_canonical(facts)
    assert len(canon) == 1
    row = canon.iloc[0]
    assert row["Revenue"] == pytest.approx(391035e6)
    assert row["TotalAssets"] == pytest.approx(364980e6)
    assert row["Equity"] == pytest.approx(56950e6)


def test_balance_identity_holds_after_filtering():
    """Company-agnostic invariant: on the produced canonical rows,
    |Assets - (Liabilities + Equity)| / Assets < 1%. This is the generic
    check that would have caught the segment/qtrs leak."""
    facts = joined_to_facts(_joined_sample_with_decoys())
    canon = mapping.map_facts_to_canonical(facts)
    for _, row in canon.iterrows():
        a, l, e = row["TotalAssets"], row["TotalLiabilities"], row["Equity"]
        assert pd.notna(a) and pd.notna(l) and pd.notna(e)
        assert abs(a - (l + e)) / abs(a) < 0.01
