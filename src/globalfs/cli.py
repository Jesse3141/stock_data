"""globalfs command-line interface.

    python -m src.globalfs ingest <market> --years 2021-2025 [--universe NAME]
    python -m src.globalfs map
    python -m src.globalfs coverage
    python -m src.globalfs retry <market>

The CLI stays thin: ingest orchestrates one market's fetch/extract loop honoring
the ingest state (resume/skip/quarantine) and daily budget; map/coverage delegate
to pipeline; retry requeues non-quarantined failures for the next ingest.
"""
from __future__ import annotations

_MARKETS = ["kr", "jp", "eu", "us"]


def _parse_years(s: str) -> tuple[int, int]:
    a, b = s.split("-")
    return int(a), int(b)


def _ingest(market: str, years: tuple[int, int], universe: str | None) -> None:
    """Orchestrate one market's ingest: list_filings -> (skip via state) ->
    fetch -> extract_facts -> append facts/<market>/<year>.parquet, recording
    every attempted key's outcome (ok/empty/failed) and honoring the daily
    budget. Adapters are constructed here from keys in the env
    (DART_API_KEY / EDINET_API_KEY); per-market wiring lives in each adapter's
    list_filings/fetch/extract_facts.
    """
    from src.globalfs.state import IngestState, BudgetExhausted

    if market == "us":
        _ingest_us(years)
        return

    # ONE IngestState instance per run, shared with the adapter (KR consumes its
    # daily budget through it) so state.save() below persists BOTH the outcome
    # records and the budget counter. Never let the adapter construct a second
    # instance — see KRAdapter.__init__.
    _DAILY_BUDGETS = {"kr": 18000}
    state = IngestState(market, daily_budget=_DAILY_BUDGETS.get(market))
    adapter = _build_adapter(market, state)
    # A universe (named file over the registry) narrows entity ids; list_filings
    # expands the (entity x year x period x basis) request grid. Task 12c
    # provides each market's implementation.
    for filing_ref in adapter.list_filings(years, universe):
        # Key via the adapter, NOT by unpacking filing_ref: KR/JP yield scalar
        # tuples (handled by the base default) but EU yields Filing OBJECTS and
        # overrides filing_key with a stable filing_index. See Adapter.filing_key.
        key = adapter.filing_key(filing_ref)
        if state.should_skip(key):
            continue
        try:
            payload = adapter.fetch(filing_ref)
            if payload is None or _is_empty(payload):
                state.record(key, "empty")   # terminal: company did not file it
                continue
            facts = adapter.extract_facts(payload)
            _append_facts(market, facts)
            state.record(key, "ok")
        except BudgetExhausted:
            # NOT a per-filing failure: this key was never attempted. Stop
            # cleanly; tomorrow's resume re-yields it (no state record written,
            # so it is neither skipped nor counted toward quarantine).
            state.save()
            print(f"{market}: daily budget exhausted; stopping cleanly - "
                  f"re-run tomorrow to resume")
            return
        except Exception as exc:  # per-filing isolation: one break never kills the run
            state.record(key, "failed", reason=_classify_error(exc))
        finally:
            state.save()


def _ingest_us(years: tuple[int, int]) -> None:
    """US bridge: no network. Read the local secfsdstools cache per registry CIK.

    Parity with the KR/JP/EU loop (per-CIK isolation + IngestState resume): one
    CIK raising in extract_facts_for_cik must NOT abort the whole run, and an
    already-succeeded CIK must be skipped on re-run. There is no daily budget or
    'empty' concept here (the data is local), so no BudgetExhausted handling."""
    from src.globalfs.adapters.us import USAdapter
    from src.globalfs.state import IngestState
    from src.globalfs import registry

    reg = registry.load_registry()
    us = reg[reg["market"] == "us"]
    ad = USAdapter()
    state = IngestState("us")
    for local_id in us["local_id"]:
        key = str(local_id)          # the CIK, stringified
        if state.should_skip(key):
            continue
        try:
            facts = ad.extract_facts_for_cik(int(local_id))
            facts = facts[facts["fiscal_year"].between(years[0], years[1])]
            _append_facts("us", facts)
            state.record(key, "ok")
        except Exception as exc:     # per-CIK isolation: one break never kills the run
            state.record(key, "failed", reason=_classify_error(exc))
        finally:
            state.save()


def _append_facts(market: str, facts) -> None:
    import pandas as pd
    from src.globalfs.storage import facts_path, write_parquet, read_parquet

    for year, g in facts.groupby("fiscal_year"):
        path = facts_path(market, int(year))
        if path.exists():
            g = pd.concat([read_parquet(path), g], ignore_index=True)
        g = g.drop_duplicates(
            subset=["entity_id", "fiscal_year", "period_type", "consolidated",
                    "stmt", "concept", "source_filing_id"], keep="last")
        write_parquet(g, path)


def _require_env(var: str, market: str) -> str:
    """A missing API key is an operator error, not a bug: exit with a message
    naming the variable and market instead of a raw KeyError traceback."""
    import os
    val = os.environ.get(var)
    if not val:
        raise SystemExit(f"set {var} environment variable for {market} ingest")
    return val


def _build_adapter(market: str, state):
    """state: the run's shared IngestState — KR consumes its budget via it."""
    if market == "kr":
        from src.globalfs.adapters.kr import KRAdapter
        return KRAdapter(_require_env("DART_API_KEY", "kr"), state=state)
    if market == "jp":
        from src.globalfs.adapters.jp import JPAdapter
        return JPAdapter(_require_env("EDINET_API_KEY", "jp"))
    if market == "eu":
        from src.globalfs.adapters.eu import EUAdapter
        return EUAdapter()
    raise ValueError(market)


def _is_empty(payload) -> bool:
    rows = payload[0] if isinstance(payload, tuple) else payload
    return rows is None or (hasattr(rows, "__len__") and len(rows) == 0)


def _classify_error(exc: Exception) -> str:
    name = type(exc).__name__.lower()
    if "value" in name or "validation" in name:
        return "validation"
    if "parse" in name:
        return "parse"
    return "fetch"


def main(argv: list[str] | None = None) -> None:
    import argparse
    import sys

    from src.globalfs import pipeline

    argv = list(sys.argv[1:] if argv is None else argv)
    p = argparse.ArgumentParser(prog="globalfs")
    sub = p.add_subparsers(dest="cmd", required=True)

    pi = sub.add_parser("ingest")
    pi.add_argument("market")
    pi.add_argument("--years", required=True)
    pi.add_argument("--universe", default=None)

    sub.add_parser("map")
    sub.add_parser("coverage")

    psc = sub.add_parser("screen")
    psc.add_argument("filters", help='JSON filter DSL, e.g. \'{"TotalAssets__gte": 1e11}\'')
    psc.add_argument("--currency", default="USD",
                     help="report currency for numeric comparisons (default USD)")
    psc.add_argument("--period-type", default="FY",
                     help="period filter (default FY; 'all'/'none' includes interim)")
    psc.add_argument("--max-cat", type=float, default=None,
                     help="optional balance-identity quality gate (drops cat > N)")

    pfin = sub.add_parser("financials")
    pfin.add_argument("company")
    pfin.add_argument("market")
    pfin.add_argument("--years", default=None)
    pfin.add_argument("--currency", default=None,
                      help="convert native monetary fields to this currency")

    pr = sub.add_parser("retry")
    pr.add_argument("market")
    pr.add_argument("--reset-empty", action="store_true",
                    help="also reopen terminal 'empty' records (use after "
                         "ingesting a year before all filings had landed)")

    args = p.parse_args(argv)
    if args.cmd == "ingest":
        if args.market not in _MARKETS:
            p.error(f"unknown market {args.market!r}; choose from {sorted(_MARKETS)}")
        _ingest(args.market, _parse_years(args.years), args.universe)
    elif args.cmd == "map":
        pipeline.map_all()
        print("wrote canonical/all.parquet")
    elif args.cmd == "coverage":
        rep = pipeline.coverage_report()
        print(rep.to_string(index=False))
    elif args.cmd == "screen":
        import json
        from src.globalfs import query
        pt = None if str(args.period_type).lower() in ("all", "none", "") \
            else args.period_type
        out = query.screen(json.loads(args.filters), currency=args.currency,
                           period_type=pt, max_cat=args.max_cat)
        print(out.to_string(index=False))
    elif args.cmd == "financials":
        from src.globalfs import query
        years = None
        if args.years:
            lo, hi = _parse_years(args.years)
            years = range(lo, hi + 1)
        out = query.get_financials(args.company, args.market, years,
                                   currency=args.currency)
        print(out.to_string(index=False))
    elif args.cmd == "retry":
        # Requeue only non-quarantined failures; quarantined keys stay skipped.
        # --reset-empty additionally reopens terminal 'empty' records (operator
        # judgement call: the year was ingested before all filings landed).
        from src.globalfs.state import IngestState
        st = IngestState(args.market)
        n = st.reset_retriable_failures()
        n_empty = st.reset_empty() if args.reset_empty else 0
        st.save()
        extra = f" and {n_empty} empty record(s)" if args.reset_empty else ""
        print(f"requeued {n} retriable failure(s){extra} for {args.market}; "
              f"re-run `ingest {args.market}` to replay "
              f"({len(st.quarantined_keys())} quarantined keys untouched)")
