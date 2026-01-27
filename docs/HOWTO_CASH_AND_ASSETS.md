# How To: Get Cash and Ready Assets by Quarter (2022--2026)

This guide shows how to extract **cash and cash equivalents** plus **current assets** (the "ready" liquid assets) at the start of each quarter for a chosen set of companies, using the Balance Sheet Standardizer.

## Background

The Balance Sheet Standardizer produces these relevant columns:

| Column | Meaning |
|--------|---------|
| `Cash` | Cash and cash equivalents (mapped from `CashAndCashEquivalentsAtCarryingValue`) |
| `AssetsCurrent` | Total current assets (cash + receivables + inventory + marketable securities + other) |
| `Assets` | Total assets |

Balance sheet values are **point-in-time** (`qtrs == 0`), reported at the end of each fiscal period. A value at the end of Q4 2021 is the same as the start of Q1 2022.

## Approach A: Use ZipCollector (load by quarter zips)

Best when you want data for all companies across specific quarters.

```python
import pandas as pd
from secfsdstools.d_container.databagmodel import JoinedDataBag
from secfsdstools.e_collector.zipcollecting import ZipCollector
from secfsdstools.u_usecases.bulk_loading import default_postloadfilter
from secfsdstools.f_standardize.bs_standardize import BalanceSheetStandardizer

# 1. Collect all BS data for quarters spanning 2022-2026
#    Include Q4 2021 to get "start of Q1 2022" values
quarter_names = [
    "2021q4.zip",
    "2022q1.zip", "2022q2.zip", "2022q3.zip", "2022q4.zip",
    "2023q1.zip", "2023q2.zip", "2023q3.zip", "2023q4.zip",
    "2024q1.zip", "2024q2.zip", "2024q3.zip", "2024q4.zip",
    "2025q1.zip", "2025q2.zip", "2025q3.zip", "2025q4.zip",
    # add 2026 zips as they become available
]

collector = ZipCollector.get_zip_by_names(
    names=quarter_names,
    forms_filter=["10-K", "10-Q"],
    stmt_filter=["BS"],
    post_load_filter=default_postloadfilter
)

joined_bag = collector.collect().join()

# 2. Standardize
bs_std = BalanceSheetStandardizer()
result_df = joined_bag.present(bs_std)

# 3. Filter for target companies
target_ciks = [
    320193,   # Apple
    789019,   # Microsoft
    1652044,  # Alphabet (Google)
    1018724,  # Amazon
    1045810,  # NVIDIA
]

df = result_df[result_df.cik.isin(target_ciks)].copy()

# 4. Filter date range: end-of-period dates from late 2021 through 2026
df = df[(df['date'] >= '2021-09-01') & (df['date'] <= '2026-12-31')]

# 5. Select the columns we care about
cash_assets = df[['cik', 'name', 'form', 'fy', 'fp', 'date',
                   'Cash', 'AssetsCurrent', 'Assets']].sort_values(['cik', 'date'])

print(cash_assets)
```

## Approach B: Use CompanyReportCollector (load by company)

Best when you want data for a small number of specific companies.

```python
import pandas as pd
from secfsdstools.e_collector.companycollecting import CompanyReportCollector
from secfsdstools.e_filter.rawfiltering import (
    ReportPeriodRawFilter, MainCoregRawFilter,
    OfficialTagsOnlyRawFilter, USDOnlyRawFilter
)
from secfsdstools.f_standardize.bs_standardize import BalanceSheetStandardizer

target_ciks = [320193, 789019, 1652044, 1018724, 1045810]

# 1. Collect all 10-K and 10-Q filings for these companies
collector = CompanyReportCollector.get_company_collector(
    ciks=target_ciks,
    forms_filter=["10-K", "10-Q"]
)

rawdatabag = collector.collect()

# 2. Apply standard filters
filtered = (rawdatabag
    [ReportPeriodRawFilter()]
    [MainCoregRawFilter()]
    [OfficialTagsOnlyRawFilter()]
    [USDOnlyRawFilter()]
)

joined_bag = filtered.join()

# 3. Standardize
bs_std = BalanceSheetStandardizer()
result_df = joined_bag.present(bs_std)

# 4. Filter to 2022-2026 date range
df = result_df[(result_df['date'] >= '2021-09-01') & (result_df['date'] <= '2026-12-31')].copy()

# 5. Select columns
cash_assets = df[['cik', 'name', 'form', 'fy', 'fp', 'date',
                   'Cash', 'AssetsCurrent', 'Assets']].sort_values(['cik', 'date'])

print(cash_assets)
```

## Approach C: Load a Pre-Built Standardized Dataset

If you already ran the bulk processing from notebook `06_bulk_data_processing_deep_dive.ipynb` and then standardized with `07_01_BS_standardizer.ipynb`, you can load the saved result directly:

```python
from secfsdstools.f_standardize.standardizing import StandardizedBag

result_bag = StandardizedBag.load("standardized/BS")
result_df = result_bag.result_df

# Filter to target companies and date range
target_ciks = [320193, 789019, 1652044, 1018724, 1045810]
df = result_df[
    result_df.cik.isin(target_ciks) &
    (result_df['date'] >= '2021-09-01') &
    (result_df['date'] <= '2026-12-31')
].copy()

cash_assets = df[['cik', 'name', 'form', 'fy', 'fp', 'date',
                   'Cash', 'AssetsCurrent', 'Assets']].sort_values(['cik', 'date'])
```

## Understanding "Start of Quarter"

SEC filings report balance sheet values as of the **end** of a period. To get the value at the **start** of a quarter, use the end-of-previous-period value:

| Want start of | Use end-of |
|---------------|-----------|
| Q1 2022 | Q4 2021 (or FY 2021) filing date |
| Q2 2022 | Q1 2022 filing date |
| Q3 2022 | Q2 2022 filing date |
| Q4 2022 | Q3 2022 filing date |
| Q1 2023 | Q4 2022 (or FY 2022) filing date |

For companies with non-calendar fiscal years (e.g., Apple ends in September), the quarter boundaries differ. The `fp` column (FY, Q1, Q2, Q3, Q4) and `fye` column (fiscal year end MMDD) clarify which period each row represents.

## Filtering by Data Quality

The standardizer applies validation checks. Each row has `*Check_cat` columns with categories 0 (exact), 1 (<1% error), 5 (<5%), 10 (<10%), 100 (>10%). For reliable analysis:

```python
# Keep only rows where all checks pass within 5%
high_quality = cash_assets_full[
    (cash_assets_full['AssetsCheck_cat'] <= 5) &
    (cash_assets_full['AssetsLiaEquCheck_cat'] <= 5)
]
```

## Using sector_utils to Find Companies by Industry

To analyze all companies in a specific sector instead of hard-coding CIKs:

```python
import sys
sys.path.insert(0, '../src')
from sector_utils import get_sector_ciks, get_sector_name

# SIC 3571 = Electronic Computers
ciks = get_sector_ciks(3571)
print(f"Found {len(ciks)} companies in '{get_sector_name(3571)}'")

# Then pass ciks to any collector above
```

## Column Reference

Full list of Balance Sheet Standardizer output columns:

| Column | Description |
|--------|-------------|
| `Assets` | Total assets |
| `AssetsCurrent` | Current assets (liquid, < 1 year) |
| `Cash` | Cash and cash equivalents |
| `AssetsNoncurrent` | Non-current assets (long-term) |
| `Liabilities` | Total liabilities |
| `LiabilitiesCurrent` | Current liabilities (due < 1 year) |
| `LiabilitiesNoncurrent` | Non-current liabilities |
| `Equity` | Total equity (= HolderEquity + TemporaryEquity + RedeemableEquity) |
| `HolderEquity` | Stockholders' or partners' equity |
| `RetainedEarnings` | Accumulated retained earnings (or deficit) |
| `AdditionalPaidInCapital` | Capital paid in excess of par value |
| `TreasuryStockValue` | Value of repurchased shares |
| `TemporaryEquity` | Temporary equity components |
| `RedeemableEquity` | Redeemable equity components |
| `LiabilitiesAndEquity` | Liabilities + Equity (should equal Assets) |
