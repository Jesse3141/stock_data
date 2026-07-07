"""Unit tests for the JP edinet-tools adapter (fixture-driven)."""
import json
from pathlib import Path

import pandas as pd
import pytest

from src.globalfs.adapters.jp import raw_facts_to_facts, select_taxonomy
from src.globalfs.schema import FACT_COLUMNS, validate_fact_frame

FIX = Path(__file__).parent.parent / "fixtures" / "globalfs" / "jp_rawfacts_sample.json"


def _raw_facts():
    # Mirrors edinet-tools raw_facts: concept (prefixed), value, context with
    # start/end dates, decimals scaling already applied by the lib.
    return [
        {"concept": "jppfs_cor:NetSales", "value": 45095325000000.0,
         "context_start": "2023-04-01", "context_end": "2024-03-31",
         "stmt": "IS", "unit": "JPY"},
        {"concept": "jppfs_cor:Assets", "value": 90114296000000.0,
         "context_start": None, "context_end": "2024-03-31",
         "stmt": "BS", "unit": "JPY"},
        # comparative prior-year context -> must be DROPPED (own-period only)
        {"concept": "jppfs_cor:NetSales", "value": 37154298000000.0,
         "context_start": "2022-04-01", "context_end": "2023-03-31",
         "stmt": "IS", "unit": "JPY"},
    ]


def test_select_taxonomy_by_accounting_standard():
    assert select_taxonomy("J-GAAP") == "jppfs"
    assert select_taxonomy("IFRS") == "jpigp"


def test_raw_facts_to_facts_owns_period_only():
    facts = raw_facts_to_facts(
        _raw_facts(), entity_id="E02144", entity_name="TOYOTA MOTOR CORP",
        fiscal_year=2023, period_type="FY", accounting_standard="J-GAAP",
        consolidated=True, filing_date="2024-06-21",
        source_filing_id="jp:S100XXXX", is_amendment=False,
        own_period_start="2023-04-01", own_period_end="2024-03-31",
    )
    assert list(facts.columns) == FACT_COLUMNS
    validate_fact_frame(facts)
    # the 2022-04-01..2023-03-31 NetSales row is dropped
    ns = facts[facts["concept"] == "jppfs_cor:NetSales"]
    assert len(ns) == 1
    assert ns["value"].iloc[0] == 45095325000000.0
    assert (facts["market"] == "jp").all()
    assert (facts["accounting_standard"] == "J-GAAP").all()


def test_raw_facts_to_facts_empty_when_all_comparatives_filtered():
    # I-edge (beyond plan snippet): if every fact is a comparative context, the
    # own-period filter empties recs. pd.DataFrame([]) has no columns, so we
    # must return the full-schema empty frame (mirrors the KR adapter), not
    # crash validate_fact_frame with a column-less frame.
    only_comparatives = [
        {"concept": "jppfs_cor:NetSales", "value": 37154298000000.0,
         "context_start": "2022-04-01", "context_end": "2023-03-31",
         "stmt": "IS", "unit": "JPY"},
    ]
    facts = raw_facts_to_facts(
        only_comparatives, entity_id="E02144", entity_name="TOYOTA MOTOR CORP",
        fiscal_year=2023, period_type="FY", accounting_standard="J-GAAP",
        consolidated=True, filing_date="2024-06-21",
        source_filing_id="jp:S100XXXX", is_amendment=False,
        own_period_start="2023-04-01", own_period_end="2024-03-31",
    )
    assert list(facts.columns) == FACT_COLUMNS
    assert len(facts) == 0


def _meta():
    return dict(entity_id="E02144", entity_name="TOYOTA MOTOR CORP",
                fiscal_year=2023, period_type="FY", accounting_standard="J-GAAP",
                consolidated=True, filing_date="2024-06-21",
                source_filing_id="jp:S100XXXX", is_amendment=False,
                own_period_start="2023-04-01", own_period_end="2024-03-31")


def test_none_value_fact_dropped_not_crash():
    # I1: a nil-valued XBRL fact (routine in EDINET filings) must be dropped,
    # not TypeError-abort the whole filing's extraction (which would record
    # the filing 'failed' and burn retries toward quarantine).
    rows = [
        {"concept": "jppfs_cor:NetSales", "value": None,
         "context_start": "2023-04-01", "context_end": "2024-03-31",
         "stmt": "IS", "unit": "JPY"},
        {"concept": "jppfs_cor:Assets", "value": 90114296000000.0,
         "context_start": None, "context_end": "2024-03-31",
         "stmt": "BS", "unit": "JPY"},
    ]
    facts = raw_facts_to_facts(rows, **_meta())
    assert set(facts["concept"]) == {"jppfs_cor:Assets"}


def test_nan_value_fact_dropped():
    # I1: NaN leaks past validate_fact_frame (it only rejects ALL-null value
    # columns) and would persist into parquet; must be dropped like None.
    rows = [
        {"concept": "jppfs_cor:NetSales", "value": float("nan"),
         "context_start": "2023-04-01", "context_end": "2024-03-31",
         "stmt": "IS", "unit": "JPY"},
        {"concept": "jppfs_cor:Assets", "value": 90114296000000.0,
         "context_start": None, "context_end": "2024-03-31",
         "stmt": "BS", "unit": "JPY"},
    ]
    facts = raw_facts_to_facts(rows, **_meta())
    assert set(facts["concept"]) == {"jppfs_cor:Assets"}
    assert not facts["value"].isna().any()


def test_numeric_string_value_parses():
    # I1: edinet-tools Fact.value is str|float — numeric strings must parse.
    rows = [
        {"concept": "jppfs_cor:NetSales", "value": "45095325000000.0",
         "context_start": "2023-04-01", "context_end": "2024-03-31",
         "stmt": "IS", "unit": "JPY"},
    ]
    facts = raw_facts_to_facts(rows, **_meta())
    assert len(facts) == 1
    assert facts["value"].iloc[0] == 45095325000000.0


def test_missing_concept_fact_skipped():
    # M1: a fact without a "concept" key must be skipped, not KeyError-abort
    # the extraction.
    rows = [
        {"value": 123.0,
         "context_start": "2023-04-01", "context_end": "2024-03-31",
         "stmt": "IS", "unit": "JPY"},
        {"concept": "jppfs_cor:Assets", "value": 90114296000000.0,
         "context_start": None, "context_end": "2024-03-31",
         "stmt": "BS", "unit": "JPY"},
    ]
    facts = raw_facts_to_facts(rows, **_meta())
    assert set(facts["concept"]) == {"jppfs_cor:Assets"}


def test_value_non_finite_dropped():
    # Review-backlog hardening (Task 9 review): a string 'NaN'/'inf' parses to a
    # non-finite float that leaks past validate_fact_frame (it only rejects
    # ALL-null value columns) into parquet. _value must return None for both
    # non-finite floats AND non-finite numeric strings, mirroring eu.py._value.
    from src.globalfs.adapters.jp import _value
    assert _value("NaN") is None
    assert _value("inf") is None
    assert _value("-inf") is None
    assert _value(float("inf")) is None
    assert _value(float("-inf")) is None
    # a finite numeric string still parses
    assert _value("42.0") == 42.0


def test_fixture_roundtrip():
    # Task 13: the on-disk fixture is now the Toyota FYE-2024-03 IFRS golden
    # payload (jpigp_cor:*IFRS concepts, hand-authored from published figures).
    # It carries the full BS (Assets/Liabilities/Equity) + Revenue plus one
    # prior-year comparative that the own-period filter must drop. Uses an IFRS
    # meta (accounting_standard drives the jpigp taxonomy at mapping time).
    ifrs_meta = dict(_meta())
    ifrs_meta["accounting_standard"] = "IFRS"
    raw = json.loads(FIX.read_text(encoding="utf-8"))
    facts = raw_facts_to_facts(raw, **ifrs_meta)
    assert list(facts.columns) == FACT_COLUMNS
    validate_fact_frame(facts)
    # comparative jpigp_cor:RevenueIFRS (2022-04-01..2023-03-31) dropped -> 4 own-period facts
    assert len(facts) == 4
    assert set(facts["concept"]) == {
        "jpigp_cor:RevenueIFRS", "jpigp_cor:AssetsIFRS",
        "jpigp_cor:LiabilitiesIFRS", "jpigp_cor:EquityIFRS"}
    rev = facts[facts["concept"] == "jpigp_cor:RevenueIFRS"]
    assert len(rev) == 1
    assert rev["value"].iloc[0] == 45095325000000.0


@pytest.mark.live
def test_jp_live_raw_facts_context_and_scaling():
    """Spec 'verify early' check for JP (run manually — needs EDINET_API_KEY).

    Confirms two open items against a fetched Toyota annual securities report:
    (1) `raw_facts` is populated and every fact carries a resolvable XBRL context
    identifier (the bag Task 12c resolves to own-period start/end), and
    (2) NetSales lands at the expected magnitude (~4.5e13 JPY for a recent FY),
    proving edinet-tools returns values already scaled to full yen (EDINET's CSV
    export is pre-scaled, so no `decimals` re-scaling is needed on our side).

    DEVIATION FROM PLAN: the plan asked to assert `raw_facts` entries expose a
    non-null `context_end`. The installed edinet-tools (0.7.1) `Fact` dataclass
    exposes `element_id, context_id, value, unit_id` — there is NO `context_end`
    on a Fact; the period is encoded in the `context_id` string (e.g.
    'CurrentYearDuration'). This test asserts non-null `context_id` instead and
    is precisely the surfaced result of the spec's verify-early item: Task 12c's
    fetch must resolve context_id -> start/end dates before feeding
    raw_facts_to_facts.

    Deselected by the `live` marker (pytest.ini `-m "not live"`) when no key.
    """
    import os

    os.environ["EDINET_API_KEY"]  # fail fast if the key is not configured
    import edinet_tools as e

    # Discover Toyota's (ticker 7203) most recent annual Securities Report
    # (doc type code '120'); widen the window to span an annual filing.
    client = e.EdinetClient()
    filings = client.get_company_filings("7203", days_back=400, doc_types=["120"])
    assert filings, "no Securities Report (120) found for Toyota in the window"
    doc_id = filings[0]["docID"]

    report = e.fetch_and_parse(doc_id, "120")

    # (1) raw_facts populated and every fact carries a context identifier.
    assert report.raw_facts, "raw_facts is empty"
    assert all(f.context_id for f in report.raw_facts)

    # (2) NetSales magnitude proves values are already full-yen scaled.
    assert report.net_sales is not None
    assert 1e13 < float(report.net_sales) < 1e14
