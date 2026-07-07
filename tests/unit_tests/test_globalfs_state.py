"""Unit tests for ingest state / resume."""
import pytest

from src.globalfs.state import IngestState


def test_record_and_should_skip_ok(tmp_path):
    st = IngestState("kr", state_path=tmp_path / "s.json", failures_path=tmp_path / "f.jsonl")
    st.record("kr:1:2023:FY:CFS", "ok")
    st.save()
    st2 = IngestState("kr", state_path=tmp_path / "s.json", failures_path=tmp_path / "f.jsonl")
    assert st2.should_skip("kr:1:2023:FY:CFS")  # ok -> already ingested


def test_empty_is_terminal_and_skipped(tmp_path):
    st = IngestState("kr", state_path=tmp_path / "s.json", failures_path=tmp_path / "f.jsonl")
    st.record("kr:9:2023:FY:CFS", "empty")   # DART status 013: never filed
    assert st.should_skip("kr:9:2023:FY:CFS")


def test_failed_is_retriable_until_quarantine(tmp_path):
    st = IngestState("kr", state_path=tmp_path / "s.json", failures_path=tmp_path / "f.jsonl")
    key = "kr:7:2023:FY:CFS"
    for _ in range(2):
        st.record(key, "failed", reason="fetch")
        assert not st.should_skip(key)          # still retriable
        assert not st.is_quarantined(key)
    st.record(key, "failed", reason="fetch")     # 3rd failure
    assert st.is_quarantined(key)
    assert st.should_skip(key)                    # quarantined -> skip


def test_failures_jsonl_written(tmp_path):
    fp = tmp_path / "f.jsonl"
    st = IngestState("kr", state_path=tmp_path / "s.json", failures_path=fp)
    st.record("kr:7:2023:FY:CFS", "failed", reason="parse")
    lines = fp.read_text().strip().splitlines()
    assert len(lines) == 1
    assert "parse" in lines[0]


def test_daily_budget_blocks_when_exhausted(tmp_path):
    st = IngestState("kr", state_path=tmp_path / "s.json", failures_path=tmp_path / "f.jsonl",
                     daily_budget=2)
    assert st.consume_budget()   # 1
    assert st.consume_budget()   # 2
    assert not st.consume_budget()  # exhausted for today


def test_outcome_counts_for_coverage(tmp_path):
    st = IngestState("kr", state_path=tmp_path / "s.json", failures_path=tmp_path / "f.jsonl")
    st.record("a", "ok"); st.record("b", "empty"); st.record("c", "failed", reason="x")
    counts = st.outcome_counts()
    assert counts == {"ok": 1, "empty": 1, "failed": 1}


def test_reset_retriable_failures_requeues_only_non_quarantined(tmp_path):
    st = IngestState("kr", state_path=tmp_path / "s.json", failures_path=tmp_path / "f.jsonl")
    st.record("retriable", "failed", reason="fetch")          # 1 failure
    for _ in range(3):
        st.record("quarantined", "failed", reason="fetch")     # 3 -> quarantined
    st.record("done", "ok")
    n = st.reset_retriable_failures()
    assert n == 1
    assert not st.should_skip("retriable")        # requeued for next ingest
    assert st.should_skip("quarantined")          # quarantine is sticky
    assert st.should_skip("done")                 # ok untouched
