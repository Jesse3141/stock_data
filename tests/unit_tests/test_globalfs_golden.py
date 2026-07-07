"""Golden-number tests: canonical output vs hand-verified PUBLISHED figures.

Fixture-backed (CI-safe) regression tests for three markets, plus
``@pytest.mark.live`` variants that fetch fresh from the real APIs (deselected
by default via ``-m "not live"``). The fixture numbers are the companies'
PUBLISHED consolidated figures for the named fiscal year; each ``expected``
carries the source line and magnitude so drift fails loudly.

FIXTURE PROVENANCE (IMPORTANT):
    All three fixtures are HAND-AUTHORED from the companies' published
    consolidated annual-report figures, NOT recorded from the live APIs.
    - KR (Samsung) / JP (Toyota): DART_API_KEY / EDINET_API_KEY were not
      available in this environment, so recording was impossible.
    - EU (SAP): filings.xbrl.org was network-reachable, but the installed
      xbrl-filings-api client sends ``attributes.``-prefixed filter/sort
      querystrings that the current server rejects
      ("FilingSchema has no attribute attributes"), so discovery/recording is
      blocked by an upstream API-shape change. Hand-authored for coherence.
    Each fixture is shaped EXACTLY as its real API returns (KR: DART
    finstate_all row dicts; JP: edinet-tools raw_facts dicts; EU: OIM
    xBRL-JSON facts map). Balance sheets use the real published Assets =
    Liabilities + Equity totals so ``AssetsEqLiabEquity_cat`` is 0.
    OPEN ITEM (Task 14): validate the native CONCEPT names against real
    recorded payloads and reconcile mapping/*.csv where they differ.
"""
import json
import os
from pathlib import Path

import pytest

from src.globalfs import mapping

FIX = Path(__file__).parent.parent / "fixtures" / "globalfs"


# --------------------------------------------------------------------------- #
# KR — Samsung Electronics FY2023 (K-IFRS, consolidated)
# --------------------------------------------------------------------------- #
def _canon_from_kr_fixture():
    from src.globalfs.adapters.kr import finstate_rows_to_facts
    rows = json.loads((FIX / "kr_finstate_sample.json").read_text(encoding="utf-8"))
    facts = finstate_rows_to_facts(
        rows, corp_code="00126380", entity_name="Samsung Electronics",
        fiscal_year=2023, period_type="FY", consolidated=True,
        filing_date="2024-03-12", source_filing_id="kr:samsung-2023",
        is_amendment=False,
        period_start="2023-01-01", period_end="2023-12-31")
    return mapping.map_facts_to_canonical(facts).iloc[0]


def test_golden_samsung_fy2023_revenue_and_balance():
    row = _canon_from_kr_fixture()
    # Samsung Electronics FY2023 consolidated (K-IFRS): revenue 258,935,494
    # KRW million (DART rcept 20240312000736 / 55th business year). Assets
    # 455,905,980 = Liabilities 92,228,115 + Equity 363,677,865 (KRW million).
    assert row["Revenue"] == pytest.approx(258935494000000.0, rel=1e-6)
    assert row["AssetsEqLiabEquity_cat"] <= 1


# --------------------------------------------------------------------------- #
# JP — Toyota Motor Corp, fiscal year ended 2024-03-31 (IFRS -> jpigp)
# --------------------------------------------------------------------------- #
def _canon_from_jp_fixture():
    from src.globalfs.adapters.jp import raw_facts_to_facts
    raw = json.loads((FIX / "jp_rawfacts_sample.json").read_text(encoding="utf-8"))
    facts = raw_facts_to_facts(
        raw, entity_id="E02144", entity_name="TOYOTA MOTOR CORP",
        fiscal_year=2023, period_type="FY", accounting_standard="IFRS",
        consolidated=True, filing_date="2024-06-21",
        source_filing_id="jp:toyota-fy2024", is_amendment=False,
        own_period_start="2023-04-01", own_period_end="2024-03-31")
    return mapping.map_facts_to_canonical(facts).iloc[0]


def test_golden_toyota_fye2024_revenue_and_balance():
    row = _canon_from_jp_fixture()
    # Toyota Motor Corp, FY ended 2024-03-31 (fiscal_year 2023), IFRS
    # consolidated: sales revenues 45,095,325 JPY million. Assets 90,114,296
    # = Liabilities 54,874,958 + Equity 35,239,338 (JPY million).
    # TAXONOMY: accounting_standard 'IFRS' + market 'jp' -> jpigp mapping set;
    # every asserted concept (jpigp_cor:*IFRS) has a row in mapping/jpigp.csv.
    assert row["Revenue"] == pytest.approx(45_095_325e6, rel=1e-6)
    assert row["AssetsEqLiabEquity_cat"] <= 1


# --------------------------------------------------------------------------- #
# EU — SAP SE FY2023 (ESEF / IFRS, consolidated)
# --------------------------------------------------------------------------- #
def _canon_from_eu_fixture():
    from src.globalfs.adapters.eu import xbrl_json_to_facts
    oim = json.loads((FIX / "eu_xbrljson_sample.json").read_text(encoding="utf-8"))
    facts = xbrl_json_to_facts(
        oim, entity_id="529900D6BF99LW9R2E68", entity_name="SAP SE",
        fiscal_year=2023, filing_date="2024-02-27",
        source_filing_id="eu:sap-2023", is_amendment=False,
        own_duration="2023-01-01/2023-12-31", own_instant="2023-12-31")
    return mapping.map_facts_to_canonical(facts).iloc[0]


def test_golden_sap_fy2023_revenue_and_balance():
    row = _canon_from_eu_fixture()
    # SAP SE FY2023 consolidated (IFRS): total revenue EUR 31,207 million.
    # LEI 529900D6BF99LW9R2E68 (verify against filings.xbrl.org record).
    # Assets 68,331 = Liabilities 24,925 + Equity 43,406 (EUR million).
    assert row["Revenue"] == pytest.approx(31_207e6, rel=1e-6)
    assert row["AssetsEqLiabEquity_cat"] <= 1


# --------------------------------------------------------------------------- #
# Live variants — fetch fresh from the real APIs (deselected by default).
# --------------------------------------------------------------------------- #
@pytest.mark.live
def test_golden_samsung_live():
    """Samsung FY2023 straight from DART (needs DART_API_KEY)."""
    from src.globalfs.adapters.kr import KRAdapter
    ad = KRAdapter(os.environ["DART_API_KEY"])
    df, _meta = ad.fetch(("00126380", 2023, "FY", True))  # Samsung FY2023 CFS
    from src.globalfs.adapters.kr import finstate_rows_to_facts
    facts = finstate_rows_to_facts(
        df.to_dict("records"), corp_code="00126380",
        entity_name="Samsung Electronics", fiscal_year=2023, period_type="FY",
        consolidated=True, filing_date="2024-03-12",
        source_filing_id="kr:samsung-2023", is_amendment=False,
        period_start="2023-01-01", period_end="2023-12-31")
    row = mapping.map_facts_to_canonical(facts).iloc[0]
    assert row["Revenue"] == pytest.approx(258935494000000.0, rel=1e-3)
    assert row["AssetsEqLiabEquity_cat"] <= 1


@pytest.mark.live
def test_golden_sap_live(tmp_path):
    """SAP FY2023 straight from filings.xbrl.org (needs network).

    NOTE: currently blocked upstream — the installed xbrl-filings-api client
    sends ``attributes.``-prefixed filter/sort querystrings that the live
    server rejects. Kept (deselected) so it starts passing once the client or
    server is realigned; mirrors the existing EU live discovery test.
    """
    import xbrl_filings_api as xf
    from xbrl_filings_api import Filing, ScopeFlag
    from src.globalfs.adapters.eu import EUAdapter

    lei = "529900D6BF99LW9R2E68"
    filings = xf.get_filings(
        filters={Filing.LAST_END_DATE: ["2023-12-31"]},
        sort="-" + Filing.PROCESSED_TIME, limit=xf.NO_LIMIT,
        flags=ScopeFlag.GET_ENTITY)
    sap = [f for f in filings
           if (getattr(f.entity, "identifier", None) if f.entity else None) == lei]
    assert sap, f"no SAP FY2023 filing discovered for LEI {lei}"
    ad = EUAdapter()
    ad._names = {lei: "SAP SE"}
    oim, meta = ad.fetch(sap[0])
    facts = ad.extract_facts((oim, meta))
    row = mapping.map_facts_to_canonical(facts).iloc[0]
    assert row["Revenue"] == pytest.approx(31_207e6, rel=1e-2)
    assert row["AssetsEqLiabEquity_cat"] <= 1
