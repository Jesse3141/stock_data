# Global Financials Pipeline — Design

**Date:** 2026-07-06
**Status:** Approved design, pre-implementation
**Sub-project 1 of 2** in the agentic stock research system (see `agnetic_stock_research.md`). Sub-project 2 (section-aware document search, PageIndex-style) is a separate future spec.

## Problem

The repo covers US financials via `secfsdstools`. Value-investing screens (e.g. prudence score) need comparable consolidated financials for non-US companies. No single open-source library covers multiple jurisdictions; a composable stack is required.

## Requirements

- **Markets:** EU (ESEF), Japan (EDINET), Korea (OpenDART), plus bridge to existing US data.
- **Normalization:** one canonical schema (~30 columns) comparable across markets.
- **History:** ~5 years. Annual everywhere; interim where the market provides it (Korea quarterly, Japan semiannual, EU annual-only — accepted).
- **Scale:** screening universe, 500–5000 companies. Bulk ingestion of financials; no document text in scope.
- **Interface:** Python library first; thin MCP layer (2 read-only tools) at the end.

## Accepted constraints

- EU: ESEF mandates annual reports only; filings.xbrl.org coverage starts FY2020 and is best-efforts. No interim EU data.
- UK: deferred. UK issuers file to FCA NSM; filings.xbrl.org GB coverage is thin. Out of scope for v1.
- No cross-market entity linking (e.g. ADR ↔ home listing) in v1.
- Initial backfill for JP/KR is multi-day due to API rate limits — pipeline must be resumable, not fast.
- US interim (10-Q) is excluded from the canonical layer in v1: the existing secfsdstools workflow already covers US interim needs, so the US path emits FY only.
- JP 2021–2023 quarterly securities reports are deliberately skipped; the JP path ingests HY/FY only.
- Debt-composition policy: `LongTermDebt`/`ShortTermDebt` exclude lease liabilities in v1 — post-IFRS 16 the biggest cross-filer inconsistency. Expect low ESEF coverage for debt splits (extensions common).
- `coverage_score` conflates not-applicable (a bank with no `Inventories`) with genuinely missing. Screens should not threshold it uniformly across sectors; no per-sector weighting in v1 — a documented limitation.
- Cross-market sector screens are out of scope for v1: registry sector codes span KSIC / EDINET classification / NACE / SIC with no crosswalk, so screens are per-market-sector only.

## Architecture

```
Adapters (per market)      →  Fact store (intermediate)  →  Canonical layer   →  Query API
kr_adapter (OpenDartReader)    parquet: one row per fact     mapping tables       get_financials()
jp_adapter (edinet-tools)      native concepts preserved     per taxonomy         screen()
eu_adapter (xbrl-filings-api                                 ~30 fixed columns    (MCP tools last)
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

`market, entity_id, entity_name, fiscal_year, period_start, period_end, period_type (FY/HY/Q1–Q3), stmt (BS/IS/CF), concept (native tag), value, currency, consolidated (bool), accounting_standard, filing_date, is_amendment (bool), mapped_via_anchor (bool, default false), source_filing_id`

`period_start`/`period_end` together define the reporting duration; balance-sheet facts are instant, so BS fact rows carry `period_start = null` and `period_end` = the balance date. `accounting_standard` records the basis (K-IFRS, J-GAAP, IFRS, US-GAAP); `filing_date` and `is_amendment` drive amendment handling.

Q4 is not a period_type: fourth-quarter figures are absorbed into FY, per convention. Korea emits Q1/Q3 (quarterly) and HY; Japan emits HY; EU and US annual paths emit FY only.

**Interim-period policy:** interim IS/CF rows are always cumulative from fiscal-year start (DART supplies both 3-month and YTD amounts; Korean interim cash-flow statements are cumulative-only). No stage stores discrete quarters — they are a query-layer derivation (Q3 discrete = Q3cum − HY, etc.). This mirrors Q4 being absorbed into FY: the FY row is full-year cumulative, and a discrete Q4 (FY − Q3cum) is likewise derived on demand.

**Own-period only:** `extract_facts` emits only the report's own-period contexts; comparative prior-year contexts are dropped (analogue of secfsdstools `ReportPeriodRawFilter`). Canonical dedup rule: on a duplicate key, the latest `filing_date` wins — resolved per canonical row (the whole latest filing wins), not per fact, so an amended statement never mixes amended and original figures within one row.

### Per-market adapter notes (validated 2026-07-06)

- **Korea:** OpenDartReader `finstate_all` (official `fnlttSinglAcntAll` endpoint). Rows carry `account_id` = IFRS taxonomy code — the canonical mapping key. Consolidated vs separate via explicit `CFS`/`OFS` parameter. Free API key, ~20k requests/day: 2000 companies × 5 yrs × quarterly ≈ 80k calls → multi-day backfill or multiple keys. dart-fss rejected (heavier, arelle dependency, no benefit for tabular bulk). `account_id` is sometimes `-표준계정과목아님-` (non-standard account) with only a Korean `account_nm` label — a fallback map keyed on `account_nm` catches high-frequency non-standard names; the coverage report breaks out "unmapped because non-standard account_id". Some K-IFRS filers report income only via the comprehensive-income statement (`sj_div=CIS`); the adapter maps CIS to IS-equivalent facts where the IS is absent.
- **Japan:** edinet-tools. Typed metrics plus full `raw_facts` XBRL bag (used for complete BS/IS/CF). Consolidated vs parent handled explicitly and accounting-standard-aware (J-GAAP / IFRS / US-GAAP). EDINET API: free key, ~10 yr history, ~3–5 s request spacing. Interim = semiannual reports (quarterly securities reports abolished FY2024). Quarterly securities reports existed through FY2023 — within the history window — but v1 ingests HY/FY only (see Accepted constraints). Risk: library is alpha — pin version.
- **EU:** xbrl-filings-api for discovery/download (filings.xbrl.org serves per-filing xBRL-JSON, FY2020+, ~28 jurisdictions). Own fact extractor over xBRL-JSON, which must filter to default-context facts (no segment/geography dimensions) and own-period only before emitting — dimensional facts share the same concept as consolidated totals. Extension tags resolved via mandatory anchoring (extension → nearest core IFRS concept) before mapping; ~90% of primary-statement facts use core tags. Anchoring caveat: anchoring relationships live in extension-taxonomy linkbases and may not be exposed via filings.xbrl.org xBRL-JSON (verify early in implementation); anchored values are used only when the core concept is absent, and are flagged `mapped_via_anchor` in fact provenance so screens can exclude them. ESEF detailed tagging covers consolidated statements only — consolidated by design. ESMA's `esef_toolkit` used as reference implementation, not a dependency (early-stage, CLI-oriented).
- **US:** thin bridge reading secfsdstools *joined, pre-standardizer* data into the fact format (no re-download). A `us_gaap` mapping table (seeded from the secfsdstools standardizer rules) then maps it, so US flows through the same mapping layer as every other market rather than arriving pre-standardized.

## Canonical schema

One row per (entity, fiscal_year, period_type, consolidated). Columns:

- **Income:** Revenue, CostOfRevenue, GrossProfit, OperatingExpenses, OperatingIncome, NetIncome, EPS_basic
- **Balance:** TotalAssets, CurrentAssets, Cash, Inventories, TotalLiabilities, CurrentLiabilities, LongTermDebt, ShortTermDebt, Equity, SharesOutstanding
- **Cash flow:** OCF, ICF, FinancingCF, CapEx, DividendsPaid
- **Meta:** currency, market, source_filing_id, coverage_score, period_start, period_end, accounting_standard, filing_date

`SharesOutstanding` enables BVPS and other per-share screens (EPS_basic alone is insufficient). `fiscal_year` is normative and derived from the fiscal year's FULL span (not the interim period): the calendar year containing the majority of that full-year span. Interim rows inherit their parent fiscal year's `fiscal_year`, so a Q3cum − HY discrete-quarter join groups correctly rather than being split by mid-year edge cases. Tie-break for exact 50/50 splits (e.g. June-30 year-ends): the calendar year of `period_end`. Stored alongside `period_start`/`period_end` and never the sole join key — this handles Japan's March year-ends and fiscal-year transitions.

Values stored in native currency; there is no FX column on the canonical row. A separate small FX parquet keyed (currency, date), built from ECB daily reference rates (free), lets the query layer convert on demand — period-end rate for balance-sheet items, period-average for income and cash-flow items. No silent conversion.

**Margins are derived, not stored:** the query layer computes GrossMargin, OperatingMargin, NetMargin from atomic facts.

### Mapping tables

Declarative CSV per taxonomy (kifrs, edinet jppfs / jpigp, esef, us_gaap), not code:

```
taxonomy, native_concept,                    canonical_field, priority, weight
kifrs,    ifrs-full_Revenue,                 Revenue,         1,        +1
kifrs,    ifrs-full_RevenueFromContracts..., Revenue,         2,        +1
edinet,   jppfs_cor:NetSales,                Revenue,         1,        +1
esef,     ifrs-full:Revenue,                 Revenue,         1,        +1
us_gaap,  RevenueFromContractWithCustomer..., Revenue,        1,        +1
us_gaap,  PaymentsToAcquirePropertyPlant...,  CapEx,          1,        -1
```

- Priority resolves synonymy: first concept present wins.
- Fields that are sums of sibling concepts (e.g. CapEx = PP&E purchases + intangibles purchases; ShortTermDebt = current borrowings + current portion of LTD) are expressed in derivation rules, never encoded in the mapping CSV.
- `weight` (+1/−1) normalizes sign conventions when a fact lands in its canonical field — CapEx is tagged as an outflow, and some filers tag costs negative.
- Japan uses two mapping sets (jppfs for J-GAAP, jpigp for IFRS filers), selected by the filing's declared accounting standard.
- US flows through the same mapping layer via the `us_gaap` set, seeded from the secfsdstools standardizer rules.
- Unmapped concepts remain in the fact store — visible, queryable, mappable later.
- **Derivation rules** (explicit, ordered, secfsdstools-standardizer style): e.g. `GrossProfit = Revenue − CostOfRevenue` when not reported directly. Banks/insurers without a cost-of-revenue concept keep nulls; coverage_score reflects it.

### Validation

- `AssetsEqLiabEquity_cat` check with error buckets (0 / 1 / 5 / 10 / 100 %), mirroring secfsdstools.
- Per-canonical-field expected-sign check: each field has an expected sign (after `weight`); values violating it are flagged, catching mis-signed source tags and mapping errors.
- `coverage_score` = fraction of canonical fields non-null.
- Screens filter on both.

## Storage and entity registry

```
data/globalfs/
  raw/{market}/...               # cached downloads, never re-fetched
  facts/{market}/{year}.parquet  # intermediate fact rows
  canonical/all.parquet          # single canonical table, all markets
  fx/ecb_rates.parquet           # ECB daily reference rates, keyed (currency, date)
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
- **Resume state records every attempted request key with its outcome** (ok / empty / failed). "empty" — e.g. DART status 013, the company did not file that period or basis — is terminal and never re-queried; otherwise resume would re-burn the daily quota on filings that will never exist.
- **Per-filing isolation:** one broken filing never kills a run. Failures logged to `state/{market}_failures.jsonl` with reason (fetch / parse / validation). A retry command replays the queue; after 3 attempts a filing is quarantined and surfaces in the coverage report.
- **Philosophy:** pipeline continues, gaps stay visible. The coverage report answers "what am I missing" per market: expected vs ingested vs mapped vs validation-passed.

## Testing

- **Unit:** mapping tables against fixture fact-frames (small recorded samples per market, checked into repo).
- **Golden numbers:** ~3 known companies per market (e.g. Samsung, Toyota, SAP) — canonical output vs hand-verified published figures. Catches mapping regressions.
- **Adapter integration:** live smoke test per adapter, single filing, run manually (needs API keys).
- pytest, under `tests/unit_tests/`. The repo has no pytest config yet — the plan includes adding minimal pytest wiring.

## MCP layer (last)

Two read-only tools over canonical parquet: `get_financials(company, market, years)` and `screen(filters)`. No ingestion via MCP.

## Open items to verify early in implementation

- OpenDART's exact daily quota, and whether multiple keys are permitted under the ToS (keys are tied to a registered identity).
- DART amounts: confirm units are raw won across all filers.
- edinet-tools `raw_facts`: confirm it exposes XBRL context start/end dates and applies `decimals` scaling, and check completeness for full BS/IS/CF on both J-GAAP and IFRS filers.
- filings.xbrl.org: multiple records per (LEI, period) — language versions, resubmissions — and whether the API exposes anchoring data.
- ECB reference rates: confirm KRW coverage and the weekend/holiday convention for period-end lookups.

## Risks

| Risk | Mitigation |
|---|---|
| edinet-tools is alpha; API may break | Pin version; adapter isolation makes replacement local |
| filings.xbrl.org is best-efforts, interim source | Accept for v1; ESAP (2027) is the future authoritative source |
| IFRS tag completeness varies for small issuers (KR extensions, EU extensions) | Anchoring resolution (EU), unmapped facts preserved, coverage report drives mapping iteration |
| Anchoring data may not be exposed via filings.xbrl.org xBRL-JSON | Verify early; use anchored values only when the core concept is absent, flag `mapped_via_anchor` so screens can exclude them |
| KR/JP backfill takes days | Resumable state; "empty" outcomes terminal so quota isn't re-burned; run per market in background |
| FX normalization errors | Store native currency; separate ECB FX parquet keyed (currency, date); period-end vs period-average applied by item type; conversion explicit at query time |
