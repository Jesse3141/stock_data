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


def test_cli_map_invokes_pipeline(monkeypatch, capsys):
    called = {}
    monkeypatch.setattr("src.globalfs.pipeline.map_all", lambda: called.setdefault("map", True) or pd.DataFrame())
    from src.globalfs.cli import main
    main(["map"])
    assert called.get("map")


def test_cli_coverage_prints(monkeypatch, capsys):
    monkeypatch.setattr("src.globalfs.pipeline.coverage_report",
                        lambda: pd.DataFrame([{"market": "us", "canonical_rows": 1,
                                               "mean_coverage": 0.5,
                                               "validation_pass_rate": 1.0}]))
    from src.globalfs.cli import main
    main(["coverage"])
    assert "us" in capsys.readouterr().out


def test_cli_ingest_unknown_market_errors():
    from src.globalfs.cli import main
    with pytest.raises(SystemExit):
        main(["ingest", "zz", "--years", "2021-2025"])


def test_cli_retry_requeues_failures(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr("src.globalfs.storage.DATA_ROOT", tmp_path)
    from src.globalfs.state import IngestState
    st = IngestState("kr")
    st.record("kr:1:2023:FY:CFS", "failed", reason="fetch")
    st.save()
    from src.globalfs.cli import main
    main(["retry", "kr"])
    assert "requeued 1" in capsys.readouterr().out
    st2 = IngestState("kr")
    assert not st2.should_skip("kr:1:2023:FY:CFS")


def test_cli_retry_reset_empty_is_opt_in(tmp_path, monkeypatch, capsys):
    # DISCRIMINATING (review fix 2): a plain retry must NOT reopen terminal
    # 'empty' records; `retry --reset-empty` must; 'ok' records are never
    # reset by either. Without this flag, an operator who ingested a year
    # before all filings landed would lose the late periods forever.
    monkeypatch.setattr("src.globalfs.storage.DATA_ROOT", tmp_path)
    from src.globalfs.state import IngestState
    from src.globalfs.cli import main
    st = IngestState("kr")
    st.record("kr:1:2023:FY:CFS", "empty")
    st.record("kr:2:2023:FY:CFS", "ok")
    st.save()

    main(["retry", "kr"])                          # plain retry
    st2 = IngestState("kr")
    assert st2.should_skip("kr:1:2023:FY:CFS")     # empty stays terminal
    assert st2.should_skip("kr:2:2023:FY:CFS")

    main(["retry", "kr", "--reset-empty"])         # operator-controlled reopen
    out = capsys.readouterr().out
    assert "empty" in out
    st3 = IngestState("kr")
    assert not st3.should_skip("kr:1:2023:FY:CFS")  # empty reopened
    assert st3.should_skip("kr:2:2023:FY:CFS")      # ok never reset


def test_build_adapter_missing_key_raises_friendly_systemexit(monkeypatch):
    # Review fix 4: a bare KeyError traceback is operator-hostile; missing API
    # keys must exit with a message naming the variable and the market.
    from src.globalfs import cli
    monkeypatch.delenv("DART_API_KEY", raising=False)
    with pytest.raises(SystemExit, match="DART_API_KEY"):
        cli._build_adapter("kr", state=None)
    monkeypatch.delenv("EDINET_API_KEY", raising=False)
    with pytest.raises(SystemExit, match="EDINET_API_KEY"):
        cli._build_adapter("jp", state=None)


def test_ingest_budget_exhausted_never_recorded_as_failed(tmp_path, monkeypatch):
    # DISCRIMINATING TEST (Task 7 BudgetExhausted contract): BudgetExhausted
    # subclasses RuntimeError, so the ingest loop's `except BudgetExhausted`
    # MUST precede the generic `except Exception`. An exhausted-budget key was
    # never actually attempted -> it must NOT get a 'failed' record (otherwise
    # resume would burn retries and quarantine a filing it never fetched). A
    # genuine RuntimeError, by contrast, MUST be recorded as 'failed'.
    monkeypatch.setattr("src.globalfs.storage.DATA_ROOT", tmp_path)
    from src.globalfs.state import BudgetExhausted, IngestState
    from src.globalfs import cli

    class _FakeAdapter:
        def __init__(self, exc):
            self._exc = exc

        def list_filings(self, years, universe):
            yield ("e1", 2023, "FY", True)

        def fetch(self, ref):
            raise self._exc

    monkeypatch.setattr(
        cli, "_build_adapter",
        lambda market, state: _FakeAdapter(
            BudgetExhausted("spent") if market == "kr" else RuntimeError("boom")))

    cli._ingest("kr", (2023, 2023), None)      # BudgetExhausted path
    cli._ingest("jp", (2023, 2023), None)      # genuine RuntimeError path

    kr = IngestState("kr")
    assert kr.outcome_counts() == {}                    # nothing recorded at all
    assert not kr.should_skip("e1:2023:FY:True")        # will be re-attempted

    jp = IngestState("jp")
    assert jp.outcome_counts().get("failed") == 1       # genuine error -> failed
    assert not jp.should_skip("e1:2023:FY:True")        # 1 < QUARANTINE_AFTER
