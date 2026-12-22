# Data Pipeline

How data flows from SEC EDGAR to a usable, standardized DataFrame.

## Overview

```
SEC EDGAR  -->  Download/Index  -->  RawDataBag  -->  Filters  -->  JoinedDataBag  -->  Standardizer  -->  Result DataFrame
(zip files)     (secfsdstools)       (sub/pre/num)    (period,      (pre+num merged)    (BS/IS/CF)         (comparable cols)
                                                       coreg,
                                                       USD, ...)
```

## Step 1: Data Download and Indexing

secfsdstools downloads quarterly zip files from SEC EDGAR and converts them to Parquet. A SQLite index is built for fast lookups.

```python
from secfsdstools.update import update
update()  # downloads new quarterly data, builds index
```

From the command line: `python -m src.globalfs update`. Data is stored where `~/.secfsdstools.cfg` points (default `~/secfsdstools/data`).

## Step 2: Collect Data with a Collector

Collectors define *what* data to load. Data is not read until `.collect()` is called.

### Single report

```python
from secfsdstools.e_collector.reportcollecting import SingleReportCollector

collector = SingleReportCollector.get_report_by_adsh(
    adsh="0000320193-22-000108",  # Apple 10-K 2022
    stmt_filter=["BS"]            # Balance Sheet only
)
rawdatabag = collector.collect()
```

### All reports for specific companies

```python
from secfsdstools.e_collector.companycollecting import CompanyReportCollector

collector = CompanyReportCollector.get_company_collector(
    ciks=[320193, 789019],        # Apple, Microsoft
    forms_filter=["10-K", "10-Q"]
)
rawdatabag = collector.collect()
```

### All data from specific quarters

```python
from secfsdstools.e_collector.zipcollecting import ZipCollector

collector = ZipCollector.get_zip_by_names(
    names=["2022q1.zip", "2022q2.zip", "2022q3.zip", "2022q4.zip"],
    forms_filter=["10-K", "10-Q"],
    stmt_filter=["BS"],
    post_load_filter=default_postloadfilter  # applies standard filters during load
)
rawdatabag = collector.collect()
```

### All available data

```python
collector = ZipCollector.get_all_zips(
    forms_filter=["10-K", "10-Q"],
    stmt_filter=["BS"],
    post_load_filter=default_postloadfilter
)
rawdatabag = collector.collect()
```

## Step 3: RawDataBag Contents

A `RawDataBag` holds three DataFrames:

| DataFrame | Content |
|-----------|---------|
| `sub_df` | Submission metadata: CIK, company name, form type, filing date, fiscal year/period |
| `pre_df` | Presentation: tag names, statement type (BS/IS/CF), line order, human-readable labels |
| `num_df` | Numerical values: tag, date, quarters, value, unit of measure |

## Step 4: Apply Filters

Filters reduce noise. Apply them with bracket syntax on a `RawDataBag`:

```python
from secfsdstools.e_filter.rawfiltering import (
    ReportPeriodRawFilter,
    MainCoregRawFilter,
    OfficialTagsOnlyRawFilter,
    USDOnlyRawFilter
)

filtered = rawdatabag[ReportPeriodRawFilter()][MainCoregRawFilter()][OfficialTagsOnlyRawFilter()][USDOnlyRawFilter()]
```

| Filter | Purpose |
|--------|---------|
| `ReportPeriodRawFilter` | Keep only data from the report's own period (drop prior-period comparisons) |
| `MainCoregRawFilter` | Keep only the main entity (drop subsidiary/co-registrant data) |
| `OfficialTagsOnlyRawFilter` | Keep only standard US-GAAP/IFRS tags (drop company-custom tags) |
| `USDOnlyRawFilter` | Keep only USD-denominated values |

A convenience function applies all four:

```python
from secfsdstools.u_usecases.bulk_loading import default_postloadfilter
# pass as post_load_filter= to any collector
```

## Step 5: Join into a JoinedDataBag

Merges `pre_df` and `num_df` into a single `pre_num_df` that has tag names, statement info, and values together:

```python
joined_bag = filtered.join()
# joined_bag.pre_num_df  -- the merged DataFrame
# joined_bag.sub_df      -- submission metadata
```

Both `RawDataBag` and `JoinedDataBag` support `.save(path)` and `.load(path)` for persistence, and `.concat([...])` for combining multiple bags.

## Step 6: Standardize

Standardizers normalize the ~3000+ possible balance sheet tags into a fixed set of comparable columns.

```python
from secfsdstools.f_standardize.bs_standardize import BalanceSheetStandardizer

bs_standardizer = BalanceSheetStandardizer()
result_df = joined_bag.present(bs_standardizer)
```

The `present()` method runs the standardizer and merges company metadata (CIK, name, form, fiscal year/period) into the result.

### Available standardizers

| Standardizer | Import | Output columns |
|-------------|--------|---------------|
| `BalanceSheetStandardizer` | `secfsdstools.f_standardize.bs_standardize` | Assets, AssetsCurrent, Cash, AssetsNoncurrent, Liabilities, LiabilitiesCurrent, LiabilitiesNoncurrent, Equity, HolderEquity, RetainedEarnings, AdditionalPaidInCapital, TreasuryStockValue, TemporaryEquity, RedeemableEquity, LiabilitiesAndEquity |
| `IncomeStatementStandardizer` | `secfsdstools.f_standardize.is_standardize` | Revenues, CostOfRevenue, GrossProfit, OperatingExpenses, NetIncomeLoss, ... |
| `CashFlowStandardizer` | `secfsdstools.f_standardize.cf_standardize` | NetCashFromOperating, NetCashFromInvesting, NetCashFromFinancing, ... |

### Standardizer result bag

```python
result_bag = bs_standardizer.get_standardize_bag()
result_bag.result_df                  # standardized data
result_bag.validation_overview_df     # quality summary
result_bag.applied_rules_log_df       # which rules applied per report
result_bag.save("standardized/BS")    # persist for later
```

## Step 7: Analyze

After standardization, the result DataFrame has consistent columns across all companies and periods. Filter by CIK, date range, or quality category:

```python
# Filter for specific companies
apple_df = result_df[result_df.cik == 320193]

# Filter for date range
mask = (result_df['date'] >= '2022-01-01') & (result_df['date'] <= '2025-12-31')
recent_df = result_df[mask]

# Filter for high-quality data (validation category <= 5 means < 5% error)
quality_df = result_df[result_df.AssetsLiaEquCheck_cat <= 5]
```

## Data Format Reference

The standardized result includes these metadata columns from `present()`:

| Column | Description |
|--------|-------------|
| `adsh` | Accession number (unique report ID) |
| `cik` | Central Index Key (company ID) |
| `name` | Company name |
| `form` | Filing type (10-K or 10-Q) |
| `fye` | Fiscal year end (MMDD) |
| `fy` | Fiscal year |
| `fp` | Fiscal period (FY, Q1, Q2, Q3, Q4) |
| `date` | Report date (datetime) |
| `filed` | Filing date |
| `report` | Report number within the filing |
| `ddate` | Data date (YYYYMMDD) |
| `qtrs` | Number of quarters (0 = point-in-time / balance sheet) |
