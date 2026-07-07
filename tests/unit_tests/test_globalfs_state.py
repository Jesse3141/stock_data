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


def test_corrupt_state_file_raises_with_path(tmp_path):
    sp = tmp_path / "s.json"
    sp.write_text("{not valid json")   # simulated crash mid-write / truncation
    with pytest.raises(RuntimeError, match=r"s\.json"):
        IngestState("kr", state_path=sp, failures_path=tmp_path / "f.jsonl")


def test_daily_budget_resets_on_new_day(tmp_path, monkeypatch):
    import datetime as real_dt

    from src.globalfs import state as state_mod

    st = IngestState("kr", state_path=tmp_path / "s.json", failures_path=tmp_path / "f.jsonl",
                     daily_budget=2)
    assert st.consume_budget()   # 1
    assert st.consume_budget()   # 2
    assert not st.consume_budget()  # exhausted for today

    class _FakeDate(real_dt.date):
        @classmethod
        def today(cls):
            return real_dt.date.today() + real_dt.timedelta(days=1)

    class _FakeDT:
        date = _FakeDate
        datetime = real_dt.datetime

    monkeypatch.setattr(state_mod, "_dt", _FakeDT)
    assert st.consume_budget()                    # new day -> budget reset
    assert st._data["budget"]["used"] == 1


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


def test_reset_empty_requeues_empty_only(tmp_path):
    # Review fix: 'empty' is terminal, but an operator who ingested a year
    # BEFORE all filings landed would otherwise lose those periods forever
    # (retry only resets 'failed'). reset_empty reopens empty records — and
    # ONLY empty records — for a later re-run.
    st = IngestState("kr", state_path=tmp_path / "s.json", failures_path=tmp_path / "f.jsonl")
    st.record("unfiled", "empty")
    st.record("done", "ok")
    st.record("broken", "failed", reason="fetch")
    n = st.reset_empty()
    assert n == 1
    assert not st.should_skip("unfiled")          # reopened for re-attempt
    assert st.should_skip("done")                 # ok never reset
    assert not st.should_skip("broken")           # failed untouched (still n=1)
    assert st.outcome_counts().get("failed") == 1
