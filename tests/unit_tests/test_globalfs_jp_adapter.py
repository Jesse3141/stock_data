"""Unit tests for the JP edinet-tools adapter (fixture-driven)."""
from pathlib import Path

import pandas as pd
import pytest

from src.globalfs.adapters.jp import raw_facts_to_facts, select_taxonomy
from src.globalfs.schema import FACT_COLUMNS, validate_fact_frame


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
