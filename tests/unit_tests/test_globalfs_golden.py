"""Golden-number tests: canonical output vs hand-verified PUBLISHED figures.

Fixture-backed (CI-safe) regression tests for three markets, plus
``@pytest.mark.live`` variants that fetch fresh from the real APIs (deselected
by default via ``-m "not live"``). The fixture numbers are the companies'
PUBLISHED consolidated figures for the named fiscal year; each ``expected``
carries the source line and magnitude so drift fails loudly.

FIXTURE PROVENANCE (IMPORTANT):
    - EU/ASML (eu_asml_xbrljson_sample.json): REAL-RECORDED. Trimmed verbatim
      from the filings.xbrl.org xBRL-JSON of filing
      724500Y6DUVHQD6OXN27-2023-12-31-ESEF-NL-0 (ASML Holding N.V. FY2023,
      English, processed 2024-02-20 14:35:12), downloaded 2026-07-08 via the
      raw JSON:API. Native concept names in mapping/esef.csv were reconciled
      against this payload.
    - KR (Samsung) / JP (Toyota): HAND-AUTHORED from published consolidated
      annual-report figures — DART_API_KEY / EDINET_API_KEY were not available
      in this environment, so recording was impossible. Shaped exactly as the
      real APIs return (KR: DART finstate_all row dicts; JP: edinet-tools
      raw_facts dicts). Concept-name validation vs real payloads remains open.
    - EU/SAP (eu_xbrljson_sample.json): HAND-AUTHORED — and unrecordable:
      filings.xbrl.org hosts ZERO German filings (country=DE count 0;
      Germany's OAM, the Unternehmensregister, does not allow automated
      collection), so SAP SE has an entity record but no filings there.
    Hand-authored balance sheets use the real published Assets = Liabilities
    + Equity totals so ``AssetsEqLiabEquity_cat`` is 0.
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
    # LEI 529900D6BF99LW9R2E68. Assets 68,331 = Liabilities 24,925 + Equity
    # 43,406 (EUR million). NO live variant exists: filings.xbrl.org hosts no
    # German filings (see module docstring), so this fixture stays
    # hand-authored permanently unless another EU source is added.
    assert row["Revenue"] == pytest.approx(31_207e6, rel=1e-6)
    assert row["AssetsEqLiabEquity_cat"] <= 1


# --------------------------------------------------------------------------- #
# EU — ASML Holding N.V. FY2023 (ESEF / IFRS, consolidated) — REAL-RECORDED
# --------------------------------------------------------------------------- #
def _canon_from_asml_fixture():
    from src.globalfs.adapters.eu import xbrl_json_to_facts
    oim = json.loads(
        (FIX / "eu_asml_xbrljson_sample.json").read_text(encoding="utf-8"))
    facts = xbrl_json_to_facts(
        oim, entity_id="724500Y6DUVHQD6OXN27", entity_name="ASML Holding N.V.",
        fiscal_year=2023, filing_date="2024-02-20",
        source_filing_id="eu:724500Y6DUVHQD6OXN27-2023-12-31-ESEF-NL-0",
        is_amendment=False,
        own_duration="2023-01-01/2023-12-31", own_instant="2023-12-31")
    return mapping.map_facts_to_canonical(facts).iloc[0]


def test_golden_asml_fy2023_revenue_and_balance():
    row = _canon_from_asml_fixture()
    # ASML Holding N.V. FY2023 consolidated (IFRS/ESEF). Fixture facts are
    # VERBATIM from filings.xbrl.org filing
    # 724500Y6DUVHQD6OXN27-2023-12-31-ESEF-NL-0 (processed 2024-02-20).
    # Recorded ifrs-full:Revenue = 27,558,500,000 EUR — matches the published
    # FY2023 total net sales of EUR 27,558.5 million exactly.
    # Balance (recorded): Assets 43,078.6 = CurrentLiabilities 16,273.7
    # + NoncurrentLiabilities 10,595.4 + Equity 16,209.5 (EUR million; ASML
    # does not tag total ifrs-full:Liabilities — TotalLiabilities is derived).
    assert row["Revenue"] == pytest.approx(27_558.5e6, rel=1e-6)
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
def test_golden_asml_live(tmp_path):
    """ASML FY2023 straight from filings.xbrl.org (needs network).

    Replaces the former test_golden_sap_live: SAP SE is ABSENT from
    filings.xbrl.org (no German filings at all — see module docstring), so a
    SAP live golden can never pass. ASML (NL) is covered; discovery verified
    live 2026-07-08. Uses PLAIN-STRING filter/sort keys: the client's
    ``Filing.LAST_END_DATE``/``Filing.PROCESSED_TIME`` constants resolve to
    ``attributes.``-dotted names the server rejects ("FilingSchema has no
    attribute attributes"), while plain data-attribute names work.
    """
    import xbrl_filings_api as xf
    from xbrl_filings_api import ScopeFlag
    from src.globalfs.adapters.eu import EUAdapter

    lei = "724500Y6DUVHQD6OXN27"
    filings = xf.get_filings(
        filters={"last_end_date": "2023-12-31"},
        sort="-processed", limit=xf.NO_LIMIT,
        flags=ScopeFlag.GET_ENTITY)
    asml = [f for f in filings
            if (getattr(f.entity, "identifier", None) if f.entity else None) == lei]
    assert asml, f"no ASML FY2023 filing discovered for LEI {lei}"
    ad = EUAdapter()
    ad._names = {lei: "ASML Holding N.V."}
    oim, meta = ad.fetch(asml[0])
    facts = ad.extract_facts((oim, meta))
    row = mapping.map_facts_to_canonical(facts).iloc[0]
    assert row["Revenue"] == pytest.approx(27_558.5e6, rel=1e-3)
    assert row["AssetsEqLiabEquity_cat"] <= 1
