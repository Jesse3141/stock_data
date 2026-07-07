"""Unit tests for the KR OpenDART adapter (fixture-driven; no live API)."""
import json
from pathlib import Path

import pandas as pd
import pytest

from src.globalfs.adapters.kr import finstate_rows_to_facts, REPRT_CODE
from src.globalfs.schema import FACT_COLUMNS, validate_fact_frame

FIX = Path(__file__).parent.parent / "fixtures" / "globalfs" / "kr_finstate_sample.json"


def _sample_rows():
    # Shape mirrors DART fnlttSinglAcntAll rows. Amounts are raw won (strings
    # with commas, as DART returns them). thstrm = current period.
    return [
        {"sj_div": "BS", "account_id": "ifrs-full_Assets", "account_nm": "자산총계",
         "thstrm_amount": "426,621,158,000,000", "currency": "KRW"},
        {"sj_div": "IS", "account_id": "ifrs-full_Revenue", "account_nm": "수익(매출액)",
         "thstrm_amount": "258,935,494,000,000", "currency": "KRW"},
        {"sj_div": "IS", "account_id": "-표준계정과목아님-", "account_nm": "영업이익",
         "thstrm_amount": "6,566,976,000,000", "currency": "KRW"},
    ]


def test_reprt_code_mapping():
    assert REPRT_CODE == {"FY": "11011", "HY": "11012", "Q1": "11013", "Q3": "11014"}


def test_finstate_rows_to_facts_shape_and_ids():
    facts = finstate_rows_to_facts(
        _sample_rows(), corp_code="00126380", entity_name="삼성전자",
        fiscal_year=2023, period_type="FY", consolidated=True,
        filing_date="2024-03-12", source_filing_id="kr:xxx", is_amendment=False,
        period_start="2023-01-01", period_end="2023-12-31",
    )
    assert list(facts.columns) == FACT_COLUMNS
    validate_fact_frame(facts)
    assert (facts["market"] == "kr").all()
    assert (facts["accounting_standard"] == "K-IFRS").all()
    assert (facts["currency"] == "KRW").all()
    # amounts parsed from comma strings to float won
    rev = facts[facts["concept"] == "ifrs-full_Revenue"]["value"].iloc[0]
    assert rev == 258935494000000.0


def test_nonstandard_account_id_uses_account_nm_fallback():
    facts = finstate_rows_to_facts(
        _sample_rows(), corp_code="00126380", entity_name="삼성전자",
        fiscal_year=2023, period_type="FY", consolidated=True,
        filing_date="2024-03-12", source_filing_id="kr:xxx", is_amendment=False,
        period_start="2023-01-01", period_end="2023-12-31",
    )
    # non-standard row keeps a usable concept: the Korean account_nm, prefixed.
    op = facts[facts["concept"] == "krname:영업이익"]
    assert len(op) == 1


def _meta():
    return dict(corp_code="00126380", entity_name="삼성전자", fiscal_year=2023,
                period_type="FY", consolidated=True, filing_date="2024-03-12",
                source_filing_id="kr:xxx", is_amendment=False,
                period_start="2023-01-01", period_end="2023-12-31")


def test_cis_rows_dropped_when_is_present():
    # Filer reports BOTH an IS and a CIS: CIS rows must be dropped, otherwise
    # comprehensive-income lines would shadow/duplicate the income statement.
    rows = [
        {"sj_div": "IS", "account_id": "ifrs-full_Revenue", "account_nm": "수익",
         "thstrm_amount": "100", "currency": "KRW"},
        {"sj_div": "CIS", "account_id": "ifrs-full_ComprehensiveIncome",
         "account_nm": "총포괄손익", "thstrm_amount": "90", "currency": "KRW"},
    ]
    facts = finstate_rows_to_facts(rows, **_meta())
    assert set(facts["concept"]) == {"ifrs-full_Revenue"}


def test_cis_rows_become_is_when_is_absent():
    # Some K-IFRS filers report income ONLY via the comprehensive-income
    # statement: CIS is then mapped to IS-equivalent facts (spec).
    rows = [
        {"sj_div": "CIS", "account_id": "ifrs-full_Revenue", "account_nm": "수익",
         "thstrm_amount": "100", "currency": "KRW"},
    ]
    facts = finstate_rows_to_facts(rows, **_meta())
    assert len(facts) == 1
    assert facts["stmt"].iloc[0] == "IS"


def test_budget_exhausted_raises_budget_exhausted(tmp_path):
    # C1: fetch on a spent budget must raise BudgetExhausted (Task 7 contract),
    # NOT a plain RuntimeError — the ingest loop catches BudgetExhausted
    # specifically to stop cleanly; anything else falls to the generic failure
    # handler, records 'failed', and would quarantine the unprocessed tail.
    from src.globalfs.adapters.kr import KRAdapter
    from src.globalfs.state import BudgetExhausted, IngestState

    state = IngestState(
        "kr", state_path=tmp_path / "kr_ingest.json",
        failures_path=tmp_path / "kr_failures.jsonl", daily_budget=0,
    )
    ad = KRAdapter("dummy-key", state=state, dart=object())
    with pytest.raises(BudgetExhausted):
        ad.fetch(("00126380", 2023, "FY", True))


def test_nan_amount_produces_no_fact_row():
    # I1: rows arriving via DataFrame.to_dict("records") carry float NaN for
    # missing amounts; NaN must be treated like ''/None, not emitted as a fact.
    rows = [
        {"sj_div": "IS", "account_id": "ifrs-full_Revenue", "account_nm": "수익",
         "thstrm_amount": float("nan"), "currency": "KRW"},
        {"sj_div": "IS", "account_id": "ifrs-full_CostOfSales", "account_nm": "매출원가",
         "thstrm_amount": "50", "currency": "KRW"},
    ]
    facts = finstate_rows_to_facts(rows, **_meta())
    assert set(facts["concept"]) == {"ifrs-full_CostOfSales"}


def test_all_blank_rows_return_empty_frame():
    # I2: a payload whose amounts are all blank must return an EMPTY FactFrame
    # (full schema), not raise — raising would record 'failed' and quarantine
    # legitimate thin filings after three retries.
    rows = [
        {"sj_div": "IS", "account_id": "ifrs-full_Revenue", "account_nm": "수익",
         "thstrm_amount": "-", "currency": "KRW"},
        {"sj_div": "BS", "account_id": "ifrs-full_Assets", "account_nm": "자산총계",
         "thstrm_amount": "", "currency": "KRW"},
    ]
    facts = finstate_rows_to_facts(rows, **_meta())
    assert list(facts.columns) == FACT_COLUMNS
    assert len(facts) == 0


def test_blank_is_section_does_not_suppress_cis_fallback():
    # I2 edge: IS rows exist but carry no parseable amounts -> the CIS
    # fallback must still fire (has_is counts parseable IS rows only).
    rows = [
        {"sj_div": "IS", "account_id": "ifrs-full_Revenue", "account_nm": "수익",
         "thstrm_amount": "-", "currency": "KRW"},
        {"sj_div": "CIS", "account_id": "ifrs-full_Revenue", "account_nm": "수익",
         "thstrm_amount": "100", "currency": "KRW"},
    ]
    facts = finstate_rows_to_facts(rows, **_meta())
    assert len(facts) == 1
    assert facts["stmt"].iloc[0] == "IS"
    assert facts["value"].iloc[0] == 100.0


def test_kr_list_filings_expands_registry_grid(tmp_path, monkeypatch):
    # list_filings = universe kr entities x years x {FY,HY,Q1,Q3} x {CFS,OFS}.
    import src.globalfs.registry as registry
    reg_path = tmp_path / "reg.csv"
    registry.append_entities(pd.DataFrame([
        {"global_id": "kr:00126380", "market": "kr", "local_id": "00126380",
         "name": "Samsung", "ticker": "", "sector_code": "", "sector_scheme": ""},
        {"global_id": "us:320193", "market": "us", "local_id": "320193",
         "name": "Apple", "ticker": "", "sector_code": "", "sector_scheme": ""},
    ]), path=reg_path)
    monkeypatch.setattr(registry, "DEFAULT_PATH", reg_path)

    from src.globalfs.adapters.kr import KRAdapter
    ad = KRAdapter.__new__(KRAdapter)   # skip __init__: no API key needed here
    refs = list(ad.list_filings((2022, 2023)))
    # 1 kr entity x 2 years x 4 period types x 2 bases = 16; us entity excluded
    assert len(refs) == 16
    assert ("00126380", 2022, "FY", True) in refs
    assert all(ref[0] == "00126380" for ref in refs)


def test_kr_adapter_uses_the_cli_shared_state(monkeypatch, tmp_path):
    # Guards the two-instance budget bug: the adapter must adopt the state
    # object the CLI passes in, never build a private one (a private instance
    # is never saved -> same-day resume restarts the quota counter and
    # post-quota errors burn retries toward quarantine).
    import sys
    import types
    monkeypatch.setattr("src.globalfs.storage.DATA_ROOT", tmp_path)
    monkeypatch.setitem(sys.modules, "OpenDartReader",
                        lambda api_key: types.SimpleNamespace())  # no network
    from src.globalfs.state import IngestState
    from src.globalfs.adapters.kr import KRAdapter
    st = IngestState("kr", daily_budget=2)
    ad = KRAdapter("dummy-key", state=st)
    assert ad.state is st
    assert st.consume_budget() and st.consume_budget()
    assert not ad.state.consume_budget()   # same counter, now exhausted


@pytest.mark.live
def test_kr_live_single_filing():
    import os
    from src.globalfs.adapters.kr import KRAdapter
    ad = KRAdapter(os.environ["DART_API_KEY"])
    df = ad.fetch(("00126380", 2023, "FY", True))  # Samsung FY2023 consolidated
    assert df is not None and len(df) > 0
    # VERIFY EARLY: amounts are raw won -> Assets should be ~4.2e14, not e11.
    assets = df[df["account_id"] == "ifrs-full_Assets"]["thstrm_amount"].iloc[0]
    assert float(str(assets).replace(",", "")) > 1e14
