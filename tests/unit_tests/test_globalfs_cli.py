"""Unit tests for the pipeline map driver and coverage report."""
import pandas as pd
import pytest

from src.globalfs import pipeline
from src.globalfs.adapters.us import joined_to_facts
from src.globalfs.storage import write_parquet, facts_path


def _write_us_facts(tmp_root, monkeypatch):
    # Redirect DATA_ROOT so the test never touches real data/.
    monkeypatch.setattr("src.globalfs.storage.DATA_ROOT", tmp_root)
    rows = pd.DataFrame([
        dict(cik=320193, adsh="a1", tag="Revenues", value=100.0, coreg="", report="IS",
             qtrs=4, ddate=20231230, form="10-K", fy=2023, fp="FY", filed=20240101,
             name="APPLE INC", uom="USD"),
        dict(cik=320193, adsh="a1", tag="Assets", value=500.0, coreg="", report="BS",
             qtrs=0, ddate=20231230, form="10-K", fy=2023, fp="FY", filed=20240101,
             name="APPLE INC", uom="USD"),
    ])
    facts = joined_to_facts(rows)
    write_parquet(facts, facts_path("us", 2023))
    return facts


def test_map_all_writes_canonical(tmp_path, monkeypatch):
    _write_us_facts(tmp_path, monkeypatch)
    canon = pipeline.map_all()
    assert len(canon) == 1
    assert canon.iloc[0]["Revenue"] == 100.0


def test_coverage_report_counts(tmp_path, monkeypatch):
    _write_us_facts(tmp_path, monkeypatch)
    pipeline.map_all()
    rep = pipeline.coverage_report()
    assert rep.loc[rep["market"] == "us", "canonical_rows"].iloc[0] == 1


def test_coverage_report_merges_ingest_state(tmp_path, monkeypatch):
    # The spec's "what am I missing": attempted vs ok vs empty vs failed vs
    # quarantined (from state) alongside mapped/validated (from canonical).
    _write_us_facts(tmp_path, monkeypatch)
    pipeline.map_all()
    from src.globalfs.state import IngestState
    st = IngestState("kr")           # state_path resolves under patched DATA_ROOT
    st.record("kr:1:2023:FY:CFS", "ok")
    st.record("kr:2:2023:FY:CFS", "empty")
    for _ in range(3):
        st.record("kr:3:2023:FY:CFS", "failed", reason="fetch")
    st.save()
    rep = pipeline.coverage_report()
    kr = rep[rep["market"] == "kr"].iloc[0]
    assert kr["attempted"] == 3
    assert kr["ok"] == 1
    assert kr["empty"] == 1
    assert kr["failed"] == 1
    assert kr["quarantined"] == 1
    assert kr["canonical_rows"] == 0   # nothing mapped for kr yet
