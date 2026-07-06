# Global Financials Pipeline — Design

**Date:** 2026-07-06
**Status:** Approved design, pre-implementation
**Sub-project 1 of 2** in the agentic stock research system (see `agnetic_stock_research.md`). Sub-project 2 (section-aware document search, PageIndex-style) is a separate future spec.

## Problem

The repo covers US financials via `secfsdstools`. Value-investing screens (e.g. prudence score) need comparable consolidated financials for non-US companies. No single open-source library covers multiple jurisdictions; a composable stack is required.

## Requirements

- **Markets:** EU (ESEF), Japan (EDINET), Korea (OpenDART), plus bridge to existing US data.
- **Normalization:** one canonical schema (~26 columns) comparable across markets.
- **History:** ~5 years. Annual everywhere; interim where the market provides it (Korea quarterly, Japan semiannual, EU annual-only — accepted).
- **Scale:** screening universe, 500–5000 companies. Bulk ingestion of financials; no document text in scope.
- **Interface:** Python library first; thin MCP layer (2 read-only tools) at the end.

## Accepted constraints

- EU: ESEF mandates annual reports only; filings.xbrl.org coverage starts FY2020 and is best-efforts. No interim EU data.
- UK: deferred. UK issuers file to FCA NSM; filings.xbrl.org GB coverage is thin. Out of scope for v1.
- No cross-market entity linking (e.g. ADR ↔ home listing) in v1.
- Initial backfill for JP/KR is multi-day due to API rate limits — pipeline must be resumable, not fast.

## Architecture

```
Adapters (per market)      →  Fact store (intermediate)  →  Canonical layer   →  Query API
kr_adapter (OpenDartReader)    parquet: one row per fact     mapping tables       get_financials()
jp_adapter (edinet-tools)      native concepts preserved     per taxonomy         screen()
eu_adapter (xbrl-filings-api                                 ~26 fixed columns    (MCP tools last)
            + own xBRL-JSON
            fact extractor)
us_adapter (secfsdstools bridge)
```

New subpackage `src/globalfs/`. Data flows one direction; each stage persisted so downstream stages re-run without re-downloading:
raw cache → fact parquet → canonical parquet.

**Isolation rule:** adapters know nothing about the canonical schema; the mapping layer knows nothing about APIs. Each adapter is independently testable and replaceable.

### Adapter contract

Every adapter implements:

- `list_filings(period_range) -> FilingIndex` — discover available filings for the universe
- `fetch(filing_ref) -> raw payload` — download with rate-limit handling, cache to disk
- `extract_facts(payload) -> FactFrame` — emit intermediate fact rows

### Intermediate fact row (identical shape all markets)

`market, entity_id, entity_name, fiscal_year, period_type (FY/HY/Q1–Q3), period_end, stmt (BS/IS/CF), concept (native tag), value, currency, consolidated (bool), source_filing_id`

Q4 is not a period_type: fourth-quarter figures are absorbed into FY, per convention. Korea emits Q1/Q3 (quarterly) and HY; Japan emits HY; EU and US annual paths emit FY only.

### Per-market adapter notes (validated 2026-07-06)

- **Korea:** OpenDartReader `finstate_all` (official `fnlttSinglAcntAll` endpoint). Rows carry `account_id` = IFRS taxonomy code — the canonical mapping key. Consolidated vs separate via explicit `CFS`/`OFS` parameter. Free API key, ~20k requests/day: 2000 companies × 5 yrs × quarterly ≈ 80k calls → multi-day backfill or multiple keys. dart-fss rejected (heavier, arelle dependency, no benefit for tabular bulk).
- **Japan:** edinet-tools. Typed metrics plus full `raw_facts` XBRL bag (used for complete BS/IS/CF). Consolidated vs parent handled explicitly and accounting-standard-aware (J-GAAP / IFRS / US-GAAP). EDINET API: free key, ~10 yr history, ~3–5 s request spacing. Interim = semiannual reports (quarterly securities reports abolished FY2024). Risk: library is alpha — pin version.
- **EU:** xbrl-filings-api for discovery/download (filings.xbrl.org serves per-filing xBRL-JSON, FY2020+, ~28 jurisdictions). Own fact extractor over xBRL-JSON. Extension tags resolved via mandatory anchoring (extension → nearest core IFRS concept) before mapping; ~90% of primary-statement facts use core tags. ESEF detailed tagging covers consolidated statements only — consolidated by design. ESMA's `esef_toolkit` used as reference implementation, not a dependency (early-stage, CLI-oriented).
- **US:** thin bridge reading existing secfsdstools output into the fact format. No re-download.

## Canonical schema

One row per (entity, fiscal_year, period_type, consolidated). Columns:

- **Income:** Revenue, CostOfRevenue, GrossProfit, OperatingExpenses, OperatingIncome, NetIncome, EPS_basic
- **Balance:** TotalAssets, CurrentAssets, Cash, Inventories, TotalLiabilities, CurrentLiabilities, LongTermDebt, ShortTermDebt, Equity
- **Cash flow:** OCF, ICF, FinancingCF, CapEx, DividendsPaid
- **Meta:** currency, fx_rate_eur, market, source_filing_id, coverage_score

Values stored in native currency; `fx_rate_eur` (ECB reference rates, free) enables conversion at query time. No silent conversion.

**Margins are derived, not stored:** the query layer computes GrossMargin, OperatingMargin, NetMargin from atomic facts.

### Mapping tables

Declarative CSV per taxonomy (kifrs, edinet jppfs / jpigp, esef), not code:

```
taxonomy, native_concept,                    canonical_field, priority
kifrs,    ifrs-full_Revenue,                 Revenue,         1
kifrs,    ifrs-full_RevenueFromContracts..., Revenue,         2
edinet,   jppfs_cor:NetSales,                Revenue,         1
esef,     ifrs-full:Revenue,                 Revenue,         1
```

- Priority resolves synonymy: first concept present wins.
- Japan uses two mapping sets (jppfs for J-GAAP, jpigp for IFRS filers), selected by the filing's declared accounting standard.
- Unmapped concepts remain in the fact store — visible, queryable, mappable later.
- **Derivation rules** (explicit, ordered, secfsdstools-standardizer style): e.g. `GrossProfit = Revenue − CostOfRevenue` when not reported directly. Banks/insurers without a cost-of-revenue concept keep nulls; coverage_score reflects it.

### Validation

- `AssetsEqLiabEquity_cat` check with error buckets (0 / 1 / 5 / 10 / 100 %), mirroring secfsdstools.
- `coverage_score` = fraction of canonical fields non-null.
- Screens filter on both.

## Storage and entity registry

```
data/globalfs/
  raw/{market}/...               # cached downloads, never re-fetched
  facts/{market}/{year}.parquet  # intermediate fact rows
  canonical/all.parquet          # single canonical table, all markets
  state/{market}_ingest.json     # ingested filing IDs, resume points
```

Query via pandas/DuckDB directly on parquet — no DB server. Canonical table ≈ 150k rows (5000 entities × 5 yrs × ~6 rows/yr, where ~6 = up to 4 period_types × consolidated/separate where both filed) — single file.

**Entity registry:** `knowledge/global_companies.csv`, extending the existing `companies_info.csv` pattern:
`global_id (market:local_id, e.g. kr:00126380, jp:E02144, eu:LEI, us:320193), market, local_id, name, ticker, sector_code, sector_scheme`.

Built from official masters: DART `corpCode.xml` (one call, ~120k corps), EDINET code list, filings.xbrl.org entity index. Universes (which 500–5000 companies) are named filter files over the registry.

## Ingestion and error handling

CLI per market, wrapped in Make targets:

```
python -m globalfs ingest kr --years 2021-2025 --universe kospi_large
python -m globalfs ingest jp --years 2021-2025
python -m globalfs map        # facts → canonical, all markets
```

- **Rate limiting per adapter:** KR daily request budget persisted in state (stops cleanly, resumes next day); JP 3–5 s spacing; EU polite parallel downloads.
- **Incremental:** state records ingested filing IDs; re-runs fetch only new filings.
- **Per-filing isolation:** one broken filing never kills a run. Failures logged to `state/{market}_failures.jsonl` with reason (fetch / parse / validation). A retry command replays the queue; after 3 attempts a filing is quarantined and surfaces in the coverage report.
- **Philosophy:** pipeline continues, gaps stay visible. The coverage report answers "what am I missing" per market: expected vs ingested vs mapped vs validation-passed.

## Testing

- **Unit:** mapping tables against fixture fact-frames (small recorded samples per market, checked into repo).
- **Golden numbers:** ~3 known companies per market (e.g. Samsung, Toyota, SAP) — canonical output vs hand-verified published figures. Catches mapping regressions.
- **Adapter integration:** live smoke test per adapter, single filing, run manually (needs API keys).
- pytest, under `tests/unit_tests/`.

## MCP layer (last)

Two read-only tools over canonical parquet: `get_financials(company, market, years)` and `screen(filters)`. No ingestion via MCP.

## Risks

| Risk | Mitigation |
|---|---|
| edinet-tools is alpha; API may break | Pin version; adapter isolation makes replacement local |
| filings.xbrl.org is best-efforts, interim source | Accept for v1; ESAP (2027) is the future authoritative source |
| IFRS tag completeness varies for small issuers (KR extensions, EU extensions) | Anchoring resolution (EU), unmapped facts preserved, coverage report drives mapping iteration |
| KR/JP backfill takes days | Resumable state; run per market in background |
| FX normalization errors | Store native currency; conversion explicit at query time |
