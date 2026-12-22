# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

SEC Financial Statement Data Sets (FSDS) processing tool using `secfsdstools` library. Downloads, caches, and analyzes SEC 10-K/10-Q filings with standardized financial statements for company and sector comparison.

## Environment Setup

```bash
conda env create -f environment.yml
conda activate secfsd
python -m src.globalfs update   # download/refresh SEC FSD data (~2-4GB first run)
```

SEC data location comes from `~/.secfsdstools.cfg` (default `~/secfsdstools/data`). globalfs outputs go to `data/globalfs/` (git-ignored).

**Windows:** secfsdstools uses multiprocessing, so any script that loads SEC data must run as a file under an `if __name__ == "__main__":` guard, never via stdin.

## Common Commands (`python -m src.globalfs <cmd>`)

```bash
ingest us --years 2021-2025 [--cik 320193,789019]  # facts from local SEC cache; --cik limits run, adds unknown CIKs to the registry
ingest kr|jp|eu --years 2021-2025 [--universe NAME] # needs DART_API_KEY / EDINET_API_KEY
map                                  # facts -> data/globalfs/canonical/all.parquet
coverage                             # coverage + ingest state per market
screen '{"TotalAssets__gte": 1e11}'  # or: screen --archetype fast_growers|stalwarts|cyclicals
financials AAPL us [--years 2021-2025] [--currency USD]  # entity_id, ticker or name
prices [--market us]                 # refresh knowledge/prices.parquet (yfinance)
update                               # refresh secfsdstools SEC cache
prudence --sic 3711 | --cik 320193,789019 [--start 2024-01-01 --end 2025-12-31]
retry <market> [--reset-empty]       # requeue retriable ingest failures
```

## Running Tests

```bash
python -m pytest tests/unit_tests -q   # pytest.ini skips `live` tests; add -m live to run them
```

## Architecture Overview

### Data Pipeline

```
SEC EDGAR → Collector → RawDataBag → Filters → JoinedDataBag → Standardizer → Result DataFrame
(zip files)  (define    (sub/pre/num (period,   (pre+num      (BS/IS/CF     (comparable
             what)      separate)     USD,       merged)       rules)        columns)
                                      coreg...)
```

### Key Components

1. **Collectors** - Define what data to load (lazy evaluation pattern):
   - `SingleReportCollector` - One report by ADSH
   - `MultiReportCollector` - Multiple reports by ADSH list or CIK list
   - `CompanyReportCollector` - All reports for specific companies
   - `ZipCollector` - Bulk loading by quarter/year

2. **Data Structures**:
   - `RawDataBag` - Three DataFrames: `sub_df` (submission metadata), `pre_df` (presentation/tags), `num_df` (numerical values)
   - `JoinedDataBag` - Merged pre+num data ready for analysis
   - `StandardizedBag` - Normalized statements with validation logs

3. **Filters** - Apply with bracket syntax `databag[Filter1()][Filter2()]`:
   - `ReportPeriodRawFilter` - Only data for the report's own period
   - `MainCoregRawFilter` - Exclude subsidiary data
   - `OfficialTagsOnlyRawFilter` - Standard US-GAAP/IFRS tags only
   - `USDOnlyRawFilter` - USD currency only
   - Use `default_postloadfilter()` from `secfsdstools.u_usecases.bulk_loading` to apply all four

4. **Standardizers** - Convert ~3000+ possible tags into fixed comparable columns:
   - `BalanceSheetStandardizer` - Assets, Liabilities, Equity, Cash, etc.
   - `IncomeStatementStandardizer` - Revenues, GrossProfit, NetIncomeLoss, etc.
   - `CashFlowStandardizer` - NetCashFromOperating/Investing/Financing, etc.

### Sector/Industry Utilities

The `src/sector_utils.py` module maps between CIKs, SIC codes, and industry classifications using data from `knowledge/` CSV files:

```python
from src.sector_utils import (
    get_sector_ciks,           # Get all CIKs for a SIC sector
    get_cik_sector,            # Get SIC code for a CIK
    get_sector_name,           # Get industry title for SIC code
    get_company_info,          # Get full company details (CIK, ticker, title, industry)
    list_available_sectors     # DataFrame of all SIC sectors with company counts
)

# Example: Get all companies in electronic computers sector
sector_ciks = get_sector_ciks(3571)  # Returns [320193, ...] (Apple, etc.)
```

### Key Reference Data Files

Located in `knowledge/`:
- `companies_info.csv` - CIK → ticker, company name, SIC code (~9,700 companies)
- `sic_industry_code.csv` - SIC code → industry title and office (~445 sectors)
- `sic_latest_per_company.csv` - Latest SIC per company (~16,100 entries)

## Common Workflow Patterns

### Single Company Analysis
```python
from secfsdstools.c_index.searching import IndexSearch
from secfsdstools.c_index.companyindexreading import CompanyIndexReader

# 1. Search for company
search = IndexSearch.get_index_search()
companies = search.find_company_by_name("apple")

# 2. Get company reports
cik = 320193  # Apple
reader = CompanyIndexReader.get_company_index_reader(cik=cik)
reports_df = reader.get_all_company_reports_df(forms=["10-K", "10-Q"])

# 3. Collect and standardize
from secfsdstools.e_collector.multireportcollecting import MultiReportCollector
from secfsdstools.f_standardizer.standardizing import BalanceSheetStandardizer
from secfsdstools.u_usecases.bulk_loading import default_postloadfilter

adshs = reports_df.adsh.tolist()[:5]
collector = MultiReportCollector.get_reports_by_adshs(adshs=adshs, stmt_filter=['BS'])
joined_df = default_postloadfilter(collector.collect()).join()
bs_standardized = joined_df.present(BalanceSheetStandardizer())
```

### Multi-Company/Sector Analysis
```python
from secfsdstools.e_collector.zipcollecting import ZipCollector
from src.sector_utils import get_sector_ciks

# 1. Get sector companies
sector_ciks = get_sector_ciks(3571)  # Electronic computers

# 2. Load bulk data for specific quarters
collector = ZipCollector.get_zip_by_names(
    names=["2022q1.zip", "2022q2.zip", "2022q3.zip", "2022q4.zip"],
    forms_filter=["10-K"],
    stmt_filter=["BS"],
    post_load_filter=default_postloadfilter
)
joined_bag = collector.collect().join()

# 3. Standardize and filter by sector CIKs
standardized_df = joined_bag.present(BalanceSheetStandardizer())
sector_df = standardized_df[standardized_df.cik.isin(sector_ciks)]
```

### Validation and Quality Checks

Standardizers log all transformations and validate mathematical consistency:

```python
bs_standardizer = BalanceSheetStandardizer()
result_df = joined_bag.present(bs_standardizer)

# Get validation details
result_bag = bs_standardizer.get_standardize_bag()
result_bag.validation_overview_df     # Quality summary by report
result_bag.applied_rules_log_df       # Which rules applied per report

# Filter by quality (validation categories: 0=exact, 1=<1%, 5=<5%, 10=<10%, 100=>10%)
high_quality = result_df[result_df.AssetsLiaEquCheck_cat <= 5]  # <5% error
```

## Important Notes

- **Lazy Evaluation**: Collectors define *what* to load; `.collect()` actually loads data
- **Bracket Filtering**: Apply filters with `databag[Filter1()][Filter2()]` syntax
- **Statement Filters**: Use `stmt_filter=['BS', 'IS', 'CF']` to load only needed statements
- **Memory Management**: For bulk operations, filter by statement type and use `post_load_filter` parameter
- **Data Persistence**: Both `RawDataBag` and `JoinedDataBag` support `.save(path)` and `.load(path)`

## Documentation

- `docs/PROJECT_STRUCTURE.md` - Directory layout and file descriptions
- `docs/DATA_PIPELINE.md` - Detailed data flow explanation
- `docs/HOWTO_CASH_AND_ASSETS.md` - Guide for specific analyses
- `docs/XBRL_MAPPING_FINDINGS.md` - Which facts are common and stable, known mapping problems, and what other open-source projects offer
- `notebooks/` - 21 tutorial notebooks covering collectors, filters, standardizers, bulk loading, segments, and automation
