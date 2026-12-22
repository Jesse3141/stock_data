# edgar_api

SEC Financial Statement Data Sets (via [secfsdstools](https://github.com/HansjoergW/sec-fincancial-statement-data-set)) plus `globalfs`, a multi-market (US/KR/JP/EU) canonical financials pipeline. No paid APIs.

## Setup

```bash
conda env create -f environment.yml
conda activate secfsd
python -m src.globalfs update     # download/refresh the SEC cache (~2-4 GB first run)
```

SEC data lives where `~/.secfsdstools.cfg` points (default `~/secfsdstools/data`: parquet + SQLite index). globalfs outputs go to `data/globalfs/` (git-ignored).

## CLI (`python -m src.globalfs <cmd>`)

| Command | What it does |
|---|---|
| `ingest <us\|kr\|jp\|eu> --years 2021-2025 [--universe NAME] [--cik CIK,...]` | Extract facts into `data/globalfs/facts/`. `--cik` (us only) limits the run; unknown CIKs are added to `knowledge/global_companies.csv` from `companies_info.csv`. KR/JP need `DART_API_KEY` / `EDINET_API_KEY`. |
| `map` | Facts -> `canonical/all.parquet` |
| `coverage` | Per-market coverage + ingest state |
| `screen '<json DSL>'` or `screen --archetype fast_growers` | Threshold screen or Peter Lynch archetype screen |
| `financials <entity_id\|ticker\|name> <market> [--years A-B] [--currency CCY]` | One company's canonical rows |
| `prices [--market MKT]` | Refresh `knowledge/prices.parquet` (yfinance) |
| `update` | Refresh the secfsdstools SEC cache |
| `prudence --sic 3711` / `--cik 320193,789019 [--start D --end D]` | Financing prudence scorecard |
| `retry <market> [--reset-empty]` | Requeue retriable ingest failures |

Example, one new US company end to end:

```bash
python -m src.globalfs ingest us --years 2021-2025 --cik 1334036
python -m src.globalfs map
python -m src.globalfs financials CROX us
```

**Windows:** secfsdstools uses multiprocessing, so any script that loads SEC data must run as a file under `if __name__ == "__main__":` (never piped via stdin).

## Tests

```bash
python -m pytest tests/unit_tests -q     # live API tests are skipped; run with -m live
```

## how to use: see notebook 3


easily look up the cik from company name. 

get report for chosen company

a key feature is the report standardiser:
bs_standardizer = BalanceSheetStandardizer()
is_standardizer = IncomeStatementStandardizer()
cf_standardizer = CashFlowStandardizer()

income statement:
Revenues - CostOfRevenue = GrossProfit
OperatingExpenses: SG&A + other operating expenses
AllIncomeTaxExpenseBenefit: provision for taxes or taxes
NetIncomeLoss: actual income. after operating cashflows. 

Cashflow:
recall that 'accounting' costs, such as depreciation are usually added back in cashflow since no actual cash  expense was registered for the depreciation. 
also taxes - often a difference between when tax liabilty recognised to when actually paid (buffet called this an interest free loan). 
simmilarly, while giving workers stocks (sharebased compensation) is registered as a cost, it doesn't actually involve cash.
recievables: how much they are owed. means that of the profit registered, some hasn't actually been collected as cash. so when increase - a cash outlfow. 
accounts payable is the opposite: the comapny owes (registered cost) but actaully still has the cash. ditto accrued liabilaties. 


NetCashProvidedByUsedInFinancingActivitiesContinuingOperations: everythin the registered under financing activities: debt payment and issuance, stock, dividende etc




# collector 
loads data  into rawdatabag. 
it diffrentiates between the get flow, and the collect. 
during get, define what to get, and how to filter. like dask graph building, before execution.
collect gets the data according to the get plan. eg:
````
collector: SingleReportCollector = SingleReportCollector.get_report_by_adsh(adsh=apple_10k_2022_adsh, stmt_filter=['BS'])
rawdatabag = collector.collect()
```
would only load the balance sheet.
after collect, the data is in a raw data bag, with:
1. sub_df: company meta
2. pre_df (presentatio): info on the tags in the report and their meaning or human labels. 
```
                                                   tag       version              plabel
stmt                                    tag       version                     plabel
0   BS  CashAndCashEquivalentsAtCarryingValue  us-gaap/2020  Cash and cash equivalents
1   BS                  ReceivablesNetCurrent  us-gaap/2020           Receivables, net
```
3. num_df: the actual values for the tags

note, the filtering applies to pre_df, which knows which statement each value belongs to. 
raw databag has a join method which joins the num_df on the pre_df to apply filtering
can also filter by tag.

`MultiReportCollector` can colect and integrate data from multiple reports by index or adsh.

## company collector
collects data for multiple companies:
```
apple_cik = 320193
microsoft_cik = 789019
collector = CompanyReportCollector.get_company_collector(ciks=[apple_cik, microsoft_cik])
```
