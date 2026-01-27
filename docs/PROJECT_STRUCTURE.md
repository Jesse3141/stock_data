# Project Structure

This project provides tools for accessing, analyzing, and standardizing SEC EDGAR financial statement data using the [secfsdstools](https://github.com/HansjoergW/sec-fincancial-statement-data-set) library. All data is free, public, and cached locally in Parquet/SQLite format.

## Directory Layout

```
stock_data/
├── docs/                  # Project documentation (you are here)
├── knowledge/             # Reference CSV/PDF data for lookups
├── notebooks/             # Tutorial and analysis Jupyter notebooks
├── small_data/            # Sample SEC dataset for cloud/quick dev
├── src/                   # Custom Python modules
├── tests/                 # Unit tests
├── .secfsdtools.cfg       # secfsdstools config (points to ./small_data/)
├── .gitattributes         # Git LFS tracking for .parquet and .db files
├── environment.yml        # Conda environment (Python 3.11)
├── setup.py               # Package setup
└── README.md              # Quick-start instructions
```

## `src/` -- Source Code

| File | Purpose |
|------|---------|
| `__init__.py` | Package marker |
| `sector_utils.py` | Map between CIK, SIC codes, and industry classifications. Functions: `get_sector_ciks()`, `get_cik_sector()`, `get_sector_name()`, `get_company_info()`, `list_available_sectors()` |
| `00_update_data.py` | Download/update SEC FSD data via secfsdstools |

## `knowledge/` -- Reference Data

| File | Rows | Description |
|------|------|-------------|
| `companies_info.csv` | ~9,700 | Company master: CIK, ticker, title, SIC code |
| `sic_industry_code.csv` | ~445 | SIC code reference: code, office, industry title |
| `sic_latest_per_company.csv` | ~16,100 | Latest SIC code assigned to each company |
| `fact names.csv` | ~500 | Financial fact/tag definitions |
| `gaap_fact_names.txt` | -- | US-GAAP accounting term list |
| `ifsr_fact_names.txt` | -- | IFRS accounting term list |
| `api-overview.pdf` | -- | SEC API documentation |
| `pds_dissemination_spec.pdf` | -- | SEC data dissemination spec |

## `notebooks/` -- Tutorials (21 notebooks)

Numbered notebooks follow a progressive learning path:

| # | Notebook | Topic |
|---|----------|-------|
| 01 | `01_quickstart.ipynb` | First-time user guide: collectors, filters, presenters |
| 03 | `03_explore_with_interactive_notebook.ipynb` | Interactive data exploration |
| 04 | `04_collector_deep_dive.ipynb` | SingleReport, MultiReport, Company, Zip collectors |
| 05 | `05_filter_deep_dive.ipynb` | RawFilters: period, coreg, official tags, USD only |
| 06 | `06_bulk_data_processing_deep_dive.ipynb` | Load all BS/CF/IS data (parallel & serial) |
| 06.01 | `06_01_bulk_data_memory_efficiency.ipynb` | Memory-optimized bulk loading |
| 07.00 | `07_00_standardizer_basics.ipynb` | How the standardizer rule framework works |
| 07.01 | `07_01_BS_standardizer.ipynb` | Balance Sheet standardizer (Cash, Assets, Equity, ...) |
| 07.02 | `07_02_IS_standardizer.ipynb` | Income Statement standardizer |
| 07.03 | `07_03_CF_standardizer.ipynb` | Cash Flow standardizer |
| 07.04 | `07_04_customize_standardizer.ipynb` | Write your own standardizer rules |
| 08.x | `08_00` through `08_03` | Automation: scheduled updates and processing |
| 09 | `09_00_segments_basics.ipynb` | Segment-level analysis |
| 10 | `10_00_daily_financial_report_updates.ipynb` | Keeping data fresh with daily updates |
| -- | `sector_comp.ipynb` | Sector comparison analysis |
| -- | `analyze.ipynb` | General-purpose analysis |

## `small_data/` -- Sample Dataset

A lightweight subset (14 quarters, Q1 2022 -- Q2 2025) stored with Git LFS so cloud environments work without downloading the full ~1.8 GB dataset.

```
small_data/
├── parquet/quarter/
│   ├── 2022q1.zip/  {num.txt.parquet, pre.txt.parquet, sub.txt.parquet}
│   ├── ...
│   └── 2025q2.zip/
└── db/
    └── secfsdstools.db   (SQLite index)
```

Each quarter zip contains three Parquet files:

| File | Content |
|------|---------|
| `sub.txt.parquet` | Submission metadata (company, form type, dates) |
| `pre.txt.parquet` | Presentation: which tags appear in which statement and in what order |
| `num.txt.parquet` | Numerical values for each tag |

## `tests/`

```
tests/unit_tests/
└── test_sector_utils.py   # Tests for src/sector_utils.py
```

## Tech Stack

| Component | Version / Tool |
|-----------|---------------|
| Language | Python 3.11 |
| Core library | `secfsdstools >= 2.4.2` |
| Data manipulation | `pandas >= 2.2` |
| Columnar storage | `pyarrow >= 16` (Parquet) |
| Database | SQLite (index/cache) |
| Env management | Conda (`environment.yml`) |
| Large files | Git LFS (`.parquet`, `.db`) |
| Notebooks | Jupyter |
