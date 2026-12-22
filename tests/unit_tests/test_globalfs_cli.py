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


def test_cli_screen_passes_currency_period_and_maxcat(monkeypatch, capsys):
    import src.globalfs.query as query
    captured = {}

    def fake_screen(filters, **kw):
        captured.update(filters=filters, **kw)
        return pd.DataFrame([{"entity_id": "1"}])

    monkeypatch.setattr(query, "screen", fake_screen)
    from src.globalfs.cli import main
    main(["screen", '{"TotalAssets__gte": 100000000000}',
          "--currency", "JPY", "--period-type", "all", "--max-cat", "5"])
    assert captured["filters"] == {"TotalAssets__gte": 100000000000}
    assert captured["currency"] == "JPY"
    assert captured["period_type"] is None      # 'all' -> include interim
    assert captured["max_cat"] == 5.0


def test_cli_financials_passes_currency(monkeypatch, capsys):
    import src.globalfs.query as query
    captured = {}

    def fake_gf(company, market, years=None, **kw):
        captured.update(company=company, market=market, years=years, **kw)
        return pd.DataFrame([{"entity_id": company}])

    monkeypatch.setattr(query, "get_financials", fake_gf)
    from src.globalfs.cli import main
    main(["financials", "320193", "us", "--currency", "USD"])
    assert captured["company"] == "320193"
    assert captured["market"] == "us"
    assert captured["currency"] == "USD"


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


def test_eu_filing_key_uses_stable_filing_index():
    # FINDING 1(a): EU list_filings yields Filing OBJECTS, not tuples. Its key
    # must be derived from the stable, unique filing_index (also the raw cache
    # name / source_filing_id), never from iterating the object.
    from src.globalfs.adapters.eu import EUAdapter

    class _StubFiling:
        filing_index = "5493001KJTIIGC8Y1R12-2023-12-31-ESEF-CH-0"

    assert EUAdapter().filing_key(_StubFiling()) == \
        "5493001KJTIIGC8Y1R12-2023-12-31-ESEF-CH-0"


def test_default_filing_key_colon_joins_tuple_refs():
    # KR/JP yield scalar tuples; the base default must reproduce the historical
    # colon-joined key so existing state files keep resolving.
    from src.globalfs.adapters.kr import KRAdapter
    ad = KRAdapter.__new__(KRAdapter)          # no API key needed for this call
    assert ad.filing_key(("00126380", 2023, "FY", True)) == "00126380:2023:FY:True"


def test_ingest_loop_keys_via_adapter_not_tuple_unpacking(tmp_path, monkeypatch):
    # FINDING 1(b): CLI-loop seam. A fake adapter yielding a NON-iterable filing
    # ref (like EU's Filing object) must ingest cleanly because the loop keys via
    # adapter.filing_key, not by unpacking the ref. Under the old
    # ":".join(str(x) for x in filing_ref) this raises TypeError before the try
    # block and aborts the whole run.
    monkeypatch.setattr("src.globalfs.storage.DATA_ROOT", tmp_path)
    from src.globalfs import cli
    from src.globalfs.state import IngestState

    class _Ref:                                # not iterable, mimics Filing
        def __init__(self, idx):
            self.filing_index = idx

    class _FakeAdapter:
        def list_filings(self, years, universe):
            yield _Ref("fidx-1")

        def filing_key(self, ref):
            return str(ref.filing_index)

        def fetch(self, ref):
            return pd.DataFrame([dict(
                entity_id="e1", fiscal_year=2023, period_type="FY",
                consolidated=True, stmt="IS", concept="Revenue", value=1.0,
                source_filing_id="eu:fidx-1")])

        def extract_facts(self, payload):
            return payload

    monkeypatch.setattr(cli, "_build_adapter", lambda market, state: _FakeAdapter())
    cli._ingest("eu", (2023, 2023), None)
    st = IngestState("eu")
    assert st.should_skip("fidx-1")            # recorded ok under the stable key
    assert st.outcome_counts().get("ok") == 1


def test_ingest_us_isolates_per_cik_and_resumes(tmp_path, monkeypatch):
    # FINDING 2: US ingest parity. One CIK raising must not abort the run; the
    # failure is recorded in IngestState, siblings still ingest, and a re-run
    # skips the already-succeeded CIKs (only the failed one is retried).
    monkeypatch.setattr("src.globalfs.storage.DATA_ROOT", tmp_path)
    from src.globalfs import cli, registry
    from src.globalfs.adapters import us as us_mod
    from src.globalfs.state import IngestState

    reg = pd.DataFrame({"market": ["us", "us", "us"],
                        "local_id": [1, 2, 3],
                        "name": ["A", "B", "C"]})
    monkeypatch.setattr(registry, "load_registry", lambda: reg)

    calls = []

    def fake_extract(self, cik):
        calls.append(cik)
        if cik == 2:
            raise RuntimeError("boom")
        return pd.DataFrame([dict(
            entity_id=str(cik), fiscal_year=2023, period_type="FY",
            consolidated=True, stmt="IS", concept="Revenue", value=1.0,
            source_filing_id=f"us:{cik}")])

    monkeypatch.setattr(us_mod.USAdapter, "extract_facts_for_cik", fake_extract)

    cli._ingest_us((2023, 2023))
    assert calls == [1, 2, 3]                  # CIK 2 raising did not abort
    st = IngestState("us")
    assert st.outcome_counts().get("ok") == 2
    assert st.outcome_counts().get("failed") == 1
    assert st.should_skip("1") and st.should_skip("3")
    assert not st.should_skip("2")

    calls.clear()
    cli._ingest_us((2023, 2023))               # resume
    assert calls == [2]                        # only the failed CIK retried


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

        def filing_key(self, ref):           # base-default contract (tuple ref)
            return ":".join(str(x) for x in ref)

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


def test_ingest_us_cik_restricts_and_adds_missing_registry_row(tmp_path, monkeypatch):
    # --cik narrows the US loop to the given CIKs; a CIK absent from the
    # registry gets its row built from companies_info.csv and appended.
    monkeypatch.setattr("src.globalfs.storage.DATA_ROOT", tmp_path)
    from src.globalfs import cli, registry
    from src.globalfs.adapters import us as us_mod

    reg_path = tmp_path / "global_companies.csv"
    pd.DataFrame([{"global_id": "us:1", "market": "us", "local_id": "1",
                   "name": "A", "ticker": "AA", "sector_code": "3571",
                   "sector_scheme": "SIC"},
                  {"global_id": "us:2", "market": "us", "local_id": "2",
                   "name": "B", "ticker": "BB", "sector_code": "3571",
                   "sector_scheme": "SIC"}]).to_csv(reg_path, index=False)
    info_path = tmp_path / "companies_info.csv"
    pd.DataFrame([{"cik_str": "9", "ticker": "NEWC", "title": "New Co",
                   "industry": "7372"}]).to_csv(info_path, index=False)
    monkeypatch.setattr(registry, "DEFAULT_PATH", reg_path)
    monkeypatch.setattr(registry, "COMPANIES_INFO_PATH", info_path)

    calls = []

    def fake_extract(self, cik):
        calls.append(cik)
        return pd.DataFrame([dict(
            entity_id=str(cik), fiscal_year=2023, period_type="FY",
            consolidated=True, stmt="IS", concept="Revenue", value=1.0,
            source_filing_id=f"us:{cik}")])

    monkeypatch.setattr(us_mod.USAdapter, "extract_facts_for_cik", fake_extract)

    cli.main(["ingest", "us", "--years", "2023-2023", "--cik", "2,9"])
    assert calls == [2, 9]                     # CIK 1 skipped
    reg = pd.read_csv(reg_path, dtype=str)
    new = reg[reg["global_id"] == "us:9"].iloc[0].to_dict()
    assert new == {"global_id": "us:9", "market": "us", "local_id": "9",
                   "name": "New Co", "ticker": "NEWC", "sector_code": "7372",
                   "sector_scheme": "SIC"}
    assert len(reg) == 3


def test_ingest_us_unknown_cik_raises(tmp_path, monkeypatch):
    from src.globalfs import registry
    reg_path = tmp_path / "global_companies.csv"
    pd.DataFrame(columns=registry.REGISTRY_COLUMNS).to_csv(reg_path, index=False)
    info_path = tmp_path / "companies_info.csv"
    pd.DataFrame(columns=["cik_str", "ticker", "title", "industry"]).to_csv(
        info_path, index=False)
    with pytest.raises(ValueError, match="424242"):
        registry.ensure_us_entities([424242], path=reg_path, info_path=info_path)


def test_ingest_cik_rejected_for_non_us_market():
    from src.globalfs import cli
    with pytest.raises(SystemExit, match="ingest us"):
        cli._ingest("kr", (2023, 2023), None, ciks=[1])


def test_cli_prudence_parses_flags(monkeypatch, capsys):
    import src.prudence_score as ps
    captured = {}

    def fake_compute(ciks, start_date, end_date):
        captured.update(ciks=ciks, start=start_date, end=end_date)
        return pd.DataFrame([{"ticker": "AAPL", "cik": 320193, "composite": 71.25}])

    monkeypatch.setattr(ps, "compute_prudence_scores", fake_compute)
    from src.globalfs.cli import main
    main(["prudence", "--cik", "320193, 789019", "--start", "2023-01-01"])
    assert captured == {"ciks": [320193, 789019], "start": "2023-01-01",
                        "end": "2025-12-31"}
    out = capsys.readouterr().out
    assert "FINANCING PRUDENCE SCORECARD" in out and "COMPOSITE" in out


def test_cli_prudence_requires_sic_or_cik():
    from src.globalfs.cli import main
    with pytest.raises(SystemExit):
        main(["prudence"])


def test_cli_update_calls_secfsdstools(monkeypatch):
    import secfsdstools.update as upd
    called = []
    monkeypatch.setattr(upd, "update", lambda: called.append(True))
    from src.globalfs.cli import main
    main(["update"])
    assert called == [True]
