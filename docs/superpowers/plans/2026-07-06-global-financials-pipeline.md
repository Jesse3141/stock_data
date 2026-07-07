# Global Financials Pipeline Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a resumable, multi-market (Korea, Japan, EU, US) financial-statement ingestion pipeline under `src/globalfs/` that normalizes native XBRL facts into one comparable ~30-column canonical parquet table, exposed through a Python library and a thin 2-tool read-only MCP layer.

**Architecture:** Per-market adapters download filings and emit an identical 17-field intermediate "fact row" (native concept preserved); a declarative CSV-driven mapping engine converts facts into a fixed canonical schema (one row per entity/fiscal_year/period_type/consolidated); each stage persists to parquet so downstream stages re-run without re-downloading. Data flows one direction only: `raw cache → fact parquet → canonical parquet`. Adapters know nothing about the canonical schema; the mapping layer knows nothing about APIs.

**Tech Stack:** Python 3.11, pandas ≥2.2, pyarrow ≥16 (parquet), pytest (new to repo), `secfsdstools` (US bridge, already a dep), `OpenDartReader` (Korea), `edinet-tools` (Japan, pinned — alpha), `xbrl-filings-api` (EU discovery) + an own xBRL-JSON extractor, ECB daily reference rates (FX). MCP via the Python MCP SDK at the very end.

---

## Orientation for a zero-context developer

Read this once before Task 1. You do not need to read the whole codebase.

**What already exists and you will imitate:**
- `src/sector_utils.py` — module style: module-level `_cache` globals, `Path(__file__).parent.parent / "knowledge"` to locate data, small pure functions with docstrings. Copy this style.
- `tests/unit_tests/test_sector_utils.py` — current "tests" are `print`-based `if __name__ == "__main__"` scripts, NOT pytest. **We are upgrading to real pytest** (Task 1). New tests use `assert` and `def test_*` functions with no `print`.
- `src/prudence_score.py` — shows the secfsdstools call pattern (`CompanyReportCollector` → `default_postloadfilter` → `.join()` → `.present(Standardizer())`). Task 4 (US bridge) reuses exactly this collector chain but stops **before** `.present()` (we want joined pre-standardizer data).
- `Makefile` — targets shell out to `python src/NN_name.py`. We add `globalfs-*` targets that call `python -m globalfs ...`.
- `environment.yml` — pip-based deps under a conda env named `secfsd`. New deps get added here, each in its own commit step.

**Repo conventions (from CLAUDE.md):**
- Data lives in `knowledge/` (reference CSVs) and `small_data/` (14 quarters of SEC data, 2022Q1–2025Q2, already present via Git LFS — the US adapter uses this, no download needed).
- `.secfsdstools.cfg` already points secfsdstools at `./small_data/`. US bridge works offline immediately.

**Key vocabulary (from the spec — memorize):**
- **Fact row** = one native XBRL fact in a 17-column intermediate shape, identical across all markets.
- **Canonical row** = one normalized company-period: `(entity, fiscal_year, period_type, consolidated)` → ~30 columns.
- **period_type** ∈ `{FY, HY, Q1, Q2, Q3}`. **Q4 is never a period_type** (absorbed into FY). Korea emits Q1/Q3+HY, Japan HY, EU/US FY only.
- **Interim IS/CF rows are always cumulative** from fiscal-year start. Discrete quarters are a *query-layer derivation*, never stored.
- **Own-period only:** adapters emit only the report's own reporting-period facts; comparative prior-year columns in a filing are dropped.
- **Dedup rule:** on a duplicate canonical key, the whole latest-`filing_date` filing wins — resolved per canonical row, never mixing amended + original figures in one row.
- **mapped_via_anchor:** EU-only flag; a fact resolved from an extension tag via anchoring to a core IFRS concept. Used only when the core concept is absent; screens can exclude it.

**Storage layout (create lazily, never commit data):**
```
data/globalfs/
  raw/{market}/...               # cached downloads, never re-fetched
  facts/{market}/{year}.parquet  # intermediate fact rows
  canonical/all.parquet          # single canonical table, all markets
  fx/ecb_rates.parquet           # ECB daily reference rates, keyed (currency, date)
  state/{market}_ingest.json     # attempted request keys + outcomes, resume points
  state/{market}_failures.jsonl  # per-filing failures for retry/quarantine
```
Add `data/` to `.gitignore` in Task 1.

**Golden rules for this plan:**
- TDD: every task writes the failing test first, watches it fail, then implements.
- DRY: shared logic (fact schema, dedup, parquet IO) lives in one module and is imported, never copy-pasted into adapters.
- YAGNI: pandas + pyarrow only. No DuckDB, no DB server, no async until a task explicitly needs it. Derivations and sums live in Python derivation rules, never in the mapping CSV.
- Frequent commits: each task ends with a conventional-commit step. Never batch tasks into one commit.
- All commands below assume `conda activate secfsd` and cwd = repo root (`C:\Users\Jesse\Documents\Repos\edgar_api`).
- **Shell:** the repo lives on Windows — run every shell command in this plan under **Git Bash** (not cmd/PowerShell). Env-prefix invocations like `DART_API_KEY=... pytest -m live` and the `python - <<'PY'` heredocs are Bash syntax and will fail in PowerShell.

**Package layout being built (`src/globalfs/`):**
```
src/globalfs/
  __init__.py
  schema.py            # Task 2  — fact-row schema + validation helpers
  mapping.py           # Task 3  — CSV mapping load, priority, weight, derivation, canonical assembly, validation
  fx.py                # Task 5  — ECB rates parquet, period-end/period-average lookup
  registry.py          # Task 6  — knowledge/global_companies.csv builder + universe files
  state.py             # Task 7  — ingest state/resume, failures, quarantine, retry
  periods.py           # Task 12c — reporting-period bounds (KR cumulative interims, JP FY spans)
  storage.py           # Task 2  — parquet read/write path helpers (shared)
  adapters/
    __init__.py
    base.py            # Task 4  — Adapter ABC (list_filings/fetch/extract_facts)
    us.py              # Task 4  — secfsdstools bridge (FULL implementation)
    kr.py              # Task 8  — OpenDartReader (skeleton)
    jp.py              # Task 9  — edinet-tools (skeleton)
    eu.py              # Task 10 — xbrl-filings-api + own xBRL-JSON extractor (skeleton)
  pipeline.py          # Task 12 — map driver + coverage report
  cli.py               # Task 12 — python -m globalfs ... (incl. per-market ingest wiring, Task 12c)
  __main__.py          # Task 12 — entry point
  query.py             # Task 14 — read-only queries + derived metrics (margins, discrete quarters, FX)
  mcp_server.py        # Task 14 — 2 read-only MCP tools
mapping/                          # declarative CSVs (Task 3 seeds us_gaap; Task 11 adds the rest)
  us_gaap.csv
  kifrs.csv
  jppfs.csv
  jpigp.csv
  esef.csv
knowledge/universes/              # named universe files: <name>.csv, one global_id per row (Task 12c)
tests/unit_tests/
  test_globalfs_schema.py
  test_globalfs_mapping.py
  test_globalfs_us_adapter.py
  test_globalfs_fx.py
  test_globalfs_registry.py
  test_globalfs_state.py
  test_globalfs_kr_adapter.py
  test_globalfs_jp_adapter.py
  test_globalfs_eu_adapter.py
  test_globalfs_periods.py
  test_globalfs_golden.py
  test_globalfs_cli.py
  test_globalfs_mcp.py
tests/fixtures/globalfs/          # recorded small payloads + fixture fact-frames
```

---

## Task 1: pytest wiring

**Files:**
- Create: `pytest.ini`
- Create: `tests/__init__.py`, `tests/unit_tests/__init__.py` (if missing — makes `src` importable via rootdir)
- Create: `src/globalfs/__init__.py`, `src/globalfs/adapters/__init__.py`
- Modify: `Makefile` (add `test` target)
- Modify: `environment.yml` (add `pytest`)
- Modify: `.gitignore` (add `data/`)
- Test: `tests/unit_tests/test_globalfs_smoke.py`

- [ ] **Step 1: Write the failing test**
Create `tests/unit_tests/test_globalfs_smoke.py`:
```python
"""Smoke test proving pytest is wired and the globalfs package imports."""


def test_globalfs_package_imports():
    import src.globalfs  # noqa: F401


def test_pytest_markers_registered(request):
    # 'live' marker must be declared in pytest.ini so -m "not live" works.
    markers = request.config.getini("markers")
    assert any(m.startswith("live") for m in markers)
```

- [ ] **Step 2: Run test to verify it fails**
Run: `pytest tests/unit_tests/test_globalfs_smoke.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'src.globalfs'` (and/or "unknown config option: markers" is absent so second test fails on empty list).

- [ ] **Step 3: Write minimal implementation**
Create `pytest.ini`:
```ini
[pytest]
testpaths = tests/unit_tests
python_files = test_*.py
python_functions = test_*
; --ignore: the two legacy print-style test scripts import secfsdstools / read
; knowledge CSVs at collection time and are not pytest tests — keep them out
; of collection so the suite stays green and fast. They remain runnable via
; `python tests/unit_tests/test_sector_utils.py` as before.
addopts = -ra -m "not live" --ignore=tests/unit_tests/test_sector_utils.py --ignore=tests/unit_tests/test_prudence_score.py
markers =
    live: integration test that hits a real external API (needs keys/network); skipped by default
```
Create empty package files:
```bash
touch tests/__init__.py tests/unit_tests/__init__.py
mkdir -p src/globalfs/adapters
printf '"""Global multi-market financials pipeline."""\n' > src/globalfs/__init__.py
printf '"""Per-market ingestion adapters."""\n' > src/globalfs/adapters/__init__.py
```
Append to `.gitignore` (create if absent):
```
data/
```
Add to `environment.yml` under `pip:` (alongside existing deps):
```yaml
      - pytest>=8
```
Add a `test` target to `Makefile` (before `clean:`):
```makefile
test:
	pytest

test-live:
	pytest -m live
```
Also add `test test-live` to the `.PHONY` line.

- [ ] **Step 4: Run test to verify it passes**
Run: `pytest tests/unit_tests/test_globalfs_smoke.py -v`
Expected: 2 passed. Then run `pytest` (full suite): the two legacy `print`-style files are excluded from collection via `--ignore` (they do module-level secfsdstools/CSV setup and are not pytest tests). Expected tail: `2 passed`.

- [ ] **Step 5: Commit**
```bash
git add pytest.ini tests/__init__.py tests/unit_tests/__init__.py tests/unit_tests/test_globalfs_smoke.py src/globalfs Makefile environment.yml .gitignore
git commit -m "chore(globalfs): add pytest wiring and globalfs package skeleton"
```

---

## Task 2: Fact-frame schema module + shared parquet storage

The 17-field fact row is the contract every adapter emits. This module is the single source of truth for column names, dtypes, and validation. Also add `storage.py` (shared parquet path/IO helpers) so no adapter hand-rolls file paths.

**Files:**
- Create: `src/globalfs/schema.py`
- Create: `src/globalfs/storage.py`
- Test: `tests/unit_tests/test_globalfs_schema.py`

- [ ] **Step 1: Write the failing test**
Create `tests/unit_tests/test_globalfs_schema.py`:
```python
"""Unit tests for the intermediate fact-row schema and validation helpers."""
import pandas as pd
import pytest

from src.globalfs.schema import (
    FACT_COLUMNS,
    PERIOD_TYPES,
    STMTS,
    empty_fact_frame,
    validate_fact_frame,
    coerce_fact_frame,
    fiscal_year_for,
)


def test_fact_columns_are_the_17_spec_fields():
    assert FACT_COLUMNS == [
        "market", "entity_id", "entity_name", "fiscal_year",
        "period_type", "period_start", "period_end", "stmt",
        "concept", "value", "currency", "consolidated",
        "accounting_standard", "filing_date", "is_amendment",
        "mapped_via_anchor", "source_filing_id",
    ]


def test_empty_fact_frame_has_all_columns_and_zero_rows():
    df = empty_fact_frame()
    assert list(df.columns) == FACT_COLUMNS
    assert len(df) == 0


def _valid_row():
    return {
        "market": "us", "entity_id": "320193", "entity_name": "APPLE INC",
        "fiscal_year": 2023, "period_type": "FY",
        "period_start": "2022-09-25", "period_end": "2023-09-30",
        "stmt": "IS", "concept": "Revenues", "value": 383285000000.0,
        "currency": "USD", "consolidated": True,
        "accounting_standard": "US-GAAP", "filing_date": "2023-11-03",
        "is_amendment": False, "mapped_via_anchor": False,
        "source_filing_id": "us:0000320193-23-000106",
    }


def test_validate_accepts_a_good_frame():
    df = coerce_fact_frame(pd.DataFrame([_valid_row()]))
    validate_fact_frame(df)  # must not raise


def test_validate_rejects_bad_period_type():
    row = _valid_row()
    row["period_type"] = "Q4"  # Q4 is never a valid period_type
    df = pd.DataFrame([row])
    with pytest.raises(ValueError, match="period_type"):
        validate_fact_frame(coerce_fact_frame(df))


def test_validate_rejects_bad_stmt():
    row = _valid_row()
    row["stmt"] = "XX"
    with pytest.raises(ValueError, match="stmt"):
        validate_fact_frame(coerce_fact_frame(pd.DataFrame([row])))


def test_validate_rejects_missing_column():
    df = pd.DataFrame([{k: v for k, v in _valid_row().items() if k != "value"}])
    with pytest.raises(ValueError, match="missing columns"):
        validate_fact_frame(df)


def test_bs_fact_may_have_null_period_start():
    row = _valid_row()
    row["stmt"] = "BS"
    row["period_start"] = None  # balance-sheet facts are instant
    df = coerce_fact_frame(pd.DataFrame([row]))
    validate_fact_frame(df)  # must not raise


def test_period_types_and_stmts_constants():
    assert PERIOD_TYPES == {"FY", "HY", "Q1", "Q2", "Q3"}
    assert STMTS == {"BS", "IS", "CF"}


def test_fiscal_year_for_calendar_year():
    assert fiscal_year_for("2023-01-01", "2023-12-31") == 2023


def test_fiscal_year_for_japan_march_year_end():
    # Toyota FY spans 2023-04-01..2024-03-31: 9 months fall in 2023 -> 2023.
    assert fiscal_year_for("2023-04-01", "2024-03-31") == 2023


def test_fiscal_year_for_us_late_september_year_end():
    # Apple FY2023 spans 2022-09-25..2023-09-30: majority in 2023 -> 2023.
    assert fiscal_year_for("2022-09-25", "2023-09-30") == 2023


def test_fiscal_year_for_exact_split_tie_breaks_to_period_end_year():
    # June-30 year-end: 2023-07-01..2024-06-30 is an exact 6/6 MONTH tie
    # (majority is counted in calendar months, not days) -> year of period_end.
    assert fiscal_year_for("2023-07-01", "2024-06-30") == 2024
```

- [ ] **Step 2: Run test to verify it fails**
Run: `pytest tests/unit_tests/test_globalfs_schema.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'src.globalfs.schema'`.

- [ ] **Step 3: Write minimal implementation**
Create `src/globalfs/schema.py`:
```python
"""Intermediate fact-row schema shared by every market adapter.

A "fact row" is one native XBRL fact in a market-agnostic shape. Adapters emit
FactFrames (pandas DataFrames with exactly FACT_COLUMNS); the mapping layer
consumes them. This module is the single source of truth for the column set,
allowed enum values, and validation. Nothing here imports any adapter or API.
"""
from __future__ import annotations

import pandas as pd

# The 17 intermediate fact fields, in canonical order. Order is part of the
# contract: parquet round-trips and fixture frames rely on it.
FACT_COLUMNS = [
    "market",               # 'kr' | 'jp' | 'eu' | 'us'
    "entity_id",            # market-local id (DART corp_code, EDINET code, LEI, CIK)
    "entity_name",          # human-readable issuer name
    "fiscal_year",          # int; normative full-year-span year (see fiscal_year_for below)
    "period_type",          # one of PERIOD_TYPES
    "period_start",         # ISO date str or None (None for BS instant facts)
    "period_end",           # ISO date str (balance date for BS)
    "stmt",                 # one of STMTS
    "concept",              # NATIVE tag, e.g. 'ifrs-full_Revenue' / 'Revenues'
    "value",                # float, native currency, native sign
    "currency",             # ISO 4217, e.g. 'KRW'
    "consolidated",         # bool: True=consolidated, False=separate/parent
    "accounting_standard",  # 'K-IFRS' | 'J-GAAP' | 'IFRS' | 'US-GAAP'
    "filing_date",          # ISO date str; drives amendment dedup (latest wins)
    "is_amendment",         # bool
    "mapped_via_anchor",    # bool; EU extension-tag-anchored fact (default False)
    "source_filing_id",     # stable per-filing id, e.g. 'us:0000320193-23-000106'
]

PERIOD_TYPES = {"FY", "HY", "Q1", "Q2", "Q3"}  # Q4 absorbed into FY, never emitted
STMTS = {"BS", "IS", "CF"}

# Target dtypes. We keep dates as strings (ISO) to avoid tz/parquet surprises;
# comparisons in this pipeline are lexicographic on ISO dates, which is correct.
_DTYPES = {
    "market": "string",
    "entity_id": "string",
    "entity_name": "string",
    "fiscal_year": "Int64",
    "period_type": "string",
    "period_start": "string",
    "period_end": "string",
    "stmt": "string",
    "concept": "string",
    "value": "float64",
    "currency": "string",
    "consolidated": "boolean",
    "accounting_standard": "string",
    "filing_date": "string",
    "is_amendment": "boolean",
    "mapped_via_anchor": "boolean",
    "source_filing_id": "string",
}


def empty_fact_frame() -> pd.DataFrame:
    """Return a zero-row DataFrame with the full fact schema and dtypes."""
    return pd.DataFrame({c: pd.Series(dtype=_DTYPES[c]) for c in FACT_COLUMNS})


def coerce_fact_frame(df: pd.DataFrame) -> pd.DataFrame:
    """Reorder to FACT_COLUMNS and cast to the target dtypes.

    Missing OPTIONAL columns (mapped_via_anchor) default to False; any other
    missing column is left absent so validate_fact_frame can report it.
    """
    df = df.copy()
    if "mapped_via_anchor" not in df.columns:
        df["mapped_via_anchor"] = False
    present = [c for c in FACT_COLUMNS if c in df.columns]
    df = df[present + [c for c in df.columns if c not in FACT_COLUMNS]]
    for c in present:
        try:
            df[c] = df[c].astype(_DTYPES[c])
        except (TypeError, ValueError):
            # leave raw; validate_fact_frame will surface the real problem
            pass
    return df


def validate_fact_frame(df: pd.DataFrame) -> None:
    """Raise ValueError if df violates the fact-row contract. Returns None.

    Checks: all columns present; period_type/stmt enums; value numeric;
    BS-instant rows may have null period_start but every row needs period_end.
    """
    missing = [c for c in FACT_COLUMNS if c not in df.columns]
    if missing:
        raise ValueError(f"fact frame missing columns: {missing}")
    if len(df) == 0:
        return
    bad_pt = set(df["period_type"].dropna().unique()) - PERIOD_TYPES
    if bad_pt:
        raise ValueError(f"invalid period_type values: {sorted(bad_pt)}")
    bad_stmt = set(df["stmt"].dropna().unique()) - STMTS
    if bad_stmt:
        raise ValueError(f"invalid stmt values: {sorted(bad_stmt)}")
    if df["value"].isna().all():
        raise ValueError("value column is entirely null")
    if df["period_end"].isna().any():
        raise ValueError("period_end must be non-null for every fact row")
    # period_start may be null ONLY for BS rows (instant facts).
    bad_dur = df[(df["stmt"] != "BS") & (df["period_start"].isna())]
    if len(bad_dur):
        raise ValueError(
            f"{len(bad_dur)} non-BS rows have null period_start (duration required)"
        )


def fiscal_year_for(fy_start: str, fy_end: str) -> int:
    """Normative fiscal_year from the FULL fiscal-year span (spec rule).

    The calendar year containing the majority of [fy_start, fy_end], measured
    in CALENDAR MONTHS (not days). Month counting is what makes the spec's
    "exact 50/50 split" tie-break reachable: a June-30 year-end (Jul..Jun) is
    an exact 6/6 month tie, whereas day counting never ties (Jul-Dec has 184
    days vs 181/182 for Jan-Jun) and would wrongly assign June-30 year-ends
    to the START year. Tie-break: the calendar year of fy_end.

    IMPORTANT: callers must always pass the FULL fiscal-year span, not an
    interim period's span — interim rows (Q1/HY/Q3) inherit their parent
    fiscal year's fiscal_year so cumulative-minus joins group correctly.
    Example: Japan March year-end 2023-04-01..2024-03-31 -> 2023.
    """
    import datetime as _dt

    start = _dt.date.fromisoformat(fy_start)
    end = _dt.date.fromisoformat(fy_end)
    if start.year == end.year:
        return end.year
    # Count the span's calendar months per year (both end months inclusive).
    counts: dict[int, int] = {}
    y, m = start.year, start.month
    while (y, m) <= (end.year, end.month):
        counts[y] = counts.get(y, 0) + 1
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    best = max(counts.values())
    winners = [yr for yr, c in counts.items() if c == best]
    if len(winners) == 1:
        return winners[0]
    return end.year  # exact month tie (June-30 year-ends) -> year of period_end
```
Create `src/globalfs/storage.py`:
```python
"""Filesystem layout + parquet IO helpers shared across the pipeline.

All globalfs data lives under data/globalfs/ (git-ignored). Centralising path
construction here means no adapter or stage hand-rolls a path.
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
DATA_ROOT = _REPO_ROOT / "data" / "globalfs"


def _ensure(p: Path) -> Path:
    p.mkdir(parents=True, exist_ok=True)
    return p


def raw_dir(market: str) -> Path:
    return _ensure(DATA_ROOT / "raw" / market)


def facts_path(market: str, year: int) -> Path:
    return _ensure(DATA_ROOT / "facts" / market) / f"{year}.parquet"


def canonical_path() -> Path:
    return _ensure(DATA_ROOT / "canonical") / "all.parquet"


def fx_path() -> Path:
    return _ensure(DATA_ROOT / "fx") / "ecb_rates.parquet"


def state_path(market: str) -> Path:
    return _ensure(DATA_ROOT / "state") / f"{market}_ingest.json"


def failures_path(market: str) -> Path:
    return _ensure(DATA_ROOT / "state") / f"{market}_failures.jsonl"


def write_parquet(df: pd.DataFrame, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(path, engine="pyarrow", index=False)
    return path


def read_parquet(path: Path) -> pd.DataFrame:
    return pd.read_parquet(path, engine="pyarrow")
```

- [ ] **Step 4: Run test to verify it passes**
Run: `pytest tests/unit_tests/test_globalfs_schema.py -v`
Expected: 12 passed.

- [ ] **Step 5: Commit**
```bash
git add src/globalfs/schema.py src/globalfs/storage.py tests/unit_tests/test_globalfs_schema.py
git commit -m "feat(globalfs): fact-row schema, validation, and shared parquet storage"
```

---

## Task 3: Mapping engine (facts → canonical)

This is the core. Build it in five sub-tasks (3a–3e), each its own red-green-commit cycle, so a milestone always compiles. All live in `src/globalfs/mapping.py` and `tests/unit_tests/test_globalfs_mapping.py`. Seed the `us_gaap` mapping CSV here (Task 11 adds the other taxonomies).

**Files (all sub-tasks):**
- Create/Modify: `src/globalfs/mapping.py`
- Create: `mapping/us_gaap.csv`
- Test: `tests/unit_tests/test_globalfs_mapping.py`

**Canonical schema this engine must produce** (from spec — the 22 statement fields + meta):
```
Income:   Revenue, CostOfRevenue, GrossProfit, OperatingExpenses,
          OperatingIncome, NetIncome, EPS_basic
Balance:  TotalAssets, CurrentAssets, Cash, Inventories, TotalLiabilities,
          CurrentLiabilities, LongTermDebt, ShortTermDebt, Equity, SharesOutstanding
Cashflow: OCF, ICF, FinancingCF, CapEx, DividendsPaid
Meta:     currency, market, source_filing_id, coverage_score, period_start,
          period_end, accounting_standard, filing_date, entity_id, entity_name,
          fiscal_year, period_type, consolidated, AssetsEqLiabEquity_cat
```
(`entity_id/name/fiscal_year/period_type/consolidated` are the key columns; `coverage_score` and `AssetsEqLiabEquity_cat` are computed.)

### Task 3a: Load mapping tables + expected-sign registry

- [ ] **Step 1: Write the failing test**
Create `tests/unit_tests/test_globalfs_mapping.py`:
```python
"""Unit tests for the CSV-driven mapping engine."""
import pandas as pd
import pytest

from src.globalfs import mapping


def test_canonical_fields_list_matches_spec():
    assert mapping.CANONICAL_FIELDS == [
        "Revenue", "CostOfRevenue", "GrossProfit", "OperatingExpenses",
        "OperatingIncome", "NetIncome", "EPS_basic",
        "TotalAssets", "CurrentAssets", "Cash", "Inventories",
        "TotalLiabilities", "CurrentLiabilities", "LongTermDebt",
        "ShortTermDebt", "Equity", "SharesOutstanding",
        "OCF", "ICF", "FinancingCF", "CapEx", "DividendsPaid",
    ]


def test_load_mapping_table_us_gaap_has_required_columns():
    m = mapping.load_mapping_table("us_gaap")
    assert list(m.columns) == [
        "taxonomy", "native_concept", "canonical_field", "priority", "weight"
    ]
    assert (m["taxonomy"] == "us_gaap").all()
    assert set(m["canonical_field"]).issubset(set(mapping.CANONICAL_FIELDS))
    assert set(m["weight"]).issubset({-1, 1})


def test_us_gaap_maps_revenue_and_capex():
    m = mapping.load_mapping_table("us_gaap")
    rev = m[m["canonical_field"] == "Revenue"]
    assert "Revenues" in set(rev["native_concept"])
    capex = m[m["canonical_field"] == "CapEx"]
    assert (capex["weight"] == -1).all()  # CapEx tagged as outflow → sign flip


def test_expected_sign_registry_covers_all_fields():
    for f in mapping.CANONICAL_FIELDS:
        assert f in mapping.EXPECTED_SIGN
        assert mapping.EXPECTED_SIGN[f] in {"+", "-", "any"}
```

- [ ] **Step 2: Run test to verify it fails**
Run: `pytest tests/unit_tests/test_globalfs_mapping.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'src.globalfs.mapping'`.

- [ ] **Step 3: Write minimal implementation**
Create `mapping/us_gaap.csv` (seed from secfsdstools standardizer concepts; header exact):
```csv
taxonomy,native_concept,canonical_field,priority,weight
us_gaap,Revenues,Revenue,1,1
us_gaap,RevenueFromContractWithCustomerExcludingAssessedTax,Revenue,2,1
us_gaap,RevenueFromContractWithCustomerIncludingAssessedTax,Revenue,3,1
us_gaap,SalesRevenueNet,Revenue,4,1
us_gaap,CostOfRevenue,CostOfRevenue,1,1
us_gaap,CostOfGoodsAndServicesSold,CostOfRevenue,2,1
us_gaap,CostOfGoodsSold,CostOfRevenue,3,1
us_gaap,GrossProfit,GrossProfit,1,1
us_gaap,OperatingExpenses,OperatingExpenses,1,1
us_gaap,CostsAndExpenses,OperatingExpenses,2,1
us_gaap,OperatingIncomeLoss,OperatingIncome,1,1
us_gaap,NetIncomeLoss,NetIncome,1,1
us_gaap,ProfitLoss,NetIncome,2,1
us_gaap,EarningsPerShareBasic,EPS_basic,1,1
us_gaap,Assets,TotalAssets,1,1
us_gaap,AssetsCurrent,CurrentAssets,1,1
us_gaap,CashAndCashEquivalentsAtCarryingValue,Cash,1,1
us_gaap,CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents,Cash,2,1
us_gaap,InventoryNet,Inventories,1,1
us_gaap,Liabilities,TotalLiabilities,1,1
us_gaap,LiabilitiesCurrent,CurrentLiabilities,1,1
us_gaap,LongTermDebtNoncurrent,LongTermDebt,1,1
us_gaap,LongTermDebt,LongTermDebt,2,1
us_gaap,LongTermDebtCurrent,ShortTermDebt,1,1
us_gaap,ShortTermBorrowings,ShortTermDebt,2,1
us_gaap,StockholdersEquity,Equity,1,1
us_gaap,StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest,Equity,2,1
us_gaap,CommonStockSharesOutstanding,SharesOutstanding,1,1
us_gaap,NetCashProvidedByUsedInOperatingActivities,OCF,1,1
us_gaap,NetCashProvidedByUsedInInvestingActivities,ICF,1,1
us_gaap,NetCashProvidedByUsedInFinancingActivities,FinancingCF,1,1
us_gaap,PaymentsToAcquirePropertyPlantAndEquipment,CapEx,1,-1
us_gaap,PaymentsToAcquireProductiveAssets,CapEx,2,-1
us_gaap,PaymentsOfDividends,DividendsPaid,1,-1
us_gaap,PaymentsOfDividendsCommonStock,DividendsPaid,2,-1
```
Create `src/globalfs/mapping.py` (Task 3a portion only — later sub-tasks append):
```python
"""Declarative CSV-driven mapping: native facts -> canonical rows.

Pipeline per (entity, fiscal_year, period_type, consolidated) group:
  1. priority resolve: for each canonical_field, first-present native concept wins
  2. weight: multiply the winning value by +1/-1 to normalise sign
  3. derive: ordered derivation rules fill fields not reported directly
  4. dedup: latest filing_date wins for the WHOLE row (never mix filings)
  5. validate: expected-sign check + AssetsEqLiabEquity_cat bucket
  6. score: coverage_score = fraction of the 22 fields non-null

Mapping tables are CSV (mapping/<taxonomy>.csv). Sums-of-siblings and any
arithmetic live ONLY in DERIVATIONS below, never in the CSV.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

_MAPPING_DIR = Path(__file__).resolve().parent.parent.parent / "mapping"

CANONICAL_FIELDS = [
    # Income
    "Revenue", "CostOfRevenue", "GrossProfit", "OperatingExpenses",
    "OperatingIncome", "NetIncome", "EPS_basic",
    # Balance
    "TotalAssets", "CurrentAssets", "Cash", "Inventories",
    "TotalLiabilities", "CurrentLiabilities", "LongTermDebt",
    "ShortTermDebt", "Equity", "SharesOutstanding",
    # Cash flow
    "OCF", "ICF", "FinancingCF", "CapEx", "DividendsPaid",
]

# Expected sign AFTER weight is applied. '+' = should be >= 0, '-' = <= 0,
# 'any' = sign not constrained (e.g. NetIncome/OperatingIncome can be losses,
# cash-flow subtotals can be negative). Violations are flagged, not dropped.
# CapEx/DividendsPaid: source tags carry positive OUTFLOW amounts; their CSV
# weight of -1 makes the canonical value NEGATIVE, so the expected sign is '-'
# (a POSITIVE canonical CapEx would mean a mis-signed source tag or mapping).
EXPECTED_SIGN = {
    "Revenue": "+", "CostOfRevenue": "+", "GrossProfit": "any",
    "OperatingExpenses": "+", "OperatingIncome": "any", "NetIncome": "any",
    "EPS_basic": "any",
    "TotalAssets": "+", "CurrentAssets": "+", "Cash": "+", "Inventories": "+",
    "TotalLiabilities": "+", "CurrentLiabilities": "+", "LongTermDebt": "+",
    "ShortTermDebt": "+", "Equity": "any", "SharesOutstanding": "+",
    "OCF": "any", "ICF": "any", "FinancingCF": "any",
    "CapEx": "-", "DividendsPaid": "-",
}

_MAPPING_COLUMNS = ["taxonomy", "native_concept", "canonical_field", "priority", "weight"]
_cache: dict[str, pd.DataFrame] = {}


def load_mapping_table(taxonomy: str) -> pd.DataFrame:
    """Load and cache mapping/<taxonomy>.csv. Validates columns and values."""
    if taxonomy not in _cache:
        path = _MAPPING_DIR / f"{taxonomy}.csv"
        if not path.exists():
            raise FileNotFoundError(f"no mapping table for taxonomy '{taxonomy}': {path}")
        m = pd.read_csv(path)
        if list(m.columns) != _MAPPING_COLUMNS:
            raise ValueError(f"{path} columns must be {_MAPPING_COLUMNS}, got {list(m.columns)}")
        bad = set(m["canonical_field"]) - set(CANONICAL_FIELDS)
        if bad:
            raise ValueError(f"{path} references unknown canonical_field(s): {sorted(bad)}")
        if not set(m["weight"]).issubset({-1, 1}):
            raise ValueError(f"{path} weight must be +1/-1")
        m["priority"] = m["priority"].astype(int)
        m["weight"] = m["weight"].astype(int)
        _cache[taxonomy] = m
    return _cache[taxonomy]
```

- [ ] **Step 4: Run test to verify it passes**
Run: `pytest tests/unit_tests/test_globalfs_mapping.py -v`
Expected: 4 passed.

- [ ] **Step 5: Commit**
```bash
git add src/globalfs/mapping.py mapping/us_gaap.csv tests/unit_tests/test_globalfs_mapping.py
git commit -m "feat(globalfs): mapping-table loader, canonical fields, expected-sign registry"
```

### Task 3b: Priority resolution + weight (single-group)

- [ ] **Step 1: Write the failing test** — append to `test_globalfs_mapping.py`:
```python
def _facts(rows):
    from src.globalfs.schema import coerce_fact_frame
    return coerce_fact_frame(pd.DataFrame(rows))


def _base(concept, value, stmt="IS"):
    return {
        "market": "us", "entity_id": "1", "entity_name": "X",
        "fiscal_year": 2023, "period_type": "FY",
        "period_start": "2022-01-01", "period_end": "2022-12-31",
        "stmt": stmt, "concept": concept, "value": value, "currency": "USD",
        "consolidated": True, "accounting_standard": "US-GAAP",
        "filing_date": "2023-02-01", "is_amendment": False,
        "mapped_via_anchor": False, "source_filing_id": "us:f1",
    }


def test_resolve_fields_first_present_priority_wins():
    # Both Revenues (prio 1) and SalesRevenueNet (prio 4) present -> prio 1 wins.
    facts = _facts([_base("Revenues", 100.0), _base("SalesRevenueNet", 999.0)])
    resolved = mapping.resolve_fields(facts, "us_gaap")
    assert resolved["Revenue"] == 100.0


def test_resolve_fields_falls_through_to_lower_priority():
    facts = _facts([_base("SalesRevenueNet", 250.0)])  # only prio 4 present
    resolved = mapping.resolve_fields(facts, "us_gaap")
    assert resolved["Revenue"] == 250.0


def test_resolve_fields_applies_weight_sign_flip():
    facts = _facts([_base("PaymentsToAcquirePropertyPlantAndEquipment", 40.0, stmt="CF")])
    resolved = mapping.resolve_fields(facts, "us_gaap")
    assert resolved["CapEx"] == -40.0  # weight -1


def test_resolve_fields_absent_field_is_nan():
    facts = _facts([_base("Revenues", 100.0)])
    resolved = mapping.resolve_fields(facts, "us_gaap")
    assert pd.isna(resolved["Inventories"])
```

- [ ] **Step 2: Run** `pytest tests/unit_tests/test_globalfs_mapping.py -k resolve_fields -v` → FAIL (`resolve_fields` missing).

- [ ] **Step 3: Append to `src/globalfs/mapping.py`:**
```python
def resolve_fields(facts: pd.DataFrame, taxonomy: str) -> dict[str, float]:
    """Resolve one homogeneous fact group into {canonical_field: value}.

    `facts` must already be a single (entity, fiscal_year, period_type,
    consolidated) group AND a single filing (dedup happens upstream). For each
    canonical_field, pick the present native concept with the lowest priority
    number, then multiply by its weight. Absent fields -> NaN.
    """
    m = load_mapping_table(taxonomy)
    present = dict(zip(facts["concept"], facts["value"]))
    out: dict[str, float] = {f: np.nan for f in CANONICAL_FIELDS}
    for field in CANONICAL_FIELDS:
        rules = m[m["canonical_field"] == field].sort_values("priority")
        for _, r in rules.iterrows():
            concept = r["native_concept"]
            if concept in present and pd.notna(present[concept]):
                out[field] = float(present[concept]) * int(r["weight"])
                break
    return out
```

- [ ] **Step 4: Run** `pytest tests/unit_tests/test_globalfs_mapping.py -v` → all passing (8+).

- [ ] **Step 5: Commit**
```bash
git add src/globalfs/mapping.py tests/unit_tests/test_globalfs_mapping.py
git commit -m "feat(globalfs): priority resolution and weight application in mapping engine"
```

### Task 3c: Derivation rules (ordered, with native-fact access)

Derivations fill fields not reported directly. Ordered because later rules may depend on earlier ones. Sums of siblings (e.g. CapEx = PP&E purchases + intangibles purchases; ShortTermDebt = current borrowings + current portion of LTD) also live here — never in CSV. Sibling sums need the RAW fact group (priority resolution only ever picks ONE concept per field), so `apply_derivations` takes an optional `DerivationContext` giving rules `ctx.native(concept)` lookups on the group's native facts plus `ctx.taxonomy`. When two or more components of a summed field are present natively, the sum rule OVERRIDES the single-concept CSV pick (the CSV pick stands when only one component exists).

- [ ] **Step 1: Write the failing test** — append:
```python
def test_derive_gross_profit_when_absent():
    resolved = {f: np.nan for f in mapping.CANONICAL_FIELDS}
    resolved["Revenue"] = 100.0
    resolved["CostOfRevenue"] = 60.0
    out = mapping.apply_derivations(resolved)
    assert out["GrossProfit"] == 40.0


def test_derive_does_not_overwrite_reported_gross_profit():
    resolved = {f: np.nan for f in mapping.CANONICAL_FIELDS}
    resolved["Revenue"] = 100.0
    resolved["CostOfRevenue"] = 60.0
    resolved["GrossProfit"] = 38.0  # reported directly (rounding/other)
    out = mapping.apply_derivations(resolved)
    assert out["GrossProfit"] == 38.0


def test_derive_gross_profit_stays_null_for_bank_without_cost():
    resolved = {f: np.nan for f in mapping.CANONICAL_FIELDS}
    resolved["Revenue"] = 100.0  # no CostOfRevenue -> cannot derive
    out = mapping.apply_derivations(resolved)
    assert pd.isna(out["GrossProfit"])


def test_sibling_sum_short_term_debt_overrides_single_pick():
    # Filer reports BOTH ShortTermBorrowings (30) and LongTermDebtCurrent (20).
    # Priority resolution alone would pick only LongTermDebtCurrent (prio 1);
    # the sibling-sum derivation must produce 50 from the raw fact group.
    facts = _facts([
        _base("ShortTermBorrowings", 30.0, stmt="BS"),
        _base("LongTermDebtCurrent", 20.0, stmt="BS"),
    ])
    resolved = mapping.resolve_fields(facts, "us_gaap")
    out = mapping.apply_derivations(resolved, facts=facts, taxonomy="us_gaap")
    assert out["ShortTermDebt"] == 50.0


def test_sibling_sum_single_component_keeps_csv_pick():
    facts = _facts([_base("ShortTermBorrowings", 30.0, stmt="BS")])
    resolved = mapping.resolve_fields(facts, "us_gaap")
    out = mapping.apply_derivations(resolved, facts=facts, taxonomy="us_gaap")
    assert out["ShortTermDebt"] == 30.0  # only one component -> CSV pick stands
```

- [ ] **Step 2: Run** `pytest tests/unit_tests/test_globalfs_mapping.py -k derive -v` → FAIL.

- [ ] **Step 3: Append to `src/globalfs/mapping.py`:**
```python
class DerivationContext:
    """Gives derivation rules read access to the group's NATIVE facts.

    Priority resolution picks exactly ONE concept per canonical field, so
    sibling sums (CapEx components, ShortTermDebt components) are impossible
    from the resolved dict alone. Rules receive this context to look up any
    native concept in the fact group. facts may be None (pure-arithmetic unit
    paths) — ctx.native() then returns NaN and sum rules are no-ops.
    """

    def __init__(self, facts: pd.DataFrame | None = None, taxonomy: str | None = None):
        self.taxonomy = taxonomy
        self._values: dict[str, float] = {}
        if facts is not None and len(facts):
            self._values = {
                c: float(v) for c, v in zip(facts["concept"], facts["value"])
                if pd.notna(v)
            }

    def native(self, concept: str) -> float:
        """Value of a native concept in this fact group, or NaN if absent."""
        return self._values.get(concept, np.nan)


# Ordered derivation rules (secfsdstools-standardizer style). Arithmetic rules
# only fill their target when it is NaN and all inputs are present. Sibling-SUM
# rules override the single-concept CSV pick when >= 2 components are present
# natively (a lone component is already correctly picked by the CSV).
# All sums live here, NEVER in the mapping CSV.
def _derive_gross_profit(r: dict, ctx: DerivationContext) -> None:
    if pd.isna(r["GrossProfit"]) and pd.notna(r["Revenue"]) and pd.notna(r["CostOfRevenue"]):
        r["GrossProfit"] = r["Revenue"] - r["CostOfRevenue"]


def _derive_operating_income(r: dict, ctx: DerivationContext) -> None:
    if (pd.isna(r["OperatingIncome"]) and pd.notna(r["GrossProfit"])
            and pd.notna(r["OperatingExpenses"])):
        r["OperatingIncome"] = r["GrossProfit"] - r["OperatingExpenses"]


# Per-taxonomy component lists for summed fields. Task 11 extends these when it
# completes the mapping CSVs (kifrs/jppfs component names noted there).
_SHORT_TERM_DEBT_COMPONENTS = {
    "us_gaap": ["ShortTermBorrowings", "LongTermDebtCurrent"],
    # Task 11 adds e.g.:
    # "kifrs": ["ifrs-full_ShorttermBorrowings", "ifrs-full_CurrentPortionOfLongtermBorrowings"],
    # "jppfs": ["jppfs_cor:ShortTermLoansPayable", "jppfs_cor:CurrentPortionOfLongTermLoansPayable"],
}

_CAPEX_COMPONENTS: dict[str, list[str]] = {
    # Components are OUTFLOWS in source data; the sum is negated (sign=-1) to
    # match the canonical CapEx convention, mirroring the CSV's weight -1 for
    # single-concept picks. Task 11 fills per-taxonomy lists, e.g.:
    # "us_gaap": ["PaymentsToAcquirePropertyPlantAndEquipment",
    #             "PaymentsToAcquireIntangibleAssets"],
}


def _sum_components(r: dict, ctx: DerivationContext, field: str,
                    registry: dict, sign: int = 1) -> None:
    comps = registry.get(ctx.taxonomy or "", [])
    present = [ctx.native(c) for c in comps if pd.notna(ctx.native(c))]
    if len(present) >= 2:  # sum of siblings beats the single-concept CSV pick
        r[field] = sign * float(sum(present))


def _derive_short_term_debt(r: dict, ctx: DerivationContext) -> None:
    _sum_components(r, ctx, "ShortTermDebt", _SHORT_TERM_DEBT_COMPONENTS)


def _derive_capex(r: dict, ctx: DerivationContext) -> None:
    _sum_components(r, ctx, "CapEx", _CAPEX_COMPONENTS, sign=-1)


# Rules run top-to-bottom; order matters (sums before GrossProfit before
# OperatingIncome, since later arithmetic may consume summed fields).
DERIVATIONS = [
    _derive_short_term_debt,
    _derive_capex,
    _derive_gross_profit,
    _derive_operating_income,
]


def apply_derivations(resolved: dict[str, float],
                      facts: pd.DataFrame | None = None,
                      taxonomy: str | None = None) -> dict[str, float]:
    """Run ordered derivation rules on a copy; return the filled dict.

    facts/taxonomy give sibling-sum rules access to native concepts; both are
    optional so pure-arithmetic callers stay valid.
    """
    r = dict(resolved)
    ctx = DerivationContext(facts, taxonomy)
    for rule in DERIVATIONS:
        rule(r, ctx)
    return r
```

- [ ] **Step 4: Run** `pytest tests/unit_tests/test_globalfs_mapping.py -v` → all pass.

- [ ] **Step 5: Commit**
```bash
git add src/globalfs/mapping.py tests/unit_tests/test_globalfs_mapping.py
git commit -m "feat(globalfs): ordered derivation rules for canonical fields"
```

### Task 3d: Canonical row assembly + per-row latest-filing dedup

- [ ] **Step 1: Write the failing test** — append:
```python
def test_map_facts_to_canonical_one_row_per_key():
    facts = _facts([
        _base("Revenues", 100.0),
        _base("CostOfRevenue", 60.0),
        _base("Assets", 500.0, stmt="BS"),
    ])
    canon = mapping.map_facts_to_canonical(facts)
    assert len(canon) == 1
    row = canon.iloc[0]
    assert row["Revenue"] == 100.0
    assert row["GrossProfit"] == 40.0  # derived
    assert row["TotalAssets"] == 500.0
    assert row["market"] == "us"
    assert row["fiscal_year"] == 2023
    assert row["period_type"] == "FY"
    assert bool(row["consolidated"]) is True


def test_map_facts_dedup_latest_filing_wins_whole_row():
    original = [_base("Revenues", 100.0), _base("Assets", 500.0, stmt="BS")]
    amended = []
    for r in [_base("Revenues", 111.0), _base("Assets", 555.0, stmt="BS")]:
        r["filing_date"] = "2023-06-01"  # later
        r["is_amendment"] = True
        r["source_filing_id"] = "us:f2"
        amended.append(r)
    canon = mapping.map_facts_to_canonical(_facts(original + amended))
    assert len(canon) == 1
    assert canon.iloc[0]["Revenue"] == 111.0     # amended value
    assert canon.iloc[0]["TotalAssets"] == 555.0  # from SAME amended filing
    assert canon.iloc[0]["source_filing_id"] == "us:f2"


def test_map_facts_separate_consolidated_are_distinct_rows():
    con = [_base("Revenues", 100.0)]
    sep = [_base("Revenues", 90.0)]
    for r in sep:
        r["consolidated"] = False
    canon = mapping.map_facts_to_canonical(_facts(con + sep))
    assert len(canon) == 2
```

- [ ] **Step 2: Run** `pytest ... -k map_facts -v` → FAIL.

- [ ] **Step 3: Append to `src/globalfs/mapping.py`:**
```python
_TAXONOMY_FOR_STANDARD = {
    "US-GAAP": "us_gaap",
    "K-IFRS": "kifrs",
    "IFRS": "esef",     # EU IFRS filings; overridden for JP below by adapter-set concept prefix
}

_KEY = ["market", "entity_id", "fiscal_year", "period_type", "consolidated"]
_META_CARRY = ["entity_name", "currency", "market", "accounting_standard"]


def _taxonomy_for_group(g: pd.DataFrame) -> str:
    """Pick the mapping taxonomy for a fact group.

    JP is special: J-GAAP filers use jppfs, IFRS filers use jpigp — both carry
    accounting_standard but differ by concept prefix. Everything else keys off
    accounting_standard directly.
    """
    market = g["market"].iloc[0]
    std = g["accounting_standard"].iloc[0]
    if market == "jp":
        return "jpigp" if std == "IFRS" else "jppfs"
    return _TAXONOMY_FOR_STANDARD.get(std, "esef")


def map_facts_to_canonical(facts: pd.DataFrame) -> pd.DataFrame:
    """Map an arbitrary FactFrame into the canonical table (one row per key).

    Dedup: within each key, keep only the rows of the single latest filing_date
    (the WHOLE latest filing wins, never mixing amended + original figures).
    """
    from src.globalfs.schema import validate_fact_frame
    validate_fact_frame(facts)
    if len(facts) == 0:
        return pd.DataFrame(columns=_canonical_columns())

    rows = []
    for key, g in facts.groupby(_KEY, dropna=False):
        # per-row dedup: keep only the single latest filing for this canonical
        # key. Tie-break when two filings share a filing_date: highest
        # source_filing_id wins — deterministic, and still never mixes filings.
        latest = g["filing_date"].max()
        g = g[g["filing_date"] == latest]
        winner = g["source_filing_id"].max()
        g = g[g["source_filing_id"] == winner]
        taxonomy = _taxonomy_for_group(g)
        resolved = apply_derivations(resolve_fields(g, taxonomy), g, taxonomy)
        row = dict(zip(_KEY, key))
        row.update(resolved)
        for c in _META_CARRY:
            row[c] = g[c].iloc[0]
        row["source_filing_id"] = winner
        row["filing_date"] = latest
        row["period_start"] = g["period_start"].dropna().min()
        row["period_end"] = g["period_end"].max()
        row["coverage_score"] = coverage_score(resolved)
        row["AssetsEqLiabEquity_cat"] = assets_eq_liab_equity_cat(resolved)
        rows.append(row)
    return pd.DataFrame(rows)[_canonical_columns()]


def _canonical_columns() -> list[str]:
    return (
        _KEY[:1] + ["entity_id", "entity_name", "fiscal_year", "period_type",
                    "consolidated"]
        + CANONICAL_FIELDS
        + ["currency", "accounting_standard", "period_start", "period_end",
           "filing_date", "source_filing_id", "coverage_score",
           "AssetsEqLiabEquity_cat"]
    )
```
(Note: `coverage_score` and `assets_eq_liab_equity_cat` are defined in Task 3e; add stub `return np.nan` versions now if you want green here, then replace in 3e. Simpler: implement 3e first-half stubs inline — but TDD-cleanest is to write 3e's functions now since these tests need them. Implement the two functions from 3e Step 3 before running Step 4.)

- [ ] **Step 4: Run** `pytest tests/unit_tests/test_globalfs_mapping.py -v` → all pass (after 3e functions exist).

- [ ] **Step 5: Commit**
```bash
git add src/globalfs/mapping.py tests/unit_tests/test_globalfs_mapping.py
git commit -m "feat(globalfs): canonical row assembly with per-row latest-filing dedup"
```

### Task 3e: coverage_score, expected-sign validation, AssetsEqLiabEquity_cat

- [ ] **Step 1: Write the failing test** — append:
```python
def test_coverage_score_is_fraction_non_null():
    resolved = {f: np.nan for f in mapping.CANONICAL_FIELDS}
    resolved["Revenue"] = 1.0
    resolved["TotalAssets"] = 1.0
    # 2 of 22 fields present
    assert mapping.coverage_score(resolved) == pytest.approx(2 / 22)


def test_assets_eq_liab_equity_cat_buckets():
    # exact: Assets == Liabilities + Equity
    exact = {f: np.nan for f in mapping.CANONICAL_FIELDS}
    exact.update(TotalAssets=100.0, TotalLiabilities=60.0, Equity=40.0)
    assert mapping.assets_eq_liab_equity_cat(exact) == 0
    # ~4% error -> bucket 5
    near = dict(exact); near["Equity"] = 44.0  # 104 vs 100 -> 4%
    assert mapping.assets_eq_liab_equity_cat(near) == 5
    # missing inputs -> NaN
    miss = {f: np.nan for f in mapping.CANONICAL_FIELDS}
    assert pd.isna(mapping.assets_eq_liab_equity_cat(miss))


def test_sign_violations_flags_wrong_signs_both_directions():
    resolved = {f: np.nan for f in mapping.CANONICAL_FIELDS}
    resolved["Revenue"] = -5.0        # expected '+' -> violation
    resolved["CapEx"] = -10.0         # outflow after weight -1 -> expected '-' -> ok
    resolved["DividendsPaid"] = 3.0   # POSITIVE after weight -> violates '-'
    viol = mapping.sign_violations(resolved)
    assert "Revenue" in viol
    assert "CapEx" not in viol
    assert "DividendsPaid" in viol
```

- [ ] **Step 2: Run** `pytest ... -k "coverage or cat or sign" -v` → FAIL.

- [ ] **Step 3: Append to `src/globalfs/mapping.py`:**
```python
def coverage_score(resolved: dict[str, float]) -> float:
    """Fraction of the 22 canonical statement fields that are non-null.

    NOTE (spec limitation): conflates not-applicable (a bank with no Inventories)
    with genuinely-missing. No per-sector weighting in v1.
    """
    present = sum(1 for f in CANONICAL_FIELDS if pd.notna(resolved.get(f)))
    return present / len(CANONICAL_FIELDS)


def assets_eq_liab_equity_cat(resolved: dict[str, float]) -> float:
    """Error bucket for TotalAssets == TotalLiabilities + Equity.

    Buckets mirror secfsdstools: 0 (exact), 1 (<1%), 5 (<5%), 10 (<10%),
    100 (>=10%). Returns NaN if any of the three inputs is missing.
    """
    a, l, e = resolved.get("TotalAssets"), resolved.get("TotalLiabilities"), resolved.get("Equity")
    if pd.isna(a) or pd.isna(l) or pd.isna(e) or a == 0:
        return np.nan
    err = abs(a - (l + e)) / abs(a)
    if err == 0:
        return 0
    for thr, cat in [(0.01, 1), (0.05, 5), (0.10, 10)]:
        if err < thr:
            return cat
    return 100


def sign_violations(resolved: dict[str, float]) -> list[str]:
    """Return canonical fields whose value violates its EXPECTED_SIGN."""
    out = []
    for f in CANONICAL_FIELDS:
        v = resolved.get(f)
        if pd.isna(v):
            continue
        sign = EXPECTED_SIGN[f]
        if sign == "+" and v < 0:
            out.append(f)
        elif sign == "-" and v > 0:
            out.append(f)
    return out
```

- [ ] **Step 4: Run** `pytest tests/unit_tests/test_globalfs_mapping.py -v` → all pass (full mapping suite green).

- [ ] **Step 5: Commit**
```bash
git add src/globalfs/mapping.py tests/unit_tests/test_globalfs_mapping.py
git commit -m "feat(globalfs): coverage_score, expected-sign check, AssetsEqLiabEquity_cat buckets"
```

---

## Task 4: US bridge adapter (FULL end-to-end, no API key)

Proves the whole pipeline with data already on disk (`small_data/`, 2022Q1–2025Q2). Reads secfsdstools **joined, pre-standardizer** data, reshapes into fact rows, then runs through the same mapping engine. This is the reference implementation every other adapter mirrors.

**Files:**
- Create: `src/globalfs/adapters/base.py`
- Create: `src/globalfs/adapters/us.py`
- Test: `tests/unit_tests/test_globalfs_us_adapter.py`
- Test fixture: `tests/fixtures/globalfs/us_joined_sample.parquet` (recorded, small)

- [ ] **Step 1: Write the failing test**
Create `tests/unit_tests/test_globalfs_us_adapter.py`:
```python
"""Unit tests for the US secfsdstools bridge adapter.

Uses a small recorded joined-data fixture so the test needs no secfsdstools
data on disk and runs in CI. A separate @pytest.mark.live test exercises the
real collector against small_data/.
"""
from pathlib import Path

import pandas as pd
import pytest

from src.globalfs.adapters.us import joined_to_facts
from src.globalfs.schema import FACT_COLUMNS, validate_fact_frame
from src.globalfs import mapping

FIXTURE = Path(__file__).parent.parent / "fixtures" / "globalfs" / "us_joined_sample.parquet"


def _joined_sample() -> pd.DataFrame:
    # Minimal secfsdstools-joined shape: one Apple 10-K, FY, a few tags.
    return pd.DataFrame([
        # cik, adsh, tag, value, coreg, report(stmt), qtrs, ddate, form, fy, fp, filed, name, uom
        dict(cik=320193, adsh="0000320193-23-000106", tag="Revenues", value=383285e6,
             coreg="", report="IS", qtrs=4, ddate="20230930", form="10-K",
             fy=2023, fp="FY", filed="20231103", name="APPLE INC", uom="USD"),
        dict(cik=320193, adsh="0000320193-23-000106", tag="CostOfRevenue", value=214137e6,
             coreg="", report="IS", qtrs=4, ddate="20230930", form="10-K",
             fy=2023, fp="FY", filed="20231103", name="APPLE INC", uom="USD"),
        dict(cik=320193, adsh="0000320193-23-000106", tag="Assets", value=352583e6,
             coreg="", report="BS", qtrs=0, ddate="20230930", form="10-K",
             fy=2023, fp="FY", filed="20231103", name="APPLE INC", uom="USD"),
        dict(cik=320193, adsh="0000320193-23-000106", tag="Liabilities", value=290437e6,
             coreg="", report="BS", qtrs=0, ddate="20230930", form="10-K",
             fy=2023, fp="FY", filed="20231103", name="APPLE INC", uom="USD"),
        dict(cik=320193, adsh="0000320193-23-000106", tag="StockholdersEquity", value=62146e6,
             coreg="", report="BS", qtrs=0, ddate="20230930", form="10-K",
             fy=2023, fp="FY", filed="20231103", name="APPLE INC", uom="USD"),
    ])


def test_joined_to_facts_produces_valid_fact_frame():
    facts = joined_to_facts(_joined_sample())
    assert list(facts.columns) == FACT_COLUMNS
    validate_fact_frame(facts)
    assert (facts["market"] == "us").all()
    assert (facts["accounting_standard"] == "US-GAAP").all()
    assert (facts["consolidated"]).all()               # coreg == "" -> consolidated
    assert set(facts["period_type"]) == {"FY"}         # US emits FY only
    # BS rows carry null period_start; IS rows carry a duration
    bs = facts[facts["stmt"] == "BS"]
    assert bs["period_start"].isna().all()
    assert (bs["period_end"] == "2023-09-30").all()


def test_us_facts_map_to_canonical_apple_numbers():
    facts = joined_to_facts(_joined_sample())
    canon = mapping.map_facts_to_canonical(facts)
    assert len(canon) == 1
    row = canon.iloc[0]
    assert row["Revenue"] == pytest.approx(383285e6)
    assert row["GrossProfit"] == pytest.approx(383285e6 - 214137e6)
    assert row["TotalAssets"] == pytest.approx(352583e6)
    assert row["AssetsEqLiabEquity_cat"] == 0  # 352583 == 290437 + 62146


@pytest.mark.live
def test_us_adapter_live_against_small_data():
    from src.globalfs.adapters.us import USAdapter
    facts = USAdapter().extract_facts_for_cik(320193)  # Apple, uses small_data/
    validate_fact_frame(facts)
    assert len(facts) > 0
```

- [ ] **Step 2: Run test to verify it fails**
Run: `pytest tests/unit_tests/test_globalfs_us_adapter.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'src.globalfs.adapters.us'`.

- [ ] **Step 3: Write minimal implementation**
Create `src/globalfs/adapters/base.py`:
```python
"""Adapter contract. Every market adapter implements these three methods.

Adapters know NOTHING about the canonical schema — they only emit FactFrames
(pandas DataFrames with schema.FACT_COLUMNS). The mapping layer is downstream.
"""
from __future__ import annotations

from abc import ABC, abstractmethod

import pandas as pd


class Adapter(ABC):
    market: str  # 'us' | 'kr' | 'jp' | 'eu'

    @abstractmethod
    def list_filings(self, period_range: tuple[int, int], universe: str | None = None):
        """Discover filings over [start_year, end_year].

        universe: optional NAMED universe (knowledge/universes/<name>.csv, one
        global_id per row — see registry.load_universe_file). None means all
        registry entities for this market."""

    @abstractmethod
    def fetch(self, filing_ref):
        """Download one filing's raw payload, caching to raw_dir(market)."""

    @abstractmethod
    def extract_facts(self, payload) -> pd.DataFrame:
        """Turn one raw payload into a FactFrame (own-period contexts only)."""
```
Create `src/globalfs/adapters/us.py`:
```python
"""US bridge adapter: secfsdstools joined pre-standardizer data -> FactFrame.

No download: reads the local secfsdstools cache (small_data/ in this repo) via
the same collector chain as src/prudence_score.py, but stops BEFORE .present()
so we keep raw joined native us-gaap tags. US emits FY only (10-K); 10-Q interim
stays in the existing secfsdstools workflow, out of the canonical layer per spec.
"""
from __future__ import annotations

import pandas as pd

from src.globalfs.adapters.base import Adapter
from src.globalfs.schema import coerce_fact_frame, validate_fact_frame

# secfsdstools joined 'report' codes -> our stmt codes.
_REPORT_TO_STMT = {"BS": "BS", "IS": "IS", "CF": "CF"}


def _iso(yyyymmdd) -> str | None:
    if pd.isna(yyyymmdd):
        return None
    s = str(int(yyyymmdd))
    return f"{s[0:4]}-{s[4:6]}-{s[6:8]}"


def _fy_period_start(ddate_iso: str | None) -> str | None:
    """Approximate FY period_start as one year before period_end.

    secfsdstools joined data does not carry an explicit period_start for every
    row; FY duration facts span ~1 year. period_end (ddate) is authoritative;
    period_start is derived for duration (IS/CF) rows only.
    """
    if ddate_iso is None:
        return None
    y, m, d = ddate_iso.split("-")
    return f"{int(y) - 1}-{m}-{d}"


def joined_to_facts(joined: pd.DataFrame) -> pd.DataFrame:
    """Reshape a secfsdstools joined DataFrame into a FactFrame.

    Expected input columns (secfsdstools num+pre joined): cik, adsh, tag, value,
    coreg, report, qtrs, ddate, form, fy, fp, filed, name, uom.
    Only FY rows (fp == 'FY') are emitted — US canonical is annual-only.
    Only own-period rows are kept (secfsdstools ReportPeriodRawFilter upstream).
    """
    df = joined.copy()
    df = df[df["fp"] == "FY"]
    df = df[df["report"].isin(_REPORT_TO_STMT)]

    # CRITICAL: build `out` on df's index. `pd.DataFrame()` followed by scalar
    # assignment creates a ZERO-ROW column, and every later Series assignment
    # aligns to that empty index — the function would silently return an empty
    # FactFrame.
    out = pd.DataFrame(index=df.index)
    out["market"] = "us"
    out["entity_id"] = df["cik"].astype(int).astype(str)
    out["entity_name"] = df["name"]
    out["fiscal_year"] = df["fy"].astype("Int64")
    out["period_type"] = "FY"
    out["stmt"] = df["report"].map(_REPORT_TO_STMT)
    ddate_iso = df["ddate"].map(_iso)
    out["period_end"] = ddate_iso
    # BS facts are instant -> null period_start; IS/CF get a derived 1yr span.
    out["period_start"] = [
        None if stmt == "BS" else _fy_period_start(pe)
        for stmt, pe in zip(out["stmt"], ddate_iso)
    ]
    out["concept"] = df["tag"]
    out["value"] = df["value"].astype(float)
    out["currency"] = df["uom"].fillna("USD")
    out["consolidated"] = df["coreg"].fillna("") == ""   # main coreg == consolidated
    out["accounting_standard"] = "US-GAAP"
    out["filing_date"] = df["filed"].map(_iso)
    out["is_amendment"] = df["form"].astype(str).str.contains("/A", na=False)
    out["mapped_via_anchor"] = False
    out["source_filing_id"] = "us:" + df["adsh"].astype(str)

    facts = coerce_fact_frame(out.reset_index(drop=True))
    validate_fact_frame(facts)
    return facts


class USAdapter(Adapter):
    market = "us"

    def list_filings(self, period_range):
        raise NotImplementedError("US bridge reads local secfsdstools cache; see extract_facts_for_cik")

    def fetch(self, filing_ref):
        raise NotImplementedError("US bridge does not download; data is local")

    def extract_facts(self, payload) -> pd.DataFrame:
        return joined_to_facts(payload)

    def extract_facts_for_cik(self, cik: int) -> pd.DataFrame:
        """Collect one company's 10-K joined data from the local cache -> facts."""
        from secfsdstools.e_collector.companycollecting import CompanyReportCollector
        from secfsdstools.u_usecases.bulk_loading import default_postloadfilter

        collector = CompanyReportCollector.get_company_collector(
            ciks=[cik], forms_filter=["10-K"], stmt_filter=["BS", "IS", "CF"]
        )
        joined = default_postloadfilter(collector.collect()).join()
        # joined is a JoinedDataBag; get the merged pre+num DataFrame.
        return joined_to_facts(joined.get_joined_df() if hasattr(joined, "get_joined_df") else joined.pre_num_df)
```
NOTE for the implementer: the exact accessor for the merged frame on a secfsdstools `JoinedDataBag` (`.get_joined_df()` vs `.pre_num_df`) must be confirmed against the installed version — the code tries `get_joined_df()` then falls back. Verify with `python -c "from secfsdstools... ; print([a for a in dir(bag) if not a.startswith('__')])"` and pin the correct attribute; keep the column-rename shim in `joined_to_facts` matching the real column names (secfsdstools uses `report` for the statement code and `coreg` for the co-registrant).

Then create the fixture parquet:
```bash
python - <<'PY'
import pandas as pd
from pathlib import Path
p = Path("tests/fixtures/globalfs"); p.mkdir(parents=True, exist_ok=True)
# Regenerate the same sample the test builds, so the parquet stays a checked-in
# record even if secfsdstools is unavailable.
rows = [
 dict(cik=320193, adsh="0000320193-23-000106", tag="Revenues", value=383285e6, coreg="", report="IS", qtrs=4, ddate=20230930, form="10-K", fy=2023, fp="FY", filed=20231103, name="APPLE INC", uom="USD"),
 dict(cik=320193, adsh="0000320193-23-000106", tag="CostOfRevenue", value=214137e6, coreg="", report="IS", qtrs=4, ddate=20230930, form="10-K", fy=2023, fp="FY", filed=20231103, name="APPLE INC", uom="USD"),
 dict(cik=320193, adsh="0000320193-23-000106", tag="Assets", value=352583e6, coreg="", report="BS", qtrs=0, ddate=20230930, form="10-K", fy=2023, fp="FY", filed=20231103, name="APPLE INC", uom="USD"),
 dict(cik=320193, adsh="0000320193-23-000106", tag="Liabilities", value=290437e6, coreg="", report="BS", qtrs=0, ddate=20230930, form="10-K", fy=2023, fp="FY", filed=20231103, name="APPLE INC", uom="USD"),
 dict(cik=320193, adsh="0000320193-23-000106", tag="StockholdersEquity", value=62146e6, coreg="", report="BS", qtrs=0, ddate=20230930, form="10-K", fy=2023, fp="FY", filed=20231103, name="APPLE INC", uom="USD"),
]
pd.DataFrame(rows).to_parquet(p/"us_joined_sample.parquet", index=False)
print("wrote", p/"us_joined_sample.parquet")
PY
```

- [ ] **Step 4: Run test to verify it passes**
Run: `pytest tests/unit_tests/test_globalfs_us_adapter.py -v`
Expected: 2 passed, 1 skipped (the `live` test). To confirm the live path works locally: `pytest tests/unit_tests/test_globalfs_us_adapter.py -m live -v` → 1 passed (needs `small_data/` present).

- [ ] **Step 5: Commit**
```bash
git add src/globalfs/adapters/base.py src/globalfs/adapters/us.py tests/unit_tests/test_globalfs_us_adapter.py tests/fixtures/globalfs/us_joined_sample.parquet
git commit -m "feat(globalfs): US secfsdstools bridge adapter with end-to-end mapping"
```

---

## Task 5: FX module (ECB rates)

Values are stored in native currency; FX is a separate parquet keyed `(currency, date)`, built from ECB daily reference rates. Query layer converts on demand: period-end rate for balance-sheet items, period-average for income/cash-flow items. No silent conversion.

**Open item to verify early (spec):** ECB reference rates — confirm KRW coverage and the weekend/holiday convention for period-end lookups. **Step 3 includes an explicit KRW-coverage check.**

**Files:**
- Create: `src/globalfs/fx.py`
- Test: `tests/unit_tests/test_globalfs_fx.py`
- Test fixture: `tests/fixtures/globalfs/ecb_rates_sample.parquet`

- [ ] **Step 1: Write the failing test**
Create `tests/unit_tests/test_globalfs_fx.py`:
```python
"""Unit tests for FX conversion helpers."""
import pandas as pd
import pytest

from src.globalfs import fx


def _rates():
    # EUR is base (rate 1.0 by convention). Rates = units of currency per EUR.
    return pd.DataFrame([
        {"currency": "USD", "date": "2023-09-29", "rate": 1.0596},
        {"currency": "USD", "date": "2023-09-28", "rate": 1.0561},
        {"currency": "KRW", "date": "2023-09-29", "rate": 1436.5},
        {"currency": "KRW", "date": "2023-09-27", "rate": 1430.0},
    ])


def test_period_end_rate_exact_date(tmp_path):
    rp = fx._write(_rates(), tmp_path / "r.parquet")
    assert fx.period_end_rate("USD", "2023-09-29", rates_path=rp) == pytest.approx(1.0596)


def test_period_end_rate_falls_back_to_prior_business_day(tmp_path):
    # 2023-09-30 is a Saturday: no ECB fixing -> use latest on/before that date.
    rp = fx._write(_rates(), tmp_path / "r.parquet")
    assert fx.period_end_rate("KRW", "2023-09-30", rates_path=rp) == pytest.approx(1436.5)


def test_period_average_rate_over_window(tmp_path):
    rp = fx._write(_rates(), tmp_path / "r.parquet")
    avg = fx.period_average_rate("USD", "2023-09-28", "2023-09-29", rates_path=rp)
    assert avg == pytest.approx((1.0561 + 1.0596) / 2)


def test_convert_uses_period_end_for_bs_and_average_for_is(tmp_path):
    rp = fx._write(_rates(), tmp_path / "r.parquet")
    # 1,436,500,000 KRW of assets at 2023-09-30 -> EUR via period-end rate
    eur = fx.convert(1_436_500_000, "KRW", "EUR", stmt="BS",
                     period_end="2023-09-30", period_start=None, rates_path=rp)
    assert eur == pytest.approx(1_436_500_000 / 1436.5)


def test_convert_raises_on_missing_currency(tmp_path):
    rp = fx._write(_rates(), tmp_path / "r.parquet")
    with pytest.raises(KeyError, match="JPY"):
        fx.period_end_rate("JPY", "2023-09-29", rates_path=rp)
```

- [ ] **Step 2: Run** `pytest tests/unit_tests/test_globalfs_fx.py -v` → FAIL (`No module named src.globalfs.fx`).

- [ ] **Step 3: Write minimal implementation**
Create `src/globalfs/fx.py`:
```python
"""FX conversion over an ECB daily-reference-rate parquet keyed (currency, date).

Convention: rates are 'units of CURRENCY per 1 EUR' (ECB's native quotation).
To convert an amount in CURRENCY to EUR: amount / rate. To convert EUR->CUR:
amount * rate. Cross rates (e.g. KRW->USD) go via EUR.

Balance-sheet items use the period-END rate; income/cash-flow items use the
period-AVERAGE rate over [period_start, period_end]. Conversion is always
explicit — nothing in the pipeline auto-converts stored native values.
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd

from src.globalfs.storage import fx_path


def _write(df: pd.DataFrame, path: Path) -> Path:  # test/build helper
    path.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(path, index=False)
    return path


def _load(rates_path: Path | None) -> pd.DataFrame:
    path = rates_path or fx_path()
    df = pd.read_parquet(path)
    return df.sort_values("date")


def period_end_rate(currency: str, date: str, rates_path: Path | None = None) -> float:
    """Latest rate on or before `date` (handles ECB weekend/holiday gaps)."""
    if currency == "EUR":
        return 1.0
    df = _load(rates_path)
    df = df[df["currency"] == currency]
    if df.empty:
        raise KeyError(f"no ECB rates for currency {currency}")
    on_or_before = df[df["date"] <= date]
    if on_or_before.empty:
        raise KeyError(f"no ECB rate for {currency} on or before {date}")
    return float(on_or_before.iloc[-1]["rate"])


def period_average_rate(currency: str, start: str, end: str,
                        rates_path: Path | None = None) -> float:
    """Mean of daily rates within [start, end] inclusive."""
    if currency == "EUR":
        return 1.0
    df = _load(rates_path)
    df = df[(df["currency"] == currency) & (df["date"] >= start) & (df["date"] <= end)]
    if df.empty:
        raise KeyError(f"no ECB rates for {currency} in [{start}, {end}]")
    return float(df["rate"].mean())


def convert(amount: float, from_ccy: str, to_ccy: str, *, stmt: str,
            period_end: str, period_start: str | None,
            rates_path: Path | None = None) -> float:
    """Convert `amount` from_ccy->to_ccy using the item-type-appropriate rate.

    BS -> period-end rate; IS/CF -> period-average over the reporting window.
    """
    if from_ccy == to_ccy:
        return amount
    if stmt == "BS" or period_start is None:
        r_from = period_end_rate(from_ccy, period_end, rates_path)
        r_to = period_end_rate(to_ccy, period_end, rates_path)
    else:
        r_from = period_average_rate(from_ccy, period_start, period_end, rates_path)
        r_to = period_average_rate(to_ccy, period_start, period_end, rates_path)
    eur = amount / r_from            # to EUR
    return eur * r_to                # EUR to target


def build_ecb_parquet(dest: Path | None = None) -> Path:
    """Download the ECB daily reference-rate history and write the FX parquet.

    ECB publishes the full history as a single zipped CSV (eurofxref-hist.zip).
    Columns are Date + one column per currency; we melt to (currency, date, rate).
    VERIFY EARLY: confirm 'KRW' appears in the ECB column set (it does in the
    daily reference rates) and that the resulting parquet has KRW rows spanning
    the target years, else Korea conversions fail. Run:
        python -c "import pandas as pd; d=pd.read_parquet('data/globalfs/fx/ecb_rates.parquet'); print(sorted(d.currency.unique())); print(d[d.currency=='KRW'].date.agg(['min','max']))"
    """
    import io
    import urllib.request
    import zipfile

    url = "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-hist.zip"
    with urllib.request.urlopen(url) as resp:               # noqa: S310 (trusted host)
        z = zipfile.ZipFile(io.BytesIO(resp.read()))
    raw = pd.read_csv(z.open(z.namelist()[0]))
    raw = raw.rename(columns={"Date": "date"})
    value_cols = [c for c in raw.columns if c not in ("date",) and not c.startswith("Unnamed")]
    melted = raw.melt(id_vars="date", value_vars=value_cols,
                      var_name="currency", value_name="rate")
    melted = melted.dropna(subset=["rate"])
    melted["rate"] = pd.to_numeric(melted["rate"], errors="coerce")
    melted = melted.dropna(subset=["rate"])
    out = dest or fx_path()
    melted[["currency", "date", "rate"]].to_parquet(out, index=False)
    return out
```
Create the fixture:
```bash
python - <<'PY'
import pandas as pd
from pathlib import Path
p = Path("tests/fixtures/globalfs"); p.mkdir(parents=True, exist_ok=True)
pd.DataFrame([
 {"currency":"USD","date":"2023-09-29","rate":1.0596},
 {"currency":"USD","date":"2023-09-28","rate":1.0561},
 {"currency":"KRW","date":"2023-09-29","rate":1436.5},
 {"currency":"KRW","date":"2023-09-27","rate":1430.0},
]).to_parquet(p/"ecb_rates_sample.parquet", index=False)
print("ok")
PY
```

- [ ] **Step 4: Run** `pytest tests/unit_tests/test_globalfs_fx.py -v` → 5 passed.

- [ ] **Step 5: Commit**
```bash
git add src/globalfs/fx.py tests/unit_tests/test_globalfs_fx.py tests/fixtures/globalfs/ecb_rates_sample.parquet
git commit -m "feat(globalfs): ECB FX parquet with period-end/period-average conversion"
```

---

## Task 6: Entity registry builder skeleton

`knowledge/global_companies.csv` extends the `companies_info.csv` pattern with a market-namespaced `global_id`. Universes are named filter files over this registry. Build the schema + loader + a market-agnostic append helper now; the per-market master downloaders (DART `corpCode.xml`, EDINET code list, filings.xbrl.org entity index) are stubs the adapters fill in later.

**Files:**
- Create: `src/globalfs/registry.py`
- Test: `tests/unit_tests/test_globalfs_registry.py`

- [ ] **Step 1: Write the failing test**
Create `tests/unit_tests/test_globalfs_registry.py`:
```python
"""Unit tests for the entity registry."""
import pandas as pd
import pytest

from src.globalfs import registry


def test_registry_columns():
    assert registry.REGISTRY_COLUMNS == [
        "global_id", "market", "local_id", "name", "ticker",
        "sector_code", "sector_scheme",
    ]


def test_make_global_id():
    assert registry.make_global_id("kr", "00126380") == "kr:00126380"
    assert registry.make_global_id("us", 320193) == "us:320193"


def test_append_entities_dedups_on_global_id(tmp_path):
    path = tmp_path / "global_companies.csv"
    a = pd.DataFrame([{"global_id": "kr:1", "market": "kr", "local_id": "1",
                       "name": "A", "ticker": "", "sector_code": "K64",
                       "sector_scheme": "KSIC"}])
    registry.append_entities(a, path=path)
    registry.append_entities(a, path=path)  # duplicate
    out = pd.read_csv(path, dtype=str)
    assert len(out) == 1


def test_load_universe_filters_by_id_list(tmp_path):
    path = tmp_path / "global_companies.csv"
    df = pd.DataFrame([
        {"global_id": "kr:1", "market": "kr", "local_id": "1", "name": "A",
         "ticker": "", "sector_code": "", "sector_scheme": ""},
        {"global_id": "kr:2", "market": "kr", "local_id": "2", "name": "B",
         "ticker": "", "sector_code": "", "sector_scheme": ""},
    ])
    registry.append_entities(df, path=path)
    uni = registry.load_universe(["kr:2"], registry_path=path)
    assert list(uni["global_id"]) == ["kr:2"]


def test_load_universe_file_reads_named_id_list(tmp_path):
    # Universe file format: knowledge/universes/<name>.csv with ONE column
    # `global_id`, one id per row. Comments/blank rows are not supported.
    reg_path = tmp_path / "global_companies.csv"
    registry.append_entities(pd.DataFrame([
        {"global_id": "kr:1", "market": "kr", "local_id": "1", "name": "A",
         "ticker": "", "sector_code": "", "sector_scheme": ""},
        {"global_id": "kr:2", "market": "kr", "local_id": "2", "name": "B",
         "ticker": "", "sector_code": "", "sector_scheme": ""},
    ]), path=reg_path)
    uni_dir = tmp_path / "universes"
    uni_dir.mkdir()
    (uni_dir / "kospi_large.csv").write_text("global_id\nkr:2\n")
    uni = registry.load_universe_file("kospi_large", universes_dir=uni_dir,
                                      registry_path=reg_path)
    assert list(uni["global_id"]) == ["kr:2"]


def test_load_universe_file_missing_raises(tmp_path):
    with pytest.raises(FileNotFoundError, match="no_such"):
        registry.load_universe_file("no_such", universes_dir=tmp_path)
```

- [ ] **Step 2: Run** `pytest tests/unit_tests/test_globalfs_registry.py -v` → FAIL.

- [ ] **Step 3: Write minimal implementation**
Create `src/globalfs/registry.py`:
```python
"""Entity registry: knowledge/global_companies.csv.

One row per issuer per market. global_id = '<market>:<local_id>' e.g.
kr:00126380 (DART corp_code), jp:E02144 (EDINET code), eu:<LEI>, us:320193 (CIK).
Universes are named id-list filter files over this registry.
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd

_KNOWLEDGE = Path(__file__).resolve().parent.parent.parent / "knowledge"
DEFAULT_PATH = _KNOWLEDGE / "global_companies.csv"

REGISTRY_COLUMNS = [
    "global_id", "market", "local_id", "name", "ticker",
    "sector_code", "sector_scheme",
]


def make_global_id(market: str, local_id) -> str:
    return f"{market}:{local_id}"


# NOTE: every function resolves its default path AT CALL TIME (`path or
# DEFAULT_PATH`), never in the `def` line. A `def f(path=DEFAULT_PATH)` default
# is bound at import time and cannot be redirected by tests monkeypatching
# `registry.DEFAULT_PATH` — the Task 12c list_filings test relies on this.
def append_entities(df: pd.DataFrame, path: Path | None = None) -> Path:
    """Append rows to the registry CSV, deduped on global_id (first wins)."""
    path = path or DEFAULT_PATH
    df = df[REGISTRY_COLUMNS].astype(str)
    if path.exists():
        existing = pd.read_csv(path, dtype=str)
        df = pd.concat([existing, df], ignore_index=True)
    df = df.drop_duplicates(subset="global_id", keep="first")
    path.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(path, index=False)
    return path


def load_registry(path: Path | None = None) -> pd.DataFrame:
    return pd.read_csv(path or DEFAULT_PATH, dtype=str)


def load_universe(global_ids: list[str],
                  registry_path: Path | None = None) -> pd.DataFrame:
    reg = load_registry(registry_path)
    return reg[reg["global_id"].isin(global_ids)].reset_index(drop=True)


UNIVERSES_DIR = _KNOWLEDGE / "universes"


def load_universe_file(name: str, universes_dir: Path | None = None,
                       registry_path: Path | None = None) -> pd.DataFrame:
    """Load a NAMED universe: knowledge/universes/<name>.csv.

    Universe file format: exactly one column `global_id`, one id per row, e.g.
        global_id
        kr:00126380
        kr:00164742
    Returns the registry rows for those ids (so callers get local_id/name too).
    Ids missing from the registry are silently dropped — the coverage report
    surfaces the gap.
    """
    universes_dir = universes_dir or UNIVERSES_DIR
    path = Path(universes_dir) / f"{name}.csv"
    if not path.exists():
        raise FileNotFoundError(f"no universe file '{name}': {path}")
    ids = pd.read_csv(path, dtype=str)["global_id"].dropna().tolist()
    return load_universe(ids, registry_path=registry_path)


# --- per-market master builders (skeletons; adapters flesh these out) ---
def build_kr_master(dart_corpcode_xml: Path) -> pd.DataFrame:
    """Parse DART corpCode.xml (~120k corps) -> registry rows. STUB.

    corpCode.xml element schema: <list><corp_code/><corp_name/><stock_code/>
    <modify_date/></list>. Map corp_code->local_id, corp_name->name,
    stock_code->ticker, market='kr', sector_scheme='KSIC' (sector_code filled
    later from a separate KSIC lookup — leave blank in v1).
    """
    raise NotImplementedError("Task 8 fills this using OpenDartReader corp_codes")


def build_jp_master(edinet_codelist_csv: Path) -> pd.DataFrame:
    """Parse the EDINET code list -> registry rows. STUB (Task 9)."""
    raise NotImplementedError("Task 9")


def build_eu_master() -> pd.DataFrame:
    """Pull filings.xbrl.org entity index -> registry rows. STUB (Task 10)."""
    raise NotImplementedError("Task 10")
```

- [ ] **Step 4: Run** `pytest tests/unit_tests/test_globalfs_registry.py -v` → 6 passed.

- [ ] **Step 5: Commit**
```bash
git add src/globalfs/registry.py tests/unit_tests/test_globalfs_registry.py
git commit -m "feat(globalfs): entity registry schema, loader, universe filter"
```

---

## Task 7: Ingestion state / resume module

Backfills are multi-day. State records **every attempted request key with its outcome** (ok / empty / failed). `empty` is terminal (never re-queried — otherwise resume re-burns quota on filings that will never exist). Failures go to `{market}_failures.jsonl`; after 3 attempts a filing is quarantined and surfaces in the coverage report. KR also persists a daily request budget.

**Files:**
- Create: `src/globalfs/state.py`
- Test: `tests/unit_tests/test_globalfs_state.py`

- [ ] **Step 1: Write the failing test**
Create `tests/unit_tests/test_globalfs_state.py`:
```python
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
```

- [ ] **Step 2: Run** `pytest tests/unit_tests/test_globalfs_state.py -v` → FAIL.

- [ ] **Step 3: Write minimal implementation**
Create `src/globalfs/state.py`:
```python
"""Resumable ingest state.

State JSON (state/<market>_ingest.json):
  {
    "attempts": {"<request_key>": {"outcome": "ok|empty|failed", "n": <int>, "reason": <str|null>}},
    "budget": {"date": "YYYY-MM-DD", "used": <int>}
  }
A request_key uniquely identifies a (entity, year, period, basis) request.
- ok / empty  -> terminal, always skipped on resume.
- failed      -> retriable until n>=QUARANTINE_AFTER, then quarantined (skipped).
Failures are additionally appended to state/<market>_failures.jsonl for a
retry command and the coverage report.
"""
from __future__ import annotations

import datetime as _dt
import json
from pathlib import Path

from src.globalfs.storage import state_path as _default_state_path
from src.globalfs.storage import failures_path as _default_failures_path

QUARANTINE_AFTER = 3


class BudgetExhausted(RuntimeError):
    """Raised by an adapter when the market's daily request budget is spent.

    The CLI catches this SPECIFICALLY (before the per-filing failure handler)
    and stops the run cleanly — it must NOT be recorded as a 'failed' outcome,
    or resume would burn retries on filings that were never attempted."""


class IngestState:
    def __init__(self, market: str, state_path: Path | None = None,
                 failures_path: Path | None = None, daily_budget: int | None = None):
        self.market = market
        self._state_path = state_path or _default_state_path(market)
        self._failures_path = failures_path or _default_failures_path(market)
        self.daily_budget = daily_budget
        self._data = {"attempts": {}, "budget": {"date": None, "used": 0}}
        if self._state_path.exists():
            self._data = json.loads(self._state_path.read_text())
            self._data.setdefault("attempts", {})
            self._data.setdefault("budget", {"date": None, "used": 0})

    # --- outcomes ---
    def record(self, key: str, outcome: str, reason: str | None = None) -> None:
        assert outcome in {"ok", "empty", "failed"}, outcome
        prev = self._data["attempts"].get(key, {"n": 0})
        n = prev["n"] + 1 if outcome == "failed" else prev["n"]
        self._data["attempts"][key] = {"outcome": outcome, "n": n, "reason": reason}
        if outcome == "failed":
            self._append_failure(key, reason)

    def should_skip(self, key: str) -> bool:
        a = self._data["attempts"].get(key)
        if a is None:
            return False
        if a["outcome"] in {"ok", "empty"}:
            return True
        return a["n"] >= QUARANTINE_AFTER   # quarantined failures are skipped

    def is_quarantined(self, key: str) -> bool:
        a = self._data["attempts"].get(key)
        return bool(a and a["outcome"] == "failed" and a["n"] >= QUARANTINE_AFTER)

    def outcome_counts(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for a in self._data["attempts"].values():
            counts[a["outcome"]] = counts.get(a["outcome"], 0) + 1
        return counts

    def quarantined_keys(self) -> list[str]:
        return [k for k in self._data["attempts"] if self.is_quarantined(k)]

    def reset_retriable_failures(self) -> int:
        """Drop non-quarantined 'failed' attempts so the next ingest re-tries
        them (the `retry` CLI command). Quarantined keys stay skipped; their
        failure count is preserved. Returns the number of keys requeued."""
        retriable = [
            k for k, a in self._data["attempts"].items()
            if a["outcome"] == "failed" and a["n"] < QUARANTINE_AFTER
        ]
        for k in retriable:
            del self._data["attempts"][k]
        return len(retriable)

    # --- daily budget (KR) ---
    def consume_budget(self) -> bool:
        """Return True if a request is permitted today; decrement the budget."""
        if self.daily_budget is None:
            return True
        today = _dt.date.today().isoformat()
        b = self._data["budget"]
        if b["date"] != today:
            b["date"], b["used"] = today, 0
        if b["used"] >= self.daily_budget:
            return False
        b["used"] += 1
        return True

    # --- persistence ---
    def save(self) -> None:
        self._state_path.parent.mkdir(parents=True, exist_ok=True)
        self._state_path.write_text(json.dumps(self._data, indent=2))

    def _append_failure(self, key: str, reason: str | None) -> None:
        self._failures_path.parent.mkdir(parents=True, exist_ok=True)
        rec = {"key": key, "reason": reason, "ts": _dt.datetime.utcnow().isoformat()}
        with self._failures_path.open("a") as fh:
            fh.write(json.dumps(rec) + "\n")
```

- [ ] **Step 4: Run** `pytest tests/unit_tests/test_globalfs_state.py -v` → 7 passed.

- [ ] **Step 5: Commit**
```bash
git add src/globalfs/state.py tests/unit_tests/test_globalfs_state.py
git commit -m "feat(globalfs): resumable ingest state with terminal-empty and quarantine"
```

---

## Task 8: Korea adapter (OpenDART) — skeleton + fixture-driven parsing

**New dependency.** OpenDartReader wraps the official DART `fnlttSinglAcntAll` endpoint. Rows carry `account_id` = IFRS taxonomy code (the canonical mapping key). Consolidated vs separate via `CFS`/`OFS`. `reprt_code`: **11011=annual, 11012=HY(반기), 11013=Q1(1분기), 11014=Q3(3분기)** (Q2 half-year = 11012). Free API key, ~20k requests/day → daily-budget-gated backfill.

**Open items to verify early (spec) — do these as Step 0 checks before writing the adapter:**
- Confirm DART amounts are raw won across all filers (units).
- Confirm OpenDART daily quota and whether multiple keys are ToS-permitted.
- `account_id` sometimes `-표준계정과목아님-` (non-standard) with only Korean `account_nm` → fallback map keyed on `account_nm`.
- Some K-IFRS filers report income only via CIS (`sj_div=CIS`) → map CIS to IS when IS absent.

### Task 8a: add dependency

- [ ] **Step 1:** Add to `environment.yml` under `pip:`: `- OpenDartReader>=0.2.2`
- [ ] **Step 2:** `conda env update -f environment.yml --prune` then `python -c "import OpenDartReader; print(OpenDartReader.__version__ if hasattr(OpenDartReader,'__version__') else 'ok')"` → prints ok/version.
- [ ] **Step 3:** Commit
```bash
git add environment.yml
git commit -m "build(globalfs): add OpenDartReader dependency for KR adapter"
```

### Task 8b: KR fact extraction (fixture-driven, no API key)

**Files:**
- Create: `src/globalfs/adapters/kr.py`
- Create: `mapping/kifrs.csv` (seed a few rows now; Task 11 completes)
- Test: `tests/unit_tests/test_globalfs_kr_adapter.py`
- Fixture: `tests/fixtures/globalfs/kr_finstate_sample.json` (a trimmed real `finstate_all` payload — record once with a key, then scrub to ~10 rows)

- [ ] **Step 1: Write the failing test**
Create `tests/unit_tests/test_globalfs_kr_adapter.py`:
```python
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
```

- [ ] **Step 2: Run** `pytest tests/unit_tests/test_globalfs_kr_adapter.py -v` → FAIL.

- [ ] **Step 3: Write minimal implementation**
Create `mapping/kifrs.csv` (seed; Task 11 completes to all 22 fields):
```csv
taxonomy,native_concept,canonical_field,priority,weight
kifrs,ifrs-full_Revenue,Revenue,1,1
kifrs,ifrs-full_RevenueFromContractsWithCustomers,Revenue,2,1
kifrs,ifrs-full_Assets,TotalAssets,1,1
kifrs,ifrs-full_Equity,Equity,1,1
kifrs,ifrs-full_Liabilities,TotalLiabilities,1,1
kifrs,krname:영업이익,OperatingIncome,1,1
```
Create `src/globalfs/adapters/kr.py`:
```python
"""Korea adapter over OpenDartReader (DART fnlttSinglAcntAll).

extract_facts emits OWN-PERIOD facts only (thstrm = current period; comparative
frmtrm/bfefrmtrm columns are ignored). Interim IS/CF rows are cumulative from
FY start (DART reprt_code semantics). Consolidated vs separate via CFS/OFS.

Mapping key is `account_id` (IFRS taxonomy code). When account_id is
'-표준계정과목아님-' (non-standard), we fall back to a namespaced Korean label
'krname:<account_nm>' so a fallback mapping row can still catch high-frequency
names; the coverage report breaks out "unmapped because non-standard account_id".
"""
from __future__ import annotations

import time

import pandas as pd

from src.globalfs.adapters.base import Adapter
from src.globalfs.schema import coerce_fact_frame, validate_fact_frame
from src.globalfs.state import IngestState

# DART report codes. Q2 half-year uses the HY(반기) code 11012; no separate Q2.
REPRT_CODE = {"FY": "11011", "HY": "11012", "Q1": "11013", "Q3": "11014"}

# DART sj_div (statement division) -> our stmt. CIS (comprehensive income) is
# CONDITIONALLY mapped to IS: only when the payload has no plain-IS rows at all
# (some K-IFRS filers report income solely via CIS). When an IS exists, CIS
# rows are dropped entirely — enforced in finstate_rows_to_facts.
_SJ_TO_STMT = {"BS": "BS", "IS": "IS", "CIS": "IS", "CF": "CF"}

_NONSTANDARD = "-표준계정과목아님-"
_KR_REQUEST_SPACING_S = 0.0  # DART is quota-limited, not spacing-limited


def _won(amount: str | float | None) -> float | None:
    """Parse a DART amount ('1,234,000' raw won, may be '', '-') to float."""
    if amount in (None, "", "-"):
        return None
    if isinstance(amount, (int, float)):
        return float(amount)
    return float(str(amount).replace(",", "").strip())


def finstate_rows_to_facts(rows, *, corp_code, entity_name, fiscal_year,
                           period_type, consolidated, filing_date,
                           source_filing_id, is_amendment,
                           period_start, period_end) -> pd.DataFrame:
    """Turn fnlttSinglAcntAll rows (own-period) into a FactFrame.

    `rows` is a list of dicts (or DataFrame records) from OpenDartReader; only
    thstrm_amount (current period) is read. BS rows carry null period_start.
    CIS policy: CIS rows are used (as IS) only when the payload contains no
    plain-IS rows; otherwise they are dropped.
    """
    rows = list(rows)
    has_is = any(r.get("sj_div") == "IS" for r in rows)
    recs = []
    for r in rows:
        if r.get("sj_div") == "CIS" and has_is:
            continue  # a real IS exists -> ignore comprehensive-income lines
        stmt = _SJ_TO_STMT.get(r.get("sj_div"))
        if stmt is None:
            continue
        value = _won(r.get("thstrm_amount"))
        if value is None:
            continue
        acct = r.get("account_id")
        concept = f"krname:{r.get('account_nm')}" if acct == _NONSTANDARD else acct
        recs.append({
            "market": "kr", "entity_id": corp_code, "entity_name": entity_name,
            "fiscal_year": fiscal_year, "period_type": period_type,
            "period_start": None if stmt == "BS" else period_start,
            "period_end": period_end, "stmt": stmt, "concept": concept,
            "value": value, "currency": r.get("currency", "KRW"),
            "consolidated": consolidated, "accounting_standard": "K-IFRS",
            "filing_date": filing_date, "is_amendment": is_amendment,
            "mapped_via_anchor": False, "source_filing_id": source_filing_id,
        })
    facts = coerce_fact_frame(pd.DataFrame(recs))
    validate_fact_frame(facts)
    return facts


class KRAdapter(Adapter):
    market = "kr"

    def __init__(self, api_key: str, state: IngestState | None = None,
                 daily_budget: int = 18000):
        import OpenDartReader
        self.dart = OpenDartReader(api_key)
        # SINGLE shared state instance. The CLI constructs IngestState (with
        # the daily budget) and passes it in, so budget consumption and
        # outcome records persist through the SAME save() call. If the adapter
        # created its own second instance, the adapter's budget counter would
        # never be saved: the CLI's save() would write a stale budget, a
        # same-day resume would restart the quota from zero, and post-quota
        # errors would be recorded as 'failed' — burning retries toward
        # quarantine for filings that were never actually attempted.
        self.state = state or IngestState("kr", daily_budget=daily_budget)

    def list_filings(self, period_range):
        """Yield (corp_code, year, period_type, consolidated) request keys for
        the universe × years × {FY,HY,Q1,Q3} × {CFS,OFS}.
        STUB here — Task 12c REPLACES this method with the registry-driven
        implementation (complete code in Task 12c Step 3)."""
        raise NotImplementedError("implemented in Task 12c")

    def fetch(self, filing_ref):
        """Call finstate_all for one (corp, year, period, basis).

        OpenDartReader signature (finstate_all):
            dart.finstate_all(corp, bsns_year, reprt_code=?, fs_div='CFS'|'OFS')
        where `corp` is corp_code or ticker, bsns_year is e.g. '2023',
        reprt_code from REPRT_CODE, fs_div selects consolidated(CFS)/separate(OFS).
        Returns a DataFrame; empty/None => DART status 013 (not filed) => 'empty'
        outcome (terminal). Respect self.state.consume_budget() before calling.
        """
        corp_code, year, period_type, consolidated = filing_ref
        if not self.state.consume_budget():
            raise RuntimeError("daily DART budget exhausted; resume tomorrow")
        fs_div = "CFS" if consolidated else "OFS"
        if _KR_REQUEST_SPACING_S:
            time.sleep(_KR_REQUEST_SPACING_S)
        df = self.dart.finstate_all(
            corp_code, str(year), reprt_code=REPRT_CODE[period_type], fs_div=fs_div
        )
        return df  # None/empty handled by caller -> record 'empty'

    def extract_facts(self, payload) -> pd.DataFrame:
        """payload = (rows_df, meta_dict). meta carries corp_code, name, year,
        period_type, consolidated, filing_date, source_filing_id, is_amendment,
        period_start, period_end. CIS policy is enforced inside
        finstate_rows_to_facts: CIS rows become IS only when no IS rows exist."""
        rows_df, meta = payload
        rows = rows_df.to_dict("records") if hasattr(rows_df, "to_dict") else rows_df
        return finstate_rows_to_facts(rows, **meta)
```
Record the fixture (once, with a real key — then trim by hand to ~10 rows and scrub):
```bash
# One-time, needs DART_API_KEY. Trim output to ~10 rows before committing.
python - <<'PY'
import os, json, OpenDartReader
d = OpenDartReader(os.environ["DART_API_KEY"])
df = d.finstate_all("00126380", "2023", reprt_code="11011", fs_div="CFS")  # Samsung FY2023 consolidated
df.head(10).to_json("tests/fixtures/globalfs/kr_finstate_sample.json", orient="records", force_ascii=False)
print("wrote fixture")
PY
```
(If no key available at plan-execution time, hand-author the fixture JSON from the `_sample_rows()` shape; the unit test does not read the file, so this is optional for green tests but required for the golden test in Task 13.)

- [ ] **Step 4: Run** `pytest tests/unit_tests/test_globalfs_kr_adapter.py -v` → 5 passed.

- [ ] **Step 5: Commit**
```bash
git add src/globalfs/adapters/kr.py mapping/kifrs.csv tests/unit_tests/test_globalfs_kr_adapter.py tests/fixtures/globalfs/kr_finstate_sample.json
git commit -m "feat(globalfs): KR OpenDART adapter with non-standard account_nm fallback"
```

### Task 8c: KR live smoke test (manual)

- [ ] **Step 1:** Append a `@pytest.mark.live` test to `test_globalfs_kr_adapter.py`:
```python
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
```
- [ ] **Step 2:** Run (manual, with key): `DART_API_KEY=... pytest tests/unit_tests/test_globalfs_kr_adapter.py -m live -v` → passes; confirms raw-won units. Without key: `pytest ...` skips it.
- [ ] **Step 3:** Commit
```bash
git add tests/unit_tests/test_globalfs_kr_adapter.py
git commit -m "test(globalfs): KR live smoke test verifying raw-won units"
```

---

## Task 9: Japan adapter (edinet-tools) — skeleton

**New dependency, alpha — PIN THE VERSION.** edinet-tools exposes typed metrics plus a full `raw_facts` XBRL bag. Select `jppfs` (J-GAAP) vs `jpigp` (IFRS) by the filing's declared accounting standard. Interim = semiannual (HY). v1 ingests **HY/FY only** (quarterly securities reports skipped). Request spacing 3–5 s.

**Open item to verify early (spec) — Step 0 check:** confirm `raw_facts` exposes XBRL context start/end dates and applies `decimals` scaling, and check BS/IS/CF completeness on both J-GAAP and IFRS filers.

### Task 9a: add pinned dependency

- [ ] **Step 1:** Add to `environment.yml` under `pip:`: `- edinet-tools==<PINNED_VERSION>` (resolve the exact latest at execution time: `pip index versions edinet-tools`; record it in the plan PR description).
- [ ] **Step 2:** `conda env update -f environment.yml --prune` then `python -c "import edinet_tools; print('ok')"`.
- [ ] **Step 3:** Commit `git commit -am "build(globalfs): pin edinet-tools for JP adapter"`.

### Task 9b: JP fact extraction (fixture-driven)

**Files:**
- Create: `src/globalfs/adapters/jp.py`
- Create: `mapping/jppfs.csv`, `mapping/jpigp.csv` (seed rows; Task 11 completes)
- Test: `tests/unit_tests/test_globalfs_jp_adapter.py`
- Fixture: `tests/fixtures/globalfs/jp_rawfacts_sample.json`

- [ ] **Step 1: Write the failing test**
Create `tests/unit_tests/test_globalfs_jp_adapter.py`:
```python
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
```

- [ ] **Step 2: Run** → FAIL.

- [ ] **Step 3: Write minimal implementation**
Create `mapping/jppfs.csv` (seed):
```csv
taxonomy,native_concept,canonical_field,priority,weight
jppfs,jppfs_cor:NetSales,Revenue,1,1
jppfs,jppfs_cor:Assets,TotalAssets,1,1
jppfs,jppfs_cor:NetAssets,Equity,1,1
jppfs,jppfs_cor:Liabilities,TotalLiabilities,1,1
jppfs,jppfs_cor:OperatingIncome,OperatingIncome,1,1
```
Create `mapping/jpigp.csv` (seed):
```csv
taxonomy,native_concept,canonical_field,priority,weight
jpigp,jpigp_cor:RevenueIFRS,Revenue,1,1
jpigp,jpigp_cor:AssetsIFRS,TotalAssets,1,1
jpigp,jpigp_cor:EquityIFRS,Equity,1,1
jpigp,jpigp_cor:LiabilitiesIFRS,TotalLiabilities,1,1
```
Create `src/globalfs/adapters/jp.py`:
```python
"""Japan adapter over edinet-tools (alpha — pinned).

edinet-tools yields typed metrics plus a full `raw_facts` XBRL bag; we use
raw_facts for complete BS/IS/CF. Facts are already `decimals`-scaled by the lib
(verify — see live test). Own-period only: keep facts whose context matches the
report's own period; drop comparative prior-year contexts. v1 emits HY/FY only.
Taxonomy: jppfs (J-GAAP) vs jpigp (IFRS), chosen by declared standard.
"""
from __future__ import annotations

import time

import pandas as pd

from src.globalfs.adapters.base import Adapter
from src.globalfs.schema import coerce_fact_frame, validate_fact_frame

_JP_REQUEST_SPACING_S = 4.0  # 3-5 s spacing per spec


def select_taxonomy(accounting_standard: str) -> str:
    return "jpigp" if accounting_standard == "IFRS" else "jppfs"


def raw_facts_to_facts(raw_facts, *, entity_id, entity_name, fiscal_year,
                       period_type, accounting_standard, consolidated,
                       filing_date, source_filing_id, is_amendment,
                       own_period_start, own_period_end) -> pd.DataFrame:
    """raw_facts (list of dicts) -> FactFrame, own-period contexts only.

    Own-period rule: a BS fact is own-period iff context_end == own_period_end;
    an IS/CF fact iff context_start == own_period_start AND context_end ==
    own_period_end. Everything else (comparatives) is dropped.
    """
    recs = []
    for f in raw_facts:
        stmt = f.get("stmt")
        if stmt not in {"BS", "IS", "CF"}:
            continue
        cs, ce = f.get("context_start"), f.get("context_end")
        if stmt == "BS":
            if ce != own_period_end:
                continue
            ps = None
        else:
            if cs != own_period_start or ce != own_period_end:
                continue
            ps = own_period_start
        recs.append({
            "market": "jp", "entity_id": entity_id, "entity_name": entity_name,
            "fiscal_year": fiscal_year, "period_type": period_type,
            "period_start": ps, "period_end": own_period_end, "stmt": stmt,
            "concept": f["concept"], "value": float(f["value"]),
            "currency": f.get("unit", "JPY"), "consolidated": consolidated,
            "accounting_standard": accounting_standard, "filing_date": filing_date,
            "is_amendment": is_amendment, "mapped_via_anchor": False,
            "source_filing_id": source_filing_id,
        })
    facts = coerce_fact_frame(pd.DataFrame(recs))
    validate_fact_frame(facts)
    return facts


class JPAdapter(Adapter):
    market = "jp"

    def __init__(self, api_key: str):
        import edinet_tools  # noqa: F401
        self.api_key = api_key

    def list_filings(self, period_range):
        """Discover HY + FY securities reports (有価証券報告書 / 半期報告書) for the
        universe over the year range via edinet-tools document listing. Skip
        quarterly securities reports (四半期報告書) entirely per spec.
        STUB here — Task 12c REPLACES this with the full implementation."""
        raise NotImplementedError("implemented in Task 12c")

    def fetch(self, filing_ref):
        """Download one EDINET document's XBRL and extract raw_facts via
        edinet-tools. Cache the raw zip under raw_dir('jp'). Respect
        _JP_REQUEST_SPACING_S between calls. Returns (raw_facts, meta).
        STUB here — Task 12c REPLACES this with the full implementation."""
        raise NotImplementedError("implemented in Task 12c")

    def extract_facts(self, payload) -> pd.DataFrame:
        raw_facts, meta = payload
        return raw_facts_to_facts(raw_facts, **meta)
```
Create the fixture file (seed matches the unit-test sample; Task 13 REPLACES it with a real recorded Toyota payload):
```bash
python - <<'PY'
import json
from pathlib import Path
p = Path("tests/fixtures/globalfs"); p.mkdir(parents=True, exist_ok=True)
rows = [
 {"concept": "jppfs_cor:NetSales", "value": 45095325000000.0,
  "context_start": "2023-04-01", "context_end": "2024-03-31",
  "stmt": "IS", "unit": "JPY"},
 {"concept": "jppfs_cor:Assets", "value": 90114296000000.0,
  "context_start": None, "context_end": "2024-03-31",
  "stmt": "BS", "unit": "JPY"},
]
(p / "jp_rawfacts_sample.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1))
print("wrote", p / "jp_rawfacts_sample.json")
PY
```

- [ ] **Step 4: Run** `pytest tests/unit_tests/test_globalfs_jp_adapter.py -v` → 2 passed.

- [ ] **Step 5: Commit**
```bash
git add src/globalfs/adapters/jp.py mapping/jppfs.csv mapping/jpigp.csv tests/unit_tests/test_globalfs_jp_adapter.py tests/fixtures/globalfs/jp_rawfacts_sample.json
git commit -m "feat(globalfs): JP edinet-tools adapter with own-period filtering"
```

### Task 9c: JP live smoke test verifying raw_facts context dates + decimals

- [ ] **Step 1:** Append a `@pytest.mark.live` test asserting a fetched Toyota FY filing's `raw_facts` entries expose non-null `context_end` and that a known line item (NetSales ~4.5e13 for FY2024) is in the expected magnitude (proves `decimals` scaling applied). Note in the test docstring: this is the spec's "verify early" for JP.
- [ ] **Step 2:** Run manually with `EDINET_API_KEY`. Without key: skipped.
- [ ] **Step 3:** Commit `test(globalfs): JP live smoke test verifying raw_facts context dates and scaling`.

---

## Task 10: EU adapter (xbrl-filings-api + own xBRL-JSON extractor) — skeleton

**New dependency.** `xbrl-filings-api` for discovery/download (filings.xbrl.org, FY2020+, ~28 jurisdictions). Own extractor over per-filing xBRL-JSON: **filter to default-context facts (no segment/geography dimensions) and own-period only** before emitting — dimensional facts share the same concept as consolidated totals. Extension tags resolved via anchoring to the nearest core IFRS concept **only when the core concept is absent**, flagged `mapped_via_anchor`. ESEF = annual, consolidated-only. EU emits FY only.

**Open items to verify early (spec) — Step 0 checks:**
- filings.xbrl.org: multiple records per (LEI, period) — language versions, resubmissions — pick one deterministically (latest processed / English).
- Whether the API exposes anchoring data (extension→core linkbases). **If not exposed, anchoring degrades gracefully: emit only core-tag facts, `mapped_via_anchor` stays all-False, coverage drops for extension-heavy filers — documented, not fatal.**

### Task 10a: add dependency

- [ ] **Step 1:** Add `- xbrl-filings-api>=1.0` to `environment.yml` pip deps.
- [ ] **Step 2:** `conda env update -f environment.yml --prune`; `python -c "import xbrl_filings_api; print('ok')"`.
- [ ] **Step 3:** Commit `build(globalfs): add xbrl-filings-api for EU adapter`.

### Task 10b: EU xBRL-JSON fact extraction (fixture-driven)

**Files:**
- Create: `src/globalfs/adapters/eu.py`
- Create: `mapping/esef.csv` (seed; Task 11 completes)
- Test: `tests/unit_tests/test_globalfs_eu_adapter.py`
- Fixture: `tests/fixtures/globalfs/eu_xbrljson_sample.json` (trimmed OIM xBRL-JSON)

- [ ] **Step 1: Write the failing test**
Create `tests/unit_tests/test_globalfs_eu_adapter.py`:
```python
"""Unit tests for the EU xBRL-JSON extractor (fixture-driven)."""
import pytest

from src.globalfs.adapters.eu import xbrl_json_to_facts
from src.globalfs.schema import FACT_COLUMNS, validate_fact_frame


def _oim():
    # Minimal xBRL-JSON (OIM) 'facts' map. One default-context Revenue, one
    # dimensional (segment) Revenue that MUST be filtered out, one prior-year.
    return {
        "facts": {
            "f1": {"dimensions": {"concept": "ifrs-full:Revenue",
                                   "entity": "lei:SAP", "period": "2023-01-01/2023-12-31",
                                   "unit": "iso4217:EUR"},
                   "value": "31207000000"},
            "f2": {"dimensions": {"concept": "ifrs-full:Revenue",
                                   "entity": "lei:SAP", "period": "2023-01-01/2023-12-31",
                                   "unit": "iso4217:EUR",
                                   "ifrs-full:OperatingSegmentsMember": "sap:CloudMember"},
                   "value": "12000000000"},
            "f3": {"dimensions": {"concept": "ifrs-full:Assets",
                                   "entity": "lei:SAP", "period": "2023-12-31",
                                   "unit": "iso4217:EUR"},
                   "value": "70000000000"},
            "f4": {"dimensions": {"concept": "ifrs-full:Revenue",
                                   "entity": "lei:SAP", "period": "2022-01-01/2022-12-31",
                                   "unit": "iso4217:EUR"},
                   "value": "30871000000"},
        }
    }


def test_extractor_keeps_default_context_own_period_only():
    facts = xbrl_json_to_facts(
        _oim(), entity_id="SAP_LEI", entity_name="SAP SE", fiscal_year=2023,
        filing_date="2024-02-27", source_filing_id="eu:SAP-2023",
        is_amendment=False, own_duration="2023-01-01/2023-12-31",
        own_instant="2023-12-31",
    )
    assert list(facts.columns) == FACT_COLUMNS
    validate_fact_frame(facts)
    rev = facts[facts["concept"] == "ifrs-full:Revenue"]
    assert len(rev) == 1                     # f2 (dimensional) + f4 (prior yr) dropped
    assert rev["value"].iloc[0] == 31207000000.0
    assert (facts["period_type"] == "FY").all()
    assert (facts["consolidated"]).all()     # ESEF detailed tagging = consolidated
    assert (facts["accounting_standard"] == "IFRS").all()
    # BS instant fact carries null period_start
    assets = facts[facts["concept"] == "ifrs-full:Assets"]
    assert assets["period_start"].isna().all()


_DUR = "2023-01-01/2023-12-31"


def _kwargs():
    return dict(entity_id="e", entity_name="E", fiscal_year=2023,
                filing_date="2024-01-01", source_filing_id="eu:e",
                is_amendment=False, own_duration=_DUR, own_instant="2023-12-31")


def test_anchored_fact_not_promoted_when_core_present():
    oim = {"facts": {
        "core": {"dimensions": {"concept": "ifrs-full:Revenue", "entity": "e",
                                "period": _DUR, "unit": "iso4217:EUR"},
                 "value": "100"},
        "ext": {"dimensions": {"concept": "sap:SoftwareRevenueExt", "entity": "e",
                               "period": _DUR, "unit": "iso4217:EUR"},
                "value": "40", "_anchor": "ifrs-full:Revenue"},
    }}
    facts = xbrl_json_to_facts(oim, **_kwargs())
    # core Revenue present -> the anchored extension is NOT promoted to Revenue.
    rev = facts[facts["concept"] == "ifrs-full:Revenue"]
    assert len(rev) == 1 and rev["value"].iloc[0] == 100.0
    # the extension fact is preserved under its own concept, unflagged (it was
    # not used via anchoring); it stays visible/mappable in the fact store.
    ext = facts[facts["concept"] == "sap:SoftwareRevenueExt"]
    assert len(ext) == 1
    assert bool(ext["mapped_via_anchor"].iloc[0]) is False


def test_anchored_fact_promoted_to_core_concept_when_core_absent():
    oim = {"facts": {
        "ext": {"dimensions": {"concept": "sap:SoftwareRevenueExt", "entity": "e",
                               "period": _DUR, "unit": "iso4217:EUR"},
                "value": "40", "_anchor": "ifrs-full:Revenue"},
    }}
    facts = xbrl_json_to_facts(oim, **_kwargs())
    # core Revenue ABSENT -> the anchored value is emitted UNDER THE CORE
    # concept (so fixed esef.csv mapping rows can match it), flagged so screens
    # can exclude anchored provenance.
    rev = facts[facts["concept"] == "ifrs-full:Revenue"]
    assert len(rev) == 1 and rev["value"].iloc[0] == 40.0
    assert bool(rev["mapped_via_anchor"].iloc[0]) is True
```

- [ ] **Step 2: Run** → FAIL.

- [ ] **Step 3: Write minimal implementation**
Create `mapping/esef.csv` (seed):
```csv
taxonomy,native_concept,canonical_field,priority,weight
esef,ifrs-full:Revenue,Revenue,1,1
esef,ifrs-full:RevenueFromContractsWithCustomers,Revenue,2,1
esef,ifrs-full:Assets,TotalAssets,1,1
esef,ifrs-full:Equity,Equity,1,1
esef,ifrs-full:Liabilities,TotalLiabilities,1,1
```
Create `src/globalfs/adapters/eu.py`:
```python
"""EU adapter: xbrl-filings-api discovery + own xBRL-JSON (OIM) fact extractor.

The extractor is the delicate part. filings.xbrl.org serves per-filing OIM
xBRL-JSON. We MUST, before emitting:
  1. keep DEFAULT-CONTEXT facts only — drop any fact whose `dimensions` carry a
     segment/geography axis (anything beyond concept/entity/period/unit/language),
     because dimensional breakdowns reuse the same concept as the consolidated
     total and would double-count.
  2. keep OWN-PERIOD facts only — duration facts must match own_duration
     ('start/end'), instant facts must match own_instant; comparatives dropped.
  3. anchoring: an extension concept carrying an `_anchor` to a core IFRS
     concept is PROMOTED — emitted under the ANCHOR'S CORE concept with
     mapped_via_anchor=True — but ONLY when that core concept is absent from
     the filing's kept facts. This is what makes anchored values reachable by
     the fixed esef.csv mapping rows (mapping tables list core concepts only;
     a company-specific extension name could never match them). When the core
     concept IS present, the extension fact is preserved under its own concept,
     unflagged (visible/queryable/mappable later, per spec). If the API does
     not expose anchoring linkbases (verify early, Task 10c), `_anchor` is
     absent and this path is a no-op — coverage drops for extension-heavy
     filers, not fatal.
ESEF detailed tagging is consolidated-only and annual-only -> consolidated=True,
period_type='FY', accounting_standard='IFRS'.
"""
from __future__ import annotations

import pandas as pd

from src.globalfs.adapters.base import Adapter
from src.globalfs.schema import coerce_fact_frame, validate_fact_frame

# Dimension keys that are ALLOWED in a default context. Anything else = a
# segment/geography/other axis -> dimensional fact -> dropped.
_DEFAULT_CONTEXT_KEYS = {"concept", "entity", "period", "unit", "language"}


def _is_default_context(dims: dict) -> bool:
    return set(dims.keys()).issubset(_DEFAULT_CONTEXT_KEYS)


def xbrl_json_to_facts(oim: dict, *, entity_id, entity_name, fiscal_year,
                       filing_date, source_filing_id, is_amendment,
                       own_duration, own_instant) -> pd.DataFrame:
    """OIM xBRL-JSON dict -> FactFrame (default-context, own-period, FY).

    Two passes: pass 1 keeps default-context own-period facts and records which
    concepts are present; pass 2 promotes each anchored extension fact to its
    core anchor concept (mapped_via_anchor=True) IFF the core concept was not
    reported directly — otherwise the extension is kept under its own concept,
    unflagged.
    """
    # --- pass 1: filter and collect ---
    kept: list[dict] = []   # {concept, anchor, value, stmt, ps, pe, unit}
    for fact in oim.get("facts", {}).values():
        dims = fact.get("dimensions", {})
        if not _is_default_context(dims):
            continue  # dimensional fact -> drop
        period = dims.get("period", "")
        is_duration = "/" in period
        if is_duration:
            if period != own_duration:
                continue
            stmt = _classify_stmt(dims["concept"])  # IS/CF for duration facts
            ps, pe = period.split("/")
        else:
            if period != own_instant:
                continue
            stmt = "BS"                              # instant facts are BS
            ps, pe = None, period
        val = fact.get("value")
        if val in (None, ""):
            continue
        kept.append({
            "concept": dims["concept"], "anchor": fact.get("_anchor"),
            "value": float(val), "stmt": stmt, "ps": ps, "pe": pe,
            "unit": dims.get("unit", ""),
        })

    present_concepts = {k["concept"] for k in kept}

    # --- pass 2: anchoring promotion + row assembly ---
    recs = []
    for k in kept:
        concept = k["concept"]
        anchored = False
        if k["anchor"] and k["anchor"] not in present_concepts:
            # core concept absent -> promote the extension value to the core
            # concept so mapping-table rows (which only know core names) match.
            concept = k["anchor"]
            anchored = True
        recs.append({
            "market": "eu", "entity_id": entity_id, "entity_name": entity_name,
            "fiscal_year": fiscal_year, "period_type": "FY",
            "period_start": k["ps"], "period_end": k["pe"], "stmt": k["stmt"],
            "concept": concept, "value": k["value"],
            "currency": _ccy(k["unit"]), "consolidated": True,
            "accounting_standard": "IFRS", "filing_date": filing_date,
            "is_amendment": is_amendment,
            "mapped_via_anchor": anchored,
            "source_filing_id": source_filing_id,
        })
    facts = coerce_fact_frame(pd.DataFrame(recs))
    validate_fact_frame(facts)
    return facts


def _ccy(unit: str) -> str:
    # 'iso4217:EUR' -> 'EUR'
    return unit.split(":")[-1] if unit else "EUR"


def _classify_stmt(concept: str) -> str:
    """Coarse IS/CF split for duration facts by concept namespace/name hints.

    Cash-flow concepts in the IFRS taxonomy contain 'CashFlow'/'CashFlows';
    everything else duration-scoped is treated as IS. BS is handled by the
    instant-context branch, not here. Refined via the mapping CSV downstream —
    stmt is advisory metadata, not a mapping key.
    """
    return "CF" if "CashFlow" in concept else "IS"


class EUAdapter(Adapter):
    market = "eu"

    def list_filings(self, period_range):
        """Query xbrl-filings-api for FY filings in [start,end] for the universe
        (by LEI). Deduplicate multiple records per (LEI, period) — language
        versions / resubmissions — choosing the latest processed English filing.
        STUB here — Task 12c REPLACES this with the full implementation."""
        raise NotImplementedError("implemented in Task 12c")

    def fetch(self, filing_ref):
        """Download the filing's xBRL-JSON via xbrl-filings-api, cache under
        raw_dir('eu'). Returns (oim_dict, meta).
        STUB here — Task 12c REPLACES this with the full implementation."""
        raise NotImplementedError("implemented in Task 12c")

    def extract_facts(self, payload) -> pd.DataFrame:
        oim, meta = payload
        return xbrl_json_to_facts(oim, **meta)
```

- [ ] **Step 4: Run** `pytest tests/unit_tests/test_globalfs_eu_adapter.py -v` → 3 passed.

- [ ] **Step 5: Commit**
```bash
git add src/globalfs/adapters/eu.py mapping/esef.csv tests/unit_tests/test_globalfs_eu_adapter.py tests/fixtures/globalfs/eu_xbrljson_sample.json
git commit -m "feat(globalfs): EU xBRL-JSON extractor with default-context and anchoring flag"
```

### Task 10c: EU live smoke test verifying anchoring availability

- [ ] **Step 1:** Append a `@pytest.mark.live` test that discovers one SAP FY filing via `xbrl-filings-api`, downloads its xBRL-JSON, and asserts (a) ≥1 default-context primary-statement fact extracted, and (b) records whether any `_anchor`/anchoring linkbase data was present (assert-or-warn; the point is to answer the spec's "verify early" — print the finding so the developer decides). 
- [ ] **Step 2:** Run manually (network). Without network: skipped.
- [ ] **Step 3:** Commit `test(globalfs): EU live smoke test probing anchoring exposure`.

---

## Task 11: Complete canonical mapping CSVs (all 22 fields per taxonomy)

Fill each `mapping/<taxonomy>.csv` out to cover all 22 statement fields where the taxonomy has a concept. Iterate against fixtures. Each taxonomy is one red-green-commit cycle. Code changes are limited to extending the two component registries in `mapping.py` (`_SHORT_TERM_DEBT_COMPONENTS`, `_CAPEX_COMPONENTS`) with the per-taxonomy sibling names called out below — sums stay in derivation rules, never in the CSV.

**Files:**
- Modify: `mapping/kifrs.csv`, `mapping/jppfs.csv`, `mapping/jpigp.csv`, `mapping/esef.csv`, `mapping/us_gaap.csv`
- Modify: `src/globalfs/mapping.py` (component registries only)
- Test: extend `tests/unit_tests/test_globalfs_mapping.py`

- [ ] **Step 1: Write the failing test** — append:
```python
import pytest as _pytest


@_pytest.mark.parametrize("taxonomy,min_fields", [
    ("us_gaap", 20), ("kifrs", 18), ("jppfs", 18), ("jpigp", 16), ("esef", 18),
])
def test_mapping_tables_cover_most_canonical_fields(taxonomy, min_fields):
    m = mapping.load_mapping_table(taxonomy)
    covered = set(m["canonical_field"])
    assert len(covered) >= min_fields, (
        f"{taxonomy} covers only {sorted(covered)}"
    )
```

- [ ] **Step 2: Run** `pytest tests/unit_tests/test_globalfs_mapping.py -k cover -v` → FAIL for the under-seeded taxonomies (kifrs/jppfs/jpigp/esef).

- [ ] **Step 3: Fill the CSVs.** For each taxonomy add rows for the missing canonical fields, using the official concept names. Guidance per taxonomy (research each concept against the fixture + the taxonomy's element list; do not invent tags):
  - **kifrs** (IFRS element names, `ifrs-full_` prefix as DART returns them): `CostOfSales`→CostOfRevenue, `GrossProfit`→GrossProfit, `ProfitLossFromOperatingActivities`/`OperatingIncomeLoss`→OperatingIncome, `ProfitLoss`→NetIncome, `BasicEarningsLossPerShare`→EPS_basic, `CurrentAssets`→CurrentAssets, `CashAndCashEquivalents`→Cash, `Inventories`→Inventories, `CurrentLiabilities`→CurrentLiabilities, `NoncurrentPortionOfNoncurrentBorrowings`/`LongtermBorrowings`→LongTermDebt, `ShorttermBorrowings`+`CurrentPortionOfLongtermBorrowings`→ShortTermDebt (NOTE: the *sum* is a derivation — map each single concept in the CSV with its own priority, AND add both concepts to `_SHORT_TERM_DEBT_COMPONENTS["kifrs"]` in `mapping.py` so the Task 3c sibling-sum rule fires when both are present), `NumberOfSharesOutstanding`→SharesOutstanding, `CashFlowsFromUsedInOperatingActivities`→OCF, `...InvestingActivities`→ICF, `...FinancingActivities`→FinancingCF, `PurchaseOfPropertyPlantAndEquipment`→CapEx (weight −1), `DividendsPaid`→DividendsPaid (weight −1). Plus the `krname:<label>` fallback rows for the highest-frequency non-standard accounts observed in the coverage report.
  - **jppfs** (`jppfs_cor:` prefix): `CostOfSales`→CostOfRevenue, `GrossProfit`→GrossProfit, `SellingGeneralAndAdministrativeExpenses`→OperatingExpenses, `OperatingIncome`→OperatingIncome, `ProfitLoss`/`NetIncome`→NetIncome, `TotalCurrentAssets`→CurrentAssets, `CashAndDeposits`→Cash, `Inventories`/`MerchandiseAndFinishedGoods`→Inventories, `TotalCurrentLiabilities`→CurrentLiabilities, `LongTermLoansPayable`→LongTermDebt, `ShortTermLoansPayable`+`CurrentPortionOfLongTermLoansPayable`→ShortTermDebt (map each in the CSV AND register both in `_SHORT_TERM_DEBT_COMPONENTS["jppfs"]`), `NetCashProvidedByUsedInOperatingActivities`→OCF, `...Investing...`→ICF, `...Financing...`→FinancingCF, `PurchaseOfPropertyPlantAndEquipment`→CapEx (−1), `CashDividendsPaid`→DividendsPaid (−1).
  - **jpigp** (`jpigp_cor:` IFRS-for-Japan): IFRS-equivalent names with `IFRS` suffix where the taxonomy uses them (`CostOfSalesIFRS`, `GrossProfitIFRS`, `OperatingProfitLossIFRS`, `ProfitLossIFRS`, `CurrentAssetsIFRS`, `CashAndCashEquivalentsIFRS`, `InventoriesIFRS`, `CurrentLiabilitiesIFRS`, `NetCashProvidedByUsedInOperatingActivitiesIFRS`, etc.).
  - **esef** (`ifrs-full:` prefix — same IFRS taxonomy as EU filers use): `CostOfSales`→CostOfRevenue, `GrossProfit`→GrossProfit, `OperatingExpense`→OperatingExpenses, `ProfitLossFromOperatingActivities`→OperatingIncome, `ProfitLoss`→NetIncome, `BasicEarningsLossPerShare`→EPS_basic, `CurrentAssets`→CurrentAssets, `CashAndCashEquivalents`→Cash, `Inventories`→Inventories, `CurrentLiabilities`→CurrentLiabilities, `NoncurrentPortionOfNoncurrentBorrowings`→LongTermDebt, `CurrentBorrowings`→ShortTermDebt, `NumberOfSharesOutstanding`→SharesOutstanding, `CashFlowsFromUsedInOperatingActivities`→OCF, `...Investing...`→ICF, `...Financing...`→FinancingCF, `PurchaseOfPropertyPlantAndEquipment`→CapEx (−1), `DividendsPaid`→DividendsPaid (−1). Remember debt splits EXCLUDE lease liabilities (v1 policy) — do not map lease-liability concepts to LongTermDebt/ShortTermDebt.
  - **us_gaap**: already near-complete from Task 3a; add any of the 22 still missing (e.g. `PaymentsOfDividendsCommonStock` already there; ensure `SharesOutstanding`, all 3 CF subtotals, GrossProfit present). Also register CapEx siblings: `_CAPEX_COMPONENTS["us_gaap"] = ["PaymentsToAcquirePropertyPlantAndEquipment", "PaymentsToAcquireIntangibleAssets"]` (sum fires only when both are reported; the CSV single-concept pick covers the common one-component case).

- [ ] **Step 4: Run** `pytest tests/unit_tests/test_globalfs_mapping.py -v` → all pass, including coverage parametrize.

- [ ] **Step 5: Commit** (one commit; the CSVs are a single logical unit)
```bash
git add mapping/*.csv tests/unit_tests/test_globalfs_mapping.py
git commit -m "feat(globalfs): complete canonical mapping tables for all taxonomies"
```

---

## Task 12: CLI + Make targets (ingest / map / coverage / retry)

Wire adapters + mapping + state into `python -m globalfs`. Build the map + coverage-report paths first (they only need parquet already on disk from the US adapter — testable without keys), then the ingest orchestration.

**Files:**
- Create: `src/globalfs/cli.py`
- Create: `src/globalfs/__main__.py`
- Create: `src/globalfs/pipeline.py` (facts→canonical driver + coverage report; keeps CLI thin)
- Modify: `Makefile`
- Test: `tests/unit_tests/test_globalfs_cli.py`

### Task 12a: pipeline map driver + coverage report

- [ ] **Step 1: Write the failing test**
Create `tests/unit_tests/test_globalfs_cli.py`:
```python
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
```

- [ ] **Step 2: Run** `pytest tests/unit_tests/test_globalfs_cli.py -v` → FAIL.

- [ ] **Step 3: Write minimal implementation**
Create `src/globalfs/pipeline.py`:
```python
"""Stage drivers: facts parquet -> canonical parquet, and the coverage report."""
from __future__ import annotations

import glob

import pandas as pd

from src.globalfs import mapping, storage


def map_all() -> pd.DataFrame:
    """Read every facts/*/*.parquet, map to canonical, write canonical/all.parquet."""
    paths = glob.glob(str(storage.DATA_ROOT / "facts" / "*" / "*.parquet"))
    frames = [storage.read_parquet(p) for p in paths]
    if not frames:
        canon = pd.DataFrame()
    else:
        facts = pd.concat(frames, ignore_index=True)
        canon = mapping.map_facts_to_canonical(facts)
    storage.write_parquet(canon, storage.canonical_path())
    return canon


def coverage_report() -> pd.DataFrame:
    """Per-market "what am I missing": attempted vs ok vs empty vs failed vs
    quarantined (from ingest state) alongside mapped canonical_rows,
    mean coverage_score, and the AssetsEqLiabEquity validation pass rate.

    Markets appear if they have EITHER state or canonical rows, so a market
    whose every fetch failed still shows up (gaps stay visible, per spec).
    """
    from src.globalfs.state import IngestState

    _MARKETS = ["kr", "jp", "eu", "us"]

    # --- ingest-state side ---
    state_rows = []
    for market in _MARKETS:
        if not storage.state_path(market).exists():
            continue
        st = IngestState(market)
        counts = st.outcome_counts()
        n_quar = len(st.quarantined_keys())
        state_rows.append({
            "market": market,
            "attempted": sum(counts.values()),
            "ok": counts.get("ok", 0),
            "empty": counts.get("empty", 0),
            "failed": counts.get("failed", 0),
            "quarantined": n_quar,
        })
    state_df = pd.DataFrame(state_rows, columns=[
        "market", "attempted", "ok", "empty", "failed", "quarantined"])

    # --- canonical side ---
    canon_cols = ["market", "canonical_rows", "mean_coverage", "validation_pass_rate"]
    path = storage.canonical_path()
    canon = storage.read_parquet(path) if path.exists() else pd.DataFrame()
    if len(canon):
        g = canon.groupby("market")
        canon_df = pd.DataFrame({
            "market": g.size().index,
            "canonical_rows": g.size().values,
            "mean_coverage": g["coverage_score"].mean().values,
            "validation_pass_rate": g["AssetsEqLiabEquity_cat"].apply(
                lambda s: (s <= 5).mean()).values,
        }).reset_index(drop=True)
    else:
        canon_df = pd.DataFrame(columns=canon_cols)

    rep = state_df.merge(canon_df, on="market", how="outer")
    for c in ["attempted", "ok", "empty", "failed", "quarantined", "canonical_rows"]:
        rep[c] = rep[c].fillna(0).astype(int)
    return rep.sort_values("market").reset_index(drop=True)
```

- [ ] **Step 4: Run** `pytest tests/unit_tests/test_globalfs_cli.py -v` → 3 passed.

- [ ] **Step 5: Commit**
```bash
git add src/globalfs/pipeline.py tests/unit_tests/test_globalfs_cli.py
git commit -m "feat(globalfs): facts->canonical map driver and coverage report"
```

### Task 12b: CLI entry points + Make targets

- [ ] **Step 1: Write the failing test** — append to `test_globalfs_cli.py`:
```python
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
```

- [ ] **Step 2: Run** `pytest tests/unit_tests/test_globalfs_cli.py -k cli -v` → FAIL.

- [ ] **Step 3: Write minimal implementation**
Create `src/globalfs/cli.py`:
```python
"""globalfs command-line interface.

    python -m globalfs ingest <market> --years 2021-2025 [--universe NAME]
    python -m globalfs map
    python -m globalfs coverage
    python -m globalfs retry <market>
"""
from __future__ import annotations

import argparse
import sys

from src.globalfs import pipeline

_MARKETS = {"kr", "jp", "eu", "us"}


def _parse_years(s: str) -> tuple[int, int]:
    a, b = s.split("-")
    return int(a), int(b)


def _ingest(market: str, years: tuple[int, int], universe: str | None) -> None:
    """Orchestrate one market's ingest: list_filings -> (skip via state) ->
    fetch -> extract_facts -> append to facts/<market>/<year>.parquet, recording
    every attempted key's outcome (ok/empty/failed) and honoring the daily budget.
    Adapters are constructed here with keys from env (DART_API_KEY / EDINET_API_KEY).
    The per-market wiring calls the adapter's list_filings/fetch/extract_facts.
    """
    from src.globalfs import registry
    from src.globalfs.state import IngestState, BudgetExhausted
    from src.globalfs.storage import facts_path, write_parquet, read_parquet
    import os
    import pandas as pd

    if market == "us":
        _ingest_us(years)
        return

    # ONE IngestState instance per run, shared with the adapter (KR consumes
    # its daily budget through it) so state.save() below persists BOTH the
    # outcome records and the budget counter. Never let an adapter construct
    # a second instance — see KRAdapter.__init__.
    _DAILY_BUDGETS = {"kr": 18000}
    state = IngestState(market, daily_budget=_DAILY_BUDGETS.get(market))
    adapter = _build_adapter(market, state)
    # universe (named file over the registry) -> entity ids; list_filings
    # expands the (entity x year x period x basis) request grid. Task 12c
    # provides each market's implementation.
    for filing_ref in adapter.list_filings(years, universe):
        key = ":".join(str(x) for x in filing_ref)
        if state.should_skip(key):
            continue
        try:
            payload = adapter.fetch(filing_ref)
            if payload is None or _is_empty(payload):
                state.record(key, "empty")
                continue
            facts = adapter.extract_facts(payload)
            _append_facts(market, facts)
            state.record(key, "ok")
        except BudgetExhausted:
            # NOT a per-filing failure: this key was never attempted. Stop
            # cleanly; resume tomorrow re-yields it (no state record written).
            state.save()
            print(f"{market}: daily budget exhausted — stopping cleanly; "
                  f"re-run tomorrow to resume")
            return
        except Exception as exc:  # per-filing isolation: one break never kills the run
            reason = _classify_error(exc)
            state.record(key, "failed", reason=reason)
        finally:
            state.save()


def _ingest_us(years) -> None:
    """US bridge: iterate the registry's us entities, read local secfsdstools
    joined data, write facts. No network, no state budget needed."""
    from src.globalfs.adapters.us import USAdapter
    from src.globalfs import registry
    reg = registry.load_registry()
    us = reg[reg["market"] == "us"]
    ad = USAdapter()
    for local_id in us["local_id"]:
        facts = ad.extract_facts_for_cik(int(local_id))
        facts = facts[facts["fiscal_year"].between(years[0], years[1])]
        _append_facts("us", facts)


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


def _build_adapter(market: str, state):
    """state: the run's shared IngestState — KR consumes its budget via it."""
    import os
    if market == "kr":
        from src.globalfs.adapters.kr import KRAdapter
        return KRAdapter(os.environ["DART_API_KEY"], state=state)
    if market == "jp":
        from src.globalfs.adapters.jp import JPAdapter
        return JPAdapter(os.environ["EDINET_API_KEY"])
    if market == "eu":
        from src.globalfs.adapters.eu import EUAdapter
        return EUAdapter()
    raise ValueError(market)


def _is_empty(payload) -> bool:
    rows = payload[0] if isinstance(payload, tuple) else payload
    return rows is None or (hasattr(rows, "__len__") and len(rows) == 0)


def _classify_error(exc: Exception) -> str:
    name = type(exc).__name__.lower()
    if "parse" in name or "value" in name:
        return "parse"
    if "validation" in name:
        return "validation"
    return "fetch"


def main(argv=None) -> None:
    argv = list(sys.argv[1:] if argv is None else argv)
    p = argparse.ArgumentParser(prog="globalfs")
    sub = p.add_subparsers(dest="cmd", required=True)

    pi = sub.add_parser("ingest")
    pi.add_argument("market")
    pi.add_argument("--years", required=True)
    pi.add_argument("--universe", default=None)

    sub.add_parser("map")
    sub.add_parser("coverage")
    pr = sub.add_parser("retry")
    pr.add_argument("market")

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
    elif args.cmd == "retry":
        # Requeue non-quarantined failures; the next `ingest` run replays them.
        from src.globalfs.state import IngestState
        st = IngestState(args.market)
        n = st.reset_retriable_failures()
        st.save()
        print(f"requeued {n} retriable failure(s) for {args.market}; "
              f"re-run `ingest {args.market}` to replay "
              f"({len(st.quarantined_keys())} quarantined keys untouched)")
```
Create `src/globalfs/__main__.py`:
```python
from src.globalfs.cli import main

if __name__ == "__main__":
    main()
```
Add Make targets (append before `clean:`; add names to `.PHONY`):
```makefile
GFS_YEARS ?= 2021-2025

globalfs-ingest-us:
	$(PY) -m globalfs ingest us --years $(GFS_YEARS)

globalfs-ingest-kr:
	$(PY) -m globalfs ingest kr --years $(GFS_YEARS) --universe $(UNIVERSE)

globalfs-ingest-jp:
	$(PY) -m globalfs ingest jp --years $(GFS_YEARS)

globalfs-map:
	$(PY) -m globalfs map

globalfs-coverage:
	$(PY) -m globalfs coverage
```

- [ ] **Step 4: Run** `pytest tests/unit_tests/test_globalfs_cli.py -v` → all pass. Then smoke the real CLI end-to-end on local US data:
```bash
python -m globalfs map && python -m globalfs coverage
```
Expected: `wrote canonical/all.parquet` then a per-market table (empty until US facts are ingested — run `python -m globalfs ingest us --years 2022-2025` first if the registry has US rows, or accept an empty report).

- [ ] **Step 5: Commit**
```bash
git add src/globalfs/cli.py src/globalfs/__main__.py Makefile tests/unit_tests/test_globalfs_cli.py
git commit -m "feat(globalfs): CLI (ingest/map/coverage/retry) and Make targets"
```

### Task 12c: Per-market ingestion wiring (KR/JP/EU list_filings + fetch, period bounds)

This is where `ingest kr|jp|eu` becomes runnable: it REPLACES the Task 8/9/10 stub methods with registry-driven implementations, adds the period-bounds helper that computes interim `period_start`/`period_end`, and wires `--universe`. After this task, `python -m globalfs ingest kr --years 2023-2023 --universe kospi_large` executes end-to-end (given a DART key and a registry).

**Files:**
- Create: `src/globalfs/periods.py`
- Modify: `src/globalfs/adapters/kr.py` (replace `list_filings` and `fetch`)
- Modify: `src/globalfs/adapters/jp.py` (replace `list_filings` and `fetch`)
- Modify: `src/globalfs/adapters/eu.py` (replace `list_filings` and `fetch`)
- Test: `tests/unit_tests/test_globalfs_periods.py`, extend `tests/unit_tests/test_globalfs_kr_adapter.py`

- [ ] **Step 1: Write the failing tests**
Create `tests/unit_tests/test_globalfs_periods.py`:
```python
"""Unit tests for reporting-period bounds."""
from src.globalfs import periods


def test_kr_period_bounds_are_cumulative_from_fy_start():
    # Interim IS/CF are cumulative from fiscal-year start (spec), so every
    # period_type's bounds begin at Jan 1 for a calendar fiscal year.
    assert periods.kr_period_bounds(2023, "Q1") == ("2023-01-01", "2023-03-31")
    assert periods.kr_period_bounds(2023, "HY") == ("2023-01-01", "2023-06-30")
    assert periods.kr_period_bounds(2023, "Q3") == ("2023-01-01", "2023-09-30")
    assert periods.kr_period_bounds(2023, "FY") == ("2023-01-01", "2023-12-31")


def test_full_year_span_march_year_end():
    # A 12-month fiscal year ending 2024-03-31 spans 2023-04-01..2024-03-31.
    assert periods.full_year_span("2024-03-31") == ("2023-04-01", "2024-03-31")


def test_full_year_span_calendar_year_end():
    assert periods.full_year_span("2023-12-31") == ("2023-01-01", "2023-12-31")
```
Append to `tests/unit_tests/test_globalfs_kr_adapter.py`:
```python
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
```

- [ ] **Step 2: Run to verify failure**
Run: `pytest tests/unit_tests/test_globalfs_periods.py tests/unit_tests/test_globalfs_kr_adapter.py -v`
Expected: FAIL — `No module named 'src.globalfs.periods'` and `NotImplementedError: implemented in Task 12c`.

- [ ] **Step 3: Write the implementations**
Create `src/globalfs/periods.py`:
```python
"""Reporting-period bounds for ingest requests.

Interim IS/CF rows are always CUMULATIVE from fiscal-year start (spec), so
every interim period's bounds begin on the fiscal year's first day.
"""
from __future__ import annotations

import datetime as dt

_PERIOD_END_MONTH_DAY = {"Q1": (3, 31), "HY": (6, 30), "Q3": (9, 30), "FY": (12, 31)}


def kr_period_bounds(year: int, period_type: str) -> tuple[str, str]:
    """Cumulative (period_start, period_end) for a DART request, assuming a
    CALENDAR fiscal year (bsns_year = calendar year).

    The overwhelming majority of KR filers use calendar fiscal years. For the
    rare non-calendar filer, the payload's `thstrm_dt` column carries the
    actual dates and kr.fetch prefers those when parseable — these computed
    bounds are the fallback. Documented approximation, not silent.
    """
    m, d = _PERIOD_END_MONTH_DAY[period_type]
    return f"{year}-01-01", f"{year}-{m:02d}-{d:02d}"


def full_year_span(fy_end: str) -> tuple[str, str]:
    """Full 12-month fiscal-year span ending at fy_end (inclusive).

    Used to compute the normative fiscal_year for interim rows: interim rows
    inherit the PARENT fiscal year, so schema.fiscal_year_for must be called
    on the FULL span, never the interim span. Example: fy_end 2024-03-31 ->
    (2023-04-01, 2024-03-31).
    """
    end = dt.date.fromisoformat(fy_end)
    start = end.replace(year=end.year - 1) + dt.timedelta(days=1)
    return start.isoformat(), fy_end
```
REPLACE `KRAdapter.list_filings` and `KRAdapter.fetch` in `src/globalfs/adapters/kr.py` with:
```python
    def list_filings(self, period_range, universe: str | None = None):
        """Yield (corp_code, year, period_type, consolidated) request keys:
        universe kr entities x years x {FY,HY,Q1,Q3} x {CFS(True),OFS(False)}.
        Korea emits Q1/Q3 (cumulative quarterlies) + HY + FY per spec."""
        from src.globalfs import registry
        start, end = period_range
        reg = (registry.load_universe_file(universe) if universe
               else registry.load_registry())
        kr = reg[reg["market"] == "kr"]
        self._names = dict(zip(kr["local_id"], kr["name"]))  # for fetch meta
        for corp_code in kr["local_id"]:
            for year in range(start, end + 1):
                for period_type in ("FY", "HY", "Q1", "Q3"):
                    for consolidated in (True, False):
                        yield (corp_code, year, period_type, consolidated)

    def fetch(self, filing_ref):
        """One finstate_all call -> (rows_df, meta) payload, or None if the
        company did not file that period/basis (DART status 013 -> 'empty').

        OpenDartReader call:
            dart.finstate_all(corp, bsns_year, reprt_code=?, fs_div='CFS'|'OFS')
        reprt_code: FY=11011, HY=11012, Q1=11013, Q3=11014 (REPRT_CODE).
        Raises BudgetExhausted (never a per-filing failure) when the daily
        quota is spent — the CLI stops cleanly and resumes tomorrow.
        """
        from src.globalfs.schema import fiscal_year_for
        from src.globalfs.state import BudgetExhausted
        from src.globalfs import periods

        corp_code, year, period_type, consolidated = filing_ref
        if not self.state.consume_budget():
            raise BudgetExhausted(f"kr daily budget spent at {corp_code}:{year}")
        fs_div = "CFS" if consolidated else "OFS"
        df = self.dart.finstate_all(
            corp_code, str(year), reprt_code=REPRT_CODE[period_type], fs_div=fs_div
        )
        if df is None or len(df) == 0:
            return None  # orchestrator records 'empty' (terminal)

        ps, pe = periods.kr_period_bounds(year, period_type)
        # Prefer the payload's actual dates when parseable: thstrm_dt looks
        # like '2023.01.01 ~ 2023.12.31' (duration) or '2023.12.31' (instant).
        dt_raw = str(df.iloc[0].get("thstrm_dt", "") or "")
        if "~" in dt_raw:
            a, b = [s.strip().replace(".", "-") for s in dt_raw.split("~")]
            if len(a) == 10 and len(b) == 10:
                ps, pe = a, b

        rcept = str(df.iloc[0].get("rcept_no", "") or "")
        filing_date = (f"{rcept[0:4]}-{rcept[4:6]}-{rcept[6:8]}"
                       if len(rcept) >= 8 else f"{year + 1}-03-31")
        fy_full_start, fy_full_end = periods.kr_period_bounds(year, "FY")
        meta = dict(
            corp_code=corp_code,
            entity_name=getattr(self, "_names", {}).get(corp_code, corp_code),
            # normative fiscal_year from the FULL fiscal-year span; interim
            # rows inherit it (schema.fiscal_year_for contract).
            fiscal_year=fiscal_year_for(fy_full_start, fy_full_end),
            period_type=period_type, consolidated=consolidated,
            filing_date=filing_date, source_filing_id=f"kr:{rcept or corp_code}",
            is_amendment=False,  # DART re-issues under a new rcept_no; latest wins
            period_start=ps, period_end=pe,
        )
        return df, meta
```
REPLACE `JPAdapter.list_filings` and `JPAdapter.fetch` in `src/globalfs/adapters/jp.py` with:
```python
    # EDINET docTypeCode: 120 = annual securities report (有価証券報告書),
    # 160 = semiannual report (半期報告書). Quarterly (140/150) SKIPPED per spec.
    _DOC_TYPES = {"120": "FY", "160": "HY"}

    def list_filings(self, period_range, universe: str | None = None):
        """Yield (doc_id, edinet_code, period_type, period_end) for FY + HY
        filings of universe jp entities.

        EDINET's document index is per-DATE (documents.json?date=...&type=2):
        iterate every day in the range, cache each day's index JSON under
        raw_dir('jp')/index/<date>.json so re-runs are free, filter to
        docTypeCode in _DOC_TYPES and edinetCode in the universe. NOTE:
        edinet-tools wraps this endpoint — pin the exact method against the
        pinned version at implementation time (candidates: client.get_document_list
        / edinet_tools.fetch_documents); the day-index shape below
        (docID/edinetCode/docTypeCode/periodEnd) is the official EDINET v2 API
        response and is stable regardless of wrapper.
        """
        import datetime as dt
        import json
        from src.globalfs import registry
        from src.globalfs.storage import raw_dir

        reg = (registry.load_universe_file(universe) if universe
               else registry.load_registry())
        jp = reg[reg["market"] == "jp"]
        codes = set(jp["local_id"])
        self._names = dict(zip(jp["local_id"], jp["name"]))

        start, end = period_range
        day = dt.date(start, 1, 1)
        last = dt.date(end, 12, 31)
        index_dir = raw_dir("jp") / "index"
        index_dir.mkdir(parents=True, exist_ok=True)
        while day <= last:
            cache = index_dir / f"{day.isoformat()}.json"
            if cache.exists():
                docs = json.loads(cache.read_text())
            else:
                docs = self._fetch_day_index(day)   # respects request spacing
                cache.write_text(json.dumps(docs, ensure_ascii=False))
            for doc in docs:
                if (doc.get("docTypeCode") in self._DOC_TYPES
                        and doc.get("edinetCode") in codes):
                    yield (doc["docID"], doc["edinetCode"],
                           self._DOC_TYPES[doc["docTypeCode"]],
                           doc.get("periodEnd"))
            day += dt.timedelta(days=1)

    def _fetch_day_index(self, day):
        """One documents.json call for `day` via edinet-tools (type=2 = with
        metadata). Sleeps _JP_REQUEST_SPACING_S before the request."""
        time.sleep(_JP_REQUEST_SPACING_S)
        import edinet_tools
        # PIN-TIME TODO: exact wrapper call for the pinned version, e.g.
        #   client = edinet_tools.EdinetClient(api_key=self.api_key)
        #   return client.list_documents(date=day)  # -> list[dict]
        raise NotImplementedError("pin edinet-tools day-index call here")

    def fetch(self, filing_ref):
        """Download one document's XBRL, extract raw_facts -> (raw_facts, meta).

        Steps (edinet-tools; pin exact calls):
          1. time.sleep(_JP_REQUEST_SPACING_S); download doc_id's XBRL zip,
             cache at raw_dir('jp')/<doc_id>.zip (skip download if cached).
          2. raw = edinet_tools raw_facts for the doc (concept, value,
             context_start, context_end, unit + statement role).
          3. accounting_standard from the filing's DEI accountingStandards
             element ('Japan GAAP' -> 'J-GAAP', 'IFRS' -> 'IFRS',
             'US GAAP' -> 'US-GAAP').
          4. own period: period_end from the index row; for FY,
             own_period_start = periods.full_year_span(period_end)[0]; for HY,
             own_period_start = fiscal-year start (HY is cumulative from FY
             start per the interim policy) = full_year_span(fy_end)[0] where
             fy_end = period_end + 6 months.
          5. fiscal_year = schema.fiscal_year_for(*periods.full_year_span(fy_end))
             — the FULL span, so HY inherits the parent FY's fiscal_year.
        """
        from src.globalfs.schema import fiscal_year_for
        from src.globalfs import periods
        import datetime as dt

        doc_id, edinet_code, period_type, period_end = filing_ref
        raw_facts, dei = self._download_and_parse(doc_id)  # pin-time TODO

        if period_type == "FY":
            fy_end = period_end
        else:  # HY: fiscal year ends 6 months after the interim period end
            import calendar
            e = dt.date.fromisoformat(period_end)
            m0 = e.month - 1 + 6
            y2, m2 = e.year + m0 // 12, m0 % 12 + 1
            # SNAP TO MONTH-END. Period ends are month-ends; naive
            # day-preserving +6 months turns 2023-09-30 into 2024-03-30,
            # full_year_span then yields fy_start 2023-03-31 instead of
            # 2023-04-01, and the own-period EXACT-match filter would drop
            # every JP HY IS/CF fact.
            last2 = calendar.monthrange(y2, m2)[1]
            d2 = last2 if e.day == calendar.monthrange(e.year, e.month)[1] \
                else min(e.day, last2)
            fy_end = dt.date(y2, m2, d2).isoformat()
        fy_start, _ = periods.full_year_span(fy_end)

        std_raw = str(dei.get("accountingStandards", "Japan GAAP"))
        standard = ("IFRS" if "IFRS" in std_raw
                    else "US-GAAP" if "US" in std_raw else "J-GAAP")
        meta = dict(
            entity_id=edinet_code,
            entity_name=getattr(self, "_names", {}).get(edinet_code, edinet_code),
            fiscal_year=fiscal_year_for(fy_start, fy_end),
            period_type=period_type, accounting_standard=standard,
            consolidated=True,  # raw_facts consolidated contexts; parent-only
                                # filers surface via dei WhetherConsolidated...
            filing_date=str(dei.get("submitDateTime", ""))[:10],
            source_filing_id=f"jp:{doc_id}", is_amendment=False,
            own_period_start=fy_start, own_period_end=period_end,
        )
        return raw_facts, meta

    def _download_and_parse(self, doc_id):
        """Download + parse one filing via edinet-tools. Cache the zip under
        raw_dir('jp'). Returns (raw_facts:list[dict], dei:dict). PIN-TIME TODO:
        exact edinet-tools calls for the pinned version; validated by the
        Task 9c live smoke test."""
        raise NotImplementedError("pin edinet-tools download/parse calls here")
```
REPLACE `EUAdapter.list_filings` and `EUAdapter.fetch` in `src/globalfs/adapters/eu.py` with:
```python
    def list_filings(self, period_range, universe: str | None = None):
        """Yield xbrl-filings-api Filing objects for FY reports of universe
        LEIs, deduplicated to ONE record per (LEI, period_end).

        filings.xbrl.org has multiple records per (LEI, period): language
        versions and resubmissions (spec 'verify early'). Dedup rule: keep the
        record with the LATEST processed/added timestamp; among equals prefer
        language == 'en'. Deterministic, and the canonical layer's
        latest-filing_date dedup provides a second safety net.
        """
        import xbrl_filings_api as xf
        from src.globalfs import registry

        reg = (registry.load_universe_file(universe) if universe
               else registry.load_registry())
        eu = reg[reg["market"] == "eu"]
        leis = set(eu["local_id"])
        self._names = dict(zip(eu["local_id"], eu["name"]))

        start, end = period_range
        best: dict[tuple, object] = {}
        # Query by period year; the API supports filtering on last_end_date.
        # KNOWN LIMITATION: only the four QUARTER-END dates are queried. The
        # rare filer with a non-quarter-end fiscal year end (e.g. 52/53-week
        # retail calendars, 01-31 year ends) is SILENTLY MISSED here — no
        # request key is ever generated, so it shows up in the coverage report
        # only as a registry entity with zero attempted/canonical rows.
        # Document this in the coverage-report interpretation; widen the date
        # list if such filers matter to a universe.
        for year in range(start, end + 1):
            filings = xf.get_filings(
                filters={"last_end_date": [f"{year}-{m:02d}-{d:02d}"
                                           for m, d in [(12, 31), (3, 31),
                                                        (6, 30), (9, 30)]]},
                sort="-processed_time", max_size=xf.NO_LIMIT,
            )
            for f in filings:
                lei = getattr(f.entity, "identifier", None) if f.entity else None
                if lei not in leis:
                    continue
                key = (lei, str(f.last_end_date))
                cur = best.get(key)
                if cur is None or self._newer(f, cur):
                    best[key] = f
        yield from best.values()

    @staticmethod
    def _newer(a, b) -> bool:
        pa, pb = str(a.processed_time or ""), str(b.processed_time or "")
        if pa != pb:
            return pa > pb
        return str(getattr(a, "language", "")) == "en"

    def fetch(self, filing_ref):
        """Download one filing's xBRL-JSON -> (oim_dict, meta). Caches the JSON
        at raw_dir('eu')/<filing_index>.json; never re-fetched once present."""
        import json
        import urllib.request
        from src.globalfs.schema import fiscal_year_for
        from src.globalfs.storage import raw_dir

        f = filing_ref  # an xbrl-filings-api Filing object
        fid = str(f.filing_index).replace("/", "_")
        cache = raw_dir("eu") / f"{fid}.json"
        if cache.exists():
            oim = json.loads(cache.read_text())
        else:
            with urllib.request.urlopen(f.json_url) as resp:  # noqa: S310
                oim = json.loads(resp.read())
            cache.write_text(json.dumps(oim))

        own_instant = str(f.last_end_date)
        own_duration = self._infer_own_duration(oim, own_instant)
        lei = f.entity.identifier
        ds = own_duration.split("/")[0]
        meta = dict(
            entity_id=lei,
            entity_name=getattr(self, "_names", {}).get(lei, lei),
            fiscal_year=fiscal_year_for(ds, own_instant),
            filing_date=str(f.processed_time or "")[:10],
            source_filing_id=f"eu:{fid}", is_amendment=False,
            own_duration=own_duration, own_instant=own_instant,
        )
        return oim, meta

    @staticmethod
    def _infer_own_duration(oim: dict, own_instant: str) -> str:
        """The filing's own reporting duration = the LONGEST default-context
        duration period ending at own_instant (comparative periods end a year
        earlier; segment periods are excluded by the default-context filter at
        extract time, but excluding them here too keeps the inference clean)."""
        candidates = set()
        for fact in oim.get("facts", {}).values():
            dims = fact.get("dimensions", {})
            if not _is_default_context(dims):
                continue
            period = dims.get("period", "")
            if "/" in period and period.endswith("/" + own_instant.split("T")[0]):
                candidates.add(period)
        if not candidates:
            # 12-month fallback
            from src.globalfs.periods import full_year_span
            s, e = full_year_span(own_instant[:10])
            return f"{s}/{e}"
        return max(candidates, key=_duration_days)


def _duration_days(period: str) -> int:
    import datetime as dt
    a, b = period.split("/")
    return (dt.date.fromisoformat(b[:10]) - dt.date.fromisoformat(a[:10])).days
```
NOTE for the implementer: verify `xbrl_filings_api` attribute names (`filing_index`, `json_url`, `last_end_date`, `processed_time`, `entity.identifier`, `language`, `xf.NO_LIMIT`) against the installed version's docs before running; they are the documented v1 names.

- [ ] **Step 4: Run to verify pass**
Run: `pytest tests/unit_tests/test_globalfs_periods.py tests/unit_tests/test_globalfs_kr_adapter.py -v`
Expected: all pass (KR live test skipped). JP/EU fetch paths carry two clearly-marked `NotImplementedError("pin ...")` seams for the alpha-library calls — they are exercised and closed by the Task 9c / 10c live smoke tests, NOT left as dead ends: closing them is part of this task's definition of done when keys/network are available. Then dry-run the full CLI wiring without keys:
```bash
python -m globalfs ingest kr --years 2023-2023 --universe kospi_large
```
Expected without `DART_API_KEY`: a clean `KeyError: 'DART_API_KEY'` from `_build_adapter` (wiring reached the adapter — no NotImplementedError anywhere in the path).

- [ ] **Step 5: Commit**
```bash
git add src/globalfs/periods.py src/globalfs/adapters/kr.py src/globalfs/adapters/jp.py src/globalfs/adapters/eu.py tests/unit_tests/test_globalfs_periods.py tests/unit_tests/test_globalfs_kr_adapter.py
git commit -m "feat(globalfs): registry-driven per-market ingestion wiring with period bounds"
```

---

## Task 13: Golden-number tests (Samsung, Toyota, SAP)

Canonical output vs hand-verified published figures for ~3 companies per market, catching mapping regressions. These are **fixture-backed** (recorded payloads from Tasks 8/9/10) so they run in CI, plus `@pytest.mark.live` variants that fetch fresh.

**Files:**
- Create: `tests/unit_tests/test_globalfs_golden.py`
- Fixtures: reuse `kr_finstate_sample.json`, `jp_rawfacts_sample.json`, `eu_xbrljson_sample.json` (extend each to a full primary-statement set for the one golden company).

- [ ] **Step 1: Write the failing test**
Create `tests/unit_tests/test_globalfs_golden.py`:
```python
"""Golden-number regression tests: canonical output vs hand-verified figures.

Fixture-backed (CI-safe). Numbers below are the PUBLISHED consolidated figures
for the named fiscal year — fill each `expected` from the company's report when
recording the fixture, and keep a comment citing the source line.
"""
import json
from pathlib import Path

import pytest

from src.globalfs import mapping

FIX = Path(__file__).parent.parent / "fixtures" / "globalfs"


def _canon_from_kr_fixture():
    from src.globalfs.adapters.kr import finstate_rows_to_facts
    rows = json.loads((FIX / "kr_finstate_sample.json").read_text())
    facts = finstate_rows_to_facts(
        rows, corp_code="00126380", entity_name="Samsung Electronics",
        fiscal_year=2023, period_type="FY", consolidated=True,
        filing_date="2024-03-12", source_filing_id="kr:samsung-2023",
        is_amendment=False, period_start="2023-01-01", period_end="2023-12-31")
    return mapping.map_facts_to_canonical(facts).iloc[0]


def test_golden_samsung_fy2023_revenue():
    row = _canon_from_kr_fixture()
    # Samsung FY2023 consolidated revenue = 258,935,494 (million KRW) = 2.58935494e14 won
    assert row["Revenue"] == pytest.approx(258935494000000.0, rel=1e-6)
    assert row["AssetsEqLiabEquity_cat"] <= 1  # balance sheet should reconcile


def _canon_from_jp_fixture():
    from src.globalfs.adapters.jp import raw_facts_to_facts
    raw = json.loads((FIX / "jp_rawfacts_sample.json").read_text())
    facts = raw_facts_to_facts(
        raw, entity_id="E02144", entity_name="TOYOTA MOTOR CORP",
        fiscal_year=2023, period_type="FY", accounting_standard="IFRS",
        consolidated=True, filing_date="2024-06-21",
        source_filing_id="jp:toyota-fy2024", is_amendment=False,
        own_period_start="2023-04-01", own_period_end="2024-03-31")
    return mapping.map_facts_to_canonical(facts).iloc[0]


def test_golden_toyota_fy2023_revenue_and_balance():
    row = _canon_from_jp_fixture()
    # Toyota FY ended 2024-03-31 (fiscal_year 2023), consolidated, IFRS:
    # sales revenues 45,095,325 million yen. CITE the exact line of the
    # 有価証券報告書 when recording the fixture; adjust if the recorded filing
    # differs.
    # TAXONOMY WARNING: Toyota reports under IFRS -> accounting_standard
    # 'IFRS' -> the JPIGP mapping set, NOT jppfs. The Task 9b seed fixture
    # holds jppfs_cor:* concepts and MUST be replaced here with the real
    # recorded Toyota payload (jpigp_cor:*IFRS concepts); every recorded
    # concept needed for the assertions must have a row in mapping/jpigp.csv,
    # otherwise Revenue resolves to NaN and this test fails confusingly.
    assert row["Revenue"] == pytest.approx(45_095_325e6, rel=1e-6)
    assert row["AssetsEqLiabEquity_cat"] <= 1


def _canon_from_eu_fixture():
    from src.globalfs.adapters.eu import xbrl_json_to_facts
    oim = json.loads((FIX / "eu_xbrljson_sample.json").read_text())
    facts = xbrl_json_to_facts(
        oim, entity_id="529900D6BF99LW9R2E68", entity_name="SAP SE",
        fiscal_year=2023, filing_date="2024-02-27",
        source_filing_id="eu:sap-2023", is_amendment=False,
        own_duration="2023-01-01/2023-12-31", own_instant="2023-12-31")
    return mapping.map_facts_to_canonical(facts).iloc[0]


def test_golden_sap_fy2023_revenue_and_balance():
    row = _canon_from_eu_fixture()
    # SAP SE FY2023 consolidated (IFRS): total revenue EUR 31,207 million.
    # CITE the annual-report line when recording the fixture; verify the LEI
    # against the filings.xbrl.org record.
    assert row["Revenue"] == pytest.approx(31_207e6, rel=1e-6)
    assert row["AssetsEqLiabEquity_cat"] <= 1


@pytest.mark.live
def test_golden_samsung_live():
    import os
    from src.globalfs.adapters.kr import KRAdapter, finstate_rows_to_facts
    ad = KRAdapter(os.environ["DART_API_KEY"])
    df = ad.fetch(("00126380", 2023, "FY", True))
    facts = finstate_rows_to_facts(
        df.to_dict("records"), corp_code="00126380", entity_name="Samsung",
        fiscal_year=2023, period_type="FY", consolidated=True,
        filing_date="2024-03-12", source_filing_id="kr:samsung-2023",
        is_amendment=False, period_start="2023-01-01", period_end="2023-12-31")
    row = mapping.map_facts_to_canonical(facts).iloc[0]
    assert row["Revenue"] == pytest.approx(258935494000000.0, rel=1e-3)
```

- [ ] **Step 2: Run** `pytest tests/unit_tests/test_globalfs_golden.py -v` → FAIL (fixtures not yet complete / expected numbers to confirm).

- [ ] **Step 3: Complete the fixtures + expected numbers.** Record a full primary-statement `finstate_all` for Samsung FY2023 (and Toyota via EDINET, SAP via filings.xbrl.org). Trim to the concepts the 22 canonical fields need. Look up each published figure from the company's annual report and write it into the `expected` with a source comment. Extend `mapping/*.csv` if a golden concept is unmapped (this is exactly the coverage-driven iteration the spec describes).

- [ ] **Step 4: Run** `pytest tests/unit_tests/test_globalfs_golden.py -v` → CI (non-live) golden tests pass. Live ones pass when run with keys: `DART_API_KEY=... EDINET_API_KEY=... pytest tests/unit_tests/test_globalfs_golden.py -m live -v`.

- [ ] **Step 5: Commit**
```bash
git add tests/unit_tests/test_globalfs_golden.py tests/fixtures/globalfs/*.json mapping/*.csv
git commit -m "test(globalfs): golden-number regression tests for Samsung/Toyota/SAP"
```

---

## Task 14: MCP layer (2 read-only tools) — LAST

Two read-only tools over `canonical/all.parquet`: `get_financials(company, market, years)` and `screen(filters)`. No ingestion via MCP. Thin wrappers over pandas. The query library (`query.py`) additionally provides the spec's query-layer derivations — `with_margins` (Gross/Operating/Net margins), `discrete_quarters` (Q3d = Q3cum − HY, Q4d = FY − Q3cum, etc.), and `to_currency` (explicit ECB FX: period-end rate for BS, period-average for flows) — as Python functions; the MCP surface stays exactly two tools per spec.

**Files:**
- Create: `src/globalfs/mcp_server.py`
- Create: `src/globalfs/query.py` (pure query functions; MCP + tests both call these)
- Modify: `environment.yml` (add `mcp` SDK)
- Test: `tests/unit_tests/test_globalfs_mcp.py`

### Task 14a: query functions

- [ ] **Step 1: Write the failing test**
Create `tests/unit_tests/test_globalfs_mcp.py`:
```python
"""Unit tests for the query layer backing the MCP tools."""
import pandas as pd
import pytest

from src.globalfs import query


def _canon(tmp_path, monkeypatch):
    monkeypatch.setattr("src.globalfs.storage.DATA_ROOT", tmp_path)
    from src.globalfs.storage import canonical_path, write_parquet
    df = pd.DataFrame([
        {"market": "us", "entity_id": "320193", "entity_name": "APPLE INC",
         "fiscal_year": 2023, "period_type": "FY", "consolidated": True,
         "Revenue": 383285e6, "NetIncome": 97000e6, "TotalAssets": 352583e6,
         "Equity": 62146e6, "coverage_score": 0.9, "AssetsEqLiabEquity_cat": 0,
         "currency": "USD"},
        {"market": "us", "entity_id": "789019", "entity_name": "MICROSOFT",
         "fiscal_year": 2023, "period_type": "FY", "consolidated": True,
         "Revenue": 211915e6, "NetIncome": 72361e6, "TotalAssets": 411976e6,
         "Equity": 206223e6, "coverage_score": 0.95, "AssetsEqLiabEquity_cat": 0,
         "currency": "USD"},
    ])
    write_parquet(df, canonical_path())
    return df


def test_get_financials_by_entity_and_years(tmp_path, monkeypatch):
    _canon(tmp_path, monkeypatch)
    out = query.get_financials(company="320193", market="us", years=[2023])
    assert len(out) == 1
    assert out.iloc[0]["entity_name"] == "APPLE INC"


def test_screen_filters_numeric_and_validation(tmp_path, monkeypatch):
    _canon(tmp_path, monkeypatch)
    out = query.screen({"market": "us", "period_type": "FY",
                        "Equity__gte": 100e9, "AssetsEqLiabEquity_cat__lte": 5})
    assert set(out["entity_id"]) == {"789019"}  # only Microsoft has Equity >= 100B


def test_screen_empty_when_no_match(tmp_path, monkeypatch):
    _canon(tmp_path, monkeypatch)
    out = query.screen({"market": "jp"})
    assert len(out) == 0


def test_with_margins_derives_not_stores():
    # Margins are a QUERY-LAYER derivation (spec: never stored in canonical).
    df = pd.DataFrame([{"Revenue": 200.0, "GrossProfit": 80.0,
                        "OperatingIncome": 40.0, "NetIncome": 20.0}])
    out = query.with_margins(df)
    assert out["GrossMargin"].iloc[0] == pytest.approx(0.40)
    assert out["OperatingMargin"].iloc[0] == pytest.approx(0.20)
    assert out["NetMargin"].iloc[0] == pytest.approx(0.10)


def test_with_margins_null_revenue_gives_null_margins():
    df = pd.DataFrame([{"Revenue": 0.0, "GrossProfit": 5.0,
                        "OperatingIncome": 1.0, "NetIncome": 1.0}])
    out = query.with_margins(df)
    assert out["GrossMargin"].isna().all()


def test_discrete_quarters_derived_from_cumulative():
    # Stored interim rows are CUMULATIVE; discrete quarters derive on demand:
    # Q3d = Q3cum - HYcum, Q4d = FY - Q3cum (Q4 is never stored — spec).
    base = {"market": "kr", "entity_id": "1", "fiscal_year": 2023,
            "consolidated": True, "currency": "KRW"}
    df = pd.DataFrame([
        {**base, "period_type": "HY", "Revenue": 100.0, "OCF": 10.0},
        {**base, "period_type": "Q3", "Revenue": 180.0, "OCF": 18.0},
        {**base, "period_type": "FY", "Revenue": 260.0, "OCF": 30.0},
    ])
    out = query.discrete_quarters(df)
    q3 = out[out["period"] == "Q3d"].iloc[0]
    q4 = out[out["period"] == "Q4d"].iloc[0]
    assert q3["Revenue"] == 80.0 and q3["OCF"] == 8.0
    assert q4["Revenue"] == 80.0 and q4["OCF"] == 12.0
    # HY alone (no Q1 row) cannot produce Q2d; missing inputs -> no row.
    assert "Q2d" not in set(out["period"])


def test_to_currency_converts_bs_at_period_end_rate(tmp_path):
    from src.globalfs import fx
    rates = pd.DataFrame([  # KRW per EUR; 12-31 is a holiday -> falls back to 12-29
        {"currency": "KRW", "date": "2023-12-29", "rate": 1433.66}])
    rp = fx._write(rates, tmp_path / "r.parquet")
    df = pd.DataFrame([{"market": "kr", "entity_id": "1", "fiscal_year": 2023,
                        "period_type": "FY", "consolidated": True,
                        "currency": "KRW", "period_start": "2023-01-01",
                        "period_end": "2023-12-31", "TotalAssets": 1433.66e9,
                        "Revenue": 1433.66e6}])
    out = query.to_currency(df, "EUR", rates_path=rp)
    assert out["TotalAssets"].iloc[0] == pytest.approx(1e9)   # period-end rate
    assert out["Revenue"].iloc[0] == pytest.approx(1e6)       # period-average
    assert out["currency"].iloc[0] == "EUR"
```

- [ ] **Step 2: Run** `pytest tests/unit_tests/test_globalfs_mcp.py -v` → FAIL.

- [ ] **Step 3: Write minimal implementation**
Create `src/globalfs/query.py`:
```python
"""Read-only query functions over canonical/all.parquet. No side effects.

screen() filter DSL: a dict of {column: value} for equality, or
{"col__op": value} where op in {gte, lte, gt, lt}. Screens should filter on
BOTH coverage_score and AssetsEqLiabEquity_cat per the spec — callers pass them
explicitly (e.g. {"AssetsEqLiabEquity_cat__lte": 5, "coverage_score__gte": 0.6}).
"""
from __future__ import annotations

import pandas as pd

from src.globalfs import storage

_OPS = {
    "gte": lambda s, v: s >= v, "lte": lambda s, v: s <= v,
    "gt": lambda s, v: s > v, "lt": lambda s, v: s < v,
}


def _load() -> pd.DataFrame:
    return storage.read_parquet(storage.canonical_path())


def get_financials(company: str, market: str, years=None) -> pd.DataFrame:
    """Return canonical rows for one entity (by entity_id or name substring)."""
    df = _load()
    df = df[df["market"] == market]
    mask = (df["entity_id"].astype(str) == str(company)) | \
           df["entity_name"].str.contains(str(company), case=False, na=False)
    df = df[mask]
    if years:
        df = df[df["fiscal_year"].isin(list(years))]
    return df.reset_index(drop=True)


def screen(filters: dict) -> pd.DataFrame:
    """Filter the canonical table by the filter DSL. Returns matching rows."""
    df = _load()
    for key, val in filters.items():
        if "__" in key:
            col, op = key.rsplit("__", 1)
            df = df[_OPS[op](df[col], val)]
        else:
            df = df[df[key] == val]
    return df.reset_index(drop=True)


# ---------------------------------------------------------------------------
# Query-layer derivations (spec: margins, discrete quarters, and FX conversion
# are DERIVED here on demand — never stored in the canonical table).
# ---------------------------------------------------------------------------

# Field classification for FX conversion: balance-sheet stocks convert at the
# period-END rate, income/cash-flow flows at the period-AVERAGE rate.
# EPS_basic and SharesOutstanding are per-share/count units — never converted.
_BS_FIELDS = [
    "TotalAssets", "CurrentAssets", "Cash", "Inventories", "TotalLiabilities",
    "CurrentLiabilities", "LongTermDebt", "ShortTermDebt", "Equity",
]
_FLOW_FIELDS = [
    "Revenue", "CostOfRevenue", "GrossProfit", "OperatingExpenses",
    "OperatingIncome", "NetIncome", "OCF", "ICF", "FinancingCF",
    "CapEx", "DividendsPaid",
]


def with_margins(df: pd.DataFrame) -> pd.DataFrame:
    """Add GrossMargin / OperatingMargin / NetMargin columns (atomic ratios).

    Zero or null Revenue yields null margins (never inf)."""
    out = df.copy()
    rev = out["Revenue"].replace(0, pd.NA).astype("Float64")
    out["GrossMargin"] = (out["GrossProfit"] / rev).astype("Float64")
    out["OperatingMargin"] = (out["OperatingIncome"] / rev).astype("Float64")
    out["NetMargin"] = (out["NetIncome"] / rev).astype("Float64")
    return out


def discrete_quarters(df: pd.DataFrame) -> pd.DataFrame:
    """Derive discrete-quarter FLOW rows from stored cumulative interim rows.

    Stored interim IS/CF rows are cumulative from fiscal-year start; Q4 is
    absorbed into FY (spec). Derivations per (market, entity, fiscal_year,
    consolidated) group, emitted only when both inputs exist:
        Q1d = Q1cum
        Q2d = HYcum - Q1cum
        Q3d = Q3cum - HYcum
        Q4d = FY    - Q3cum
    Only flow fields are differenced — BS stocks are point-in-time and have no
    discrete-quarter meaning. Returns group keys + `period` (Q1d..Q4d) + flows.
    """
    keys = ["market", "entity_id", "fiscal_year", "consolidated"]
    flow_cols = [c for c in _FLOW_FIELDS if c in df.columns]
    pairs = [("Q1d", "Q1", None), ("Q2d", "HY", "Q1"),
             ("Q3d", "Q3", "HY"), ("Q4d", "FY", "Q3")]
    rows = []
    for key, g in df.groupby(keys):
        by_pt = {r["period_type"]: r for _, r in g.iterrows()}
        for name, hi, lo in pairs:
            if hi not in by_pt or (lo is not None and lo not in by_pt):
                continue
            row = dict(zip(keys, key))
            row["period"] = name
            for c in flow_cols:
                hv = by_pt[hi].get(c)
                lv = by_pt[lo].get(c) if lo is not None else 0.0
                row[c] = (hv - lv) if pd.notna(hv) and pd.notna(lv) else float("nan")
            rows.append(row)
    return pd.DataFrame(rows, columns=keys + ["period"] + flow_cols)


def to_currency(df: pd.DataFrame, target: str, rates_path=None) -> pd.DataFrame:
    """EXPLICIT FX conversion of canonical rows into `target` currency.

    Values are stored native; nothing in the pipeline converts silently (spec).
    Uses the ECB FX parquet via src.globalfs.fx: BS fields at the period-end
    rate, flow fields at the period-average over [period_start, period_end].
    EPS_basic / SharesOutstanding are left untouched.
    """
    from src.globalfs import fx
    out = df.copy()
    for i, row in out.iterrows():
        src = row["currency"]
        if src == target:
            continue
        for c in _BS_FIELDS:
            if c in out.columns and pd.notna(row[c]):
                out.at[i, c] = fx.convert(
                    row[c], src, target, stmt="BS",
                    period_end=row["period_end"], period_start=None,
                    rates_path=rates_path)
        for c in _FLOW_FIELDS:
            if c in out.columns and pd.notna(row[c]):
                out.at[i, c] = fx.convert(
                    row[c], src, target, stmt="IS",
                    period_end=row["period_end"],
                    period_start=row["period_start"], rates_path=rates_path)
        out.at[i, "currency"] = target
    return out
```

- [ ] **Step 4: Run** `pytest tests/unit_tests/test_globalfs_mcp.py -v` → 7 passed.

- [ ] **Step 5: Commit**
```bash
git add src/globalfs/query.py tests/unit_tests/test_globalfs_mcp.py
git commit -m "feat(globalfs): query layer with margins, discrete quarters, and FX conversion"
```

### Task 14b: MCP server wrapper

- [ ] **Step 1:** Add `- mcp>=1.0` to `environment.yml` pip deps; `conda env update -f environment.yml --prune`.
- [ ] **Step 2: Write the failing test** — append to `test_globalfs_mcp.py`:
```python
def test_mcp_module_exposes_two_tools():
    from src.globalfs import mcp_server
    names = mcp_server.tool_names()
    assert set(names) == {"get_financials", "screen"}
```
- [ ] **Step 3:** Create `src/globalfs/mcp_server.py`:
```python
"""Thin MCP server exposing two read-only tools over canonical financials.

Run: python -m globalfs.mcp_server  (or wire into .mcp.json).
Tools are pure wrappers over src.globalfs.query; NO ingestion via MCP.
"""
from __future__ import annotations

from src.globalfs import query

try:
    from mcp.server.fastmcp import FastMCP
    _mcp = FastMCP("globalfs")

    @_mcp.tool()
    def get_financials(company: str, market: str, years: list[int] | None = None) -> list[dict]:
        """Return canonical financial rows for one company in one market."""
        return query.get_financials(company, market, years).to_dict("records")

    @_mcp.tool()
    def screen(filters: dict) -> list[dict]:
        """Filter the canonical table. filters: {col: val} or {col__gte/lte/...: val}."""
        return query.screen(filters).to_dict("records")
except ImportError:  # mcp not installed; tool_names() still works for tests
    _mcp = None


def tool_names() -> list[str]:
    return ["get_financials", "screen"]


if __name__ == "__main__":
    if _mcp is None:
        raise SystemExit("mcp package not installed")
    _mcp.run()
```
- [ ] **Step 4: Run** `pytest tests/unit_tests/test_globalfs_mcp.py -v` → all pass. Then full suite: `pytest` → all green (live skipped).
- [ ] **Step 5: Commit**
```bash
git add src/globalfs/mcp_server.py environment.yml tests/unit_tests/test_globalfs_mcp.py
git commit -m "feat(globalfs): read-only MCP server exposing get_financials and screen"
```

---

## Final verification (run before declaring done)

- [ ] `pytest` → entire suite green, live tests reported as skipped.
- [ ] `pytest -m live -v` (with `DART_API_KEY`, `EDINET_API_KEY`, network — Git Bash) → adapter smoke + golden-live pass; confirms the four spec "verify early" items: KR raw-won units, JP raw_facts context dates/scaling, EU anchoring exposure, ECB KRW coverage (`python -c` check in `fx.build_ecb_parquet` docstring). Closing the two `pin ...` seams in jp.py (Task 12c) is part of this gate.
- [ ] Keyless dry-run: `python -m globalfs ingest kr --years 2023-2023 --universe kospi_large` (no key) → fails ONLY with `KeyError: 'DART_API_KEY'` — the CLI-to-adapter wiring is complete up to the point where credentials are needed. (Scope note: the two clearly-marked `pin ...` seams inside jp.py's day-index/download helpers are NOT reachable in a keyless dry-run and legitimately remain `NotImplementedError` until the Task 9c live gate closes them.)
- [ ] `python -m globalfs retry kr` → prints `requeued N retriable failure(s)`; quarantined keys stay skipped.
- [ ] `python -m globalfs map && python -m globalfs coverage` → writes canonical parquet and prints the per-market attempted/ok/empty/failed/quarantined + canonical_rows/mean_coverage/validation_pass_rate report.
- [ ] `python -c "from src.globalfs import query; help(query.with_margins); help(query.discrete_quarters); help(query.to_currency)"` → the three query-layer derivations exist (margins, discrete quarters, explicit FX).
- [ ] `git log --oneline` → one focused conventional commit per task, no data files committed (`data/` git-ignored).
- [ ] Re-read the spec's "Accepted constraints" and confirm each is honored in code: US FY-only, JP HY/FY-only, no EU interim, debt splits exclude leases, coverage_score not sector-weighted (documented), no cross-market entity linking.
