# XBRL mapping findings

What we learned about how consistently companies report financial facts, and what other open-source projects offer.
Written 2026-12-22. Known library gaps are logged separately in `SECFSD_GAPS.md`.

**Data measured (unless a section says otherwise):** 2,935 US annual filings from 499 companies, almost all fiscal 2019-2024, in our canonical store.
Smaller companies may look different.

**Evidence labels:** "Measured" means computed on our data. "Agent" means reported by a research agent and not re-checked.

## 1. Which facts are common, and how stable they are

The filings use 2,509 distinct tags. Only 11 appear in at least 90% of filings, 51 in at least half, and 177 in at least 10%.

How to read the table (all measured):

- **Filled:** share of filings where our canonical field has a value.
- **Tags:** mapped tags that occur in the data. One tag means a stable *name*, not a guaranteed identical meaning.
- **Switched:** share of companies whose best-ranked mapped tag changed between years. Based on tag priority, so it ignores derived values.
- **Meaning:** our judgment of how comparable the number is between companies.

| Field | Filled % | Tags | Switched % | Meaning |
|---|---|---|---|---|
| TotalAssets | 99.7 | 1 | 0 | Stable |
| NetIncome | 99.7 | 2 | 14.8 | Stable, but parent-only and total are different numbers |
| Equity | 99.7 | 2 | 13.4 | Stable, same parent or total distinction |
| OCF | 99.6 | 2 | 4.3 | Mostly stable |
| Revenue | 99.3 | 5 | 9.7 | Mostly stable; gross or net presentation varies |
| PretaxIncome | 97.8 | 2 | 30.2 | Mostly stable; may include or exclude equity-method income |
| FinancingCF | 97.8 | 1 | 0 | Mostly stable |
| ICF | 97.5 | 1 | 0 | Mostly stable |
| IncomeTaxExpense | 97.4 | 1 | 0 | Stable |
| EPS_basic | 93.7 | 1 | 0 | Stable; adjust for splits |
| EquityAttributableToParent | 91.6 | 1 | 0 | Stable |
| Cash | 91.1 | 2 | 8.5 | Fallback tag includes restricted cash |
| NetIncomeAttributableToParent | 87.0 | 1 | 0 | Stable |
| CurrentAssets, CurrentLiabilities | 83.5 | 1 | 0 | Stable; banks and insurers usually omit them |
| CapEx | 83.4 | 2 | 3.8 | Varies: may include intangibles |
| Goodwill | 82.0 | 1 | 0 | Stable; blank often means none |
| TotalLiabilities | 78.3 | 1 | 0 | Stable; often derivable when blank |
| OperatingIncome | 76.7 | 1 | 0 | Varies: one-time items placed differently |
| DividendsPaid | 73.5 | 2 | 4.6 | Mostly stable; common only or all dividends |
| AccountsReceivable | 72.9 | 2 | 1.9 | Mostly stable |
| Intangibles | 65.1 | 2 | 2.4 | Mostly stable |
| InterestExpense | 65.0 | 3 | 45.6 | Varies: see tag shifts below |
| GrossProfit | 59.6 | 1 | 0 | Varies with cost of revenue |
| CostOfRevenue | 58.8 | 2 | 2.7 | Varies: depreciation may be in or out |
| SharesOutstanding | 56.0 | 1 | 0 | Stable; the fill gap is worth investigating |
| Inventories | 55.9 | 1 | 0 | Stable; service companies have none |
| LongTermDebt | 53.7 | 3 | 3.5 | Varies: leases and current part may be in or out |
| NonControllingInterest | 51.4 | 1 | 0 | Stable; blank often means none |
| ShortTermDebt | 42.2 | 3 | 8.6 | Varies, and under-mapped |
| OperatingExpenses | 35.5 | 1 | 0 | Varies: may or may not include cost of revenue |

Blank does not prove missing data. It can mean "does not apply", "is zero" or "we do not map the tag".

### Market-wide tag shifts (measured)

- **Interest expense, fiscal 2024:** `InterestExpense` fell from 299 filings to 109, while `InterestExpenseNonoperating` rose from 0 to 170.
- **Pretax income, fiscal 2021:** the `...MinorityInterestAndIncomeLossFromEquityMethodInvestments` tag fell from 186 filings to 82, while the `...ExtraordinaryItemsNoncontrollingInterest` tag rose from 258 to 368.

Many companies moved in the same year, so the likely cause is a change to the standard taxonomy or its guidance (not confirmed).
Check tag counts by year whenever a new fiscal year is loaded.

### Comparison tiers

1. **Across all companies:** revenue, pretax and net income, assets, equity, operating cash flow.
2. **Within an industry:** operating income, gross profit, debt, capital spending.
3. **Against the company's own past:** selling expense, other items, industry-specific lines. Watch for tag changes.

## 2. How a mapped value can be wrong

1. **We map the wrong tag.** Similar names can be different numbers. Where a filing has both tags:

   | Pair | Both present | Differ | Median gap when different |
   |---|---|---|---|
   | `NetIncomeLoss` / `ProfitLoss` | 1,459 | 1,082 | 1.7% |
   | `StockholdersEquity` / version including noncontrolling interest | 1,512 | 1,288 | 1.7% |
   | `Revenues` / `RevenueFromContractWithCustomerExcludingAssessedTax` | 123 | 114 | 15.2% |

2. **The company picks an unusual tag, or invents one.** APA (CIK 1841666, FY2025) reports `Revenues` only by segment. Its own
   `RevenuesAndOther` tag (9,220M) is not revenue: it adds derivative gains and other items to 8,920M of oil and gas revenue.
   Our segment filter drops the segmented value.
3. **The tag is right but the accounting differs.** Mapping cannot fix this; compare within an industry or over time.

## 3. Problems found in our mapping (open)

All measured. None is fixed yet.

| Problem | Size | Proposed fix |
|---|---|---|
| Unmapped long-term debt tag | `LongTermDebt` empty in 1,358 rows; 740 have `LongTermDebtAndCapitalLeaseObligations` | Map it and flag that it may include finance leases |
| Unmapped short-term debt tags | `ShortTermDebt` empty in 1,696 rows; 730 have `DebtCurrent` or `LongTermDebtAndCapitalLeaseObligationsCurrent` | Same |
| Missing debt part counted as zero | 974 rows have exactly one debt field; see `debt_to_equity` in `src/globalfs/screening.py` | Keep unknown separate from zero |
| Balance check ignores temporary equity | Explains 373 of 437 nonzero gaps exactly | Include temporary equity |
| `TotalLiabilities` missing | 636 rows; 627 have the inputs to derive it | Liabilities and equity total, minus equity and temporary equity |
| Possible debt double count | 11 rows, 5 companies: `LongTermDebt` fallback plus current part | Do not add the current part to a total |
| Broker revenue is gross of interest expense | 12 rows, 3 companies | Choose a convention |
| ESEF anchoring never runs | `src/globalfs/adapters/eu.py` reads `_anchor`, which only a test sets | Read anchors from the report package |

## 4. What other projects offer

No project closes all gaps. Local clones are in `alternative_git_repos/` (untracked; its README lists every repo), so URLs are given here.
We read these projects but never ran them.

| Project | License | Worth lifting |
|---|---|---|
| [OpenBB](https://github.com/OpenBB-finance/OpenBB) | Apache-2.0 | `openbb_platform/providers/sec/openbb_sec/utils/statement_schema/`: 250 fields, 1,199 tags, sum rules. Best broad US base |
| [rnparks](https://github.com/rnparks/python-for-dera-financial-datasets) | CC0 | `data/reference/compustat_item_map.csv`: 89 items with formulas for debt, SG&A, D&A. `sql/03_gold/050_canonical_concepts.sql`: revenue tag order by industry |
| [arkad](https://github.com/ironcapitaleu/arkad) | MIT or Apache-2.0 | `xbrl/src/us_gaap/mappings.rs`: revenue tags that are only part of a total |
| [edgartools](https://github.com/dgunning/edgartools) | MIT | `edgar/xbrl/standardization/gaap_mappings.json`: 2,766 tag entries, some low confidence |
| [edgar-mcp](https://github.com/tlevin1/edgar-mcp) | MIT | `edgar_mcp/checks.py`: accounting identity checks |
| [edgar-xbrl-financials](https://github.com/kghoff/edgar-xbrl-financials) | MIT | `src/industryOverlays.js`: bank, REIT and insurer tag lists; skip its merge logic |
| [edgarjure](https://github.com/clojure-finance/edgarjure) | Apache-2.0 | `resources/edgar/reclass/`: debt and D&A rules |
| [xbrl-reconcile](https://github.com/sushantpatil2899/xbrl-reconcile) | MIT | Q4 = full year minus nine months, only if neither was restated |
| [DQC rules](https://github.com/DataQualityCommittee/dqc_us_rules) | Custom, keep notice | `docs/`: sign, scale and consistency checks |
| [Equibles](https://github.com/daniel3303/Equibles) | **AGPL-3.0, ideas only** | Reads ESEF anchors from definition linkbases |
| [fonrex](https://github.com/fonrex/fonrex) | **AGPL-3.0, ideas only** | US and IFRS tags per column |

### Cautions

- **OpenBB US lists:** the SG&A list can fall back to only selling or only general expense. The long-term debt list includes `NetDebt`.
- **OpenBB IFRS lists:** use as a candidate pool only. `LoansAndAdvancesToCustomers`, `InterestRevenueExpense` and `InsuranceContractsIssuedThatAreLiabilities` are absent.
- **AGPL projects:** do not copy code. The Japanese parser `youseiushida__edinet` is also AGPL.

### Still without a good source

- Oil and gas reserves, lease operating costs, utility rate base (Agent).
- European banks and insurers, and German ESEF data (Agent; search was limited).
- A hand-verified answer key. Zenodo record 22832210 (4,915 companies, CC BY 4.0) is machine-built, so use it only to flag disagreements (Agent).

### Company-specific tags: rule to try

1. If a standard revenue tag on the income statement has only segmented values, take the single-segment candidate. Accept it only if it adds up with the following lines to the next total.
2. Accept a company's own revenue tag only if it sits above the first expense, its label is a revenue total without "and other", and its parts sum.
3. Log everything else for a manual per-company override.

Test it by hiding known revenue values and measuring how many it recovers.

## 5. Breaking down a section: investing cash flow

A fixed tag list does not work: 3,691 filings use 3,016 distinct tags between the operating and investing totals.
Use the company's own statement layout instead.

**Method:** take the lines between the operating and investing totals in `pre.txt` for the cash flow statement. Join values
from `num.txt` (same period, four quarters, no segment). Flip the sign where `negating` is 1. Check that the lines sum to the reported total.

**Test (measured, 2026q1 10-K filings):**

- 4,262 filings, 3,691 testable. The other 571 were not diagnosed.
- Lines sum exactly to the total in 3,508 (95%), within rounding in 27, and do not in 150. Six had no operating total first.
- Median 4 lines per filing, maximum 27.
- 42% of filings have at least one company-specific tag here; 15% of all lines are company-specific.
  Keep these tags: `OfficialTagsOnlyRawFilter` removes them and breaks the sum.
- The 20 most common standard tags cover 51% of lines, the top 100 cover 78%.

**Categories, first draft:** keywords on tag names and labels, for the filings that summed. Correctness was not checked, and errors are
known (for example, "leasehold improvements" matches the loan and lease rule).

| Category | Share of investing cash movement, average filing |
|---|---|
| Property and equipment | 37.8% |
| Securities and investments | 37.3% |
| Loans and receivables | 8.0% |
| Acquisitions | 7.3% |
| Intangibles and software | 4.6% |
| Divestitures | 2.0% |
| Labelled "other" by the company | 0.5% |
| Insurance policies | 0.3% |
| Unclassified | 1.5% |

**Limits:** a matching sum proves the lines are complete, not that each category is right. About 10% of lines look netted
(for example purchases less sales) and cannot be split from the statement alone. Put them in a "net" bucket.

### Same method on the other statements

Tested on 4,208 10-K filings from 2026q1. Each key total is compared with the lines
above it in the company's own layout, collapsing subtotals on the way.

| Check | Filings tested | Adds up |
|---|---|---|
| Investing cash flow | 3,668 | 98.0% |
| Financing cash flow | 4,008 | 96.1% |
| Operating cash flow | 4,059 | 93.4% |
| `CostsAndExpenses` | 916 | 95.3% |
| `OperatingExpenses` | 1,722 | 95.1% |
| Income statement down to operating income | 3,018 | 95.3% |
| Income statement down to pretax income | 3,062 | 89.2% |
| Income statement down to net income | 3,998 | 86.5% |
| Assets | 4,114 | 92.7% |
| Liabilities plus equity | 4,114 | 90.4% |

- "Adds up" includes rounding differences of up to two reporting units.
- 73% of filings pass every check that applies to them.
- Control: with deliberately wrong totals, at most 0.4% pass any check.
- **Keep lines reported only by class or segment.** Dropping every row with `segments`
  loses lines such as Class A common stock. Restoring them (one-axis rows, summed,
  share class first) raised liabilities plus equity from 69.5% to 90.4%.
- Costs are shown positive, so the income checks infer signs, allowing at most two
  lines to go against the expected direction.
- Adding up shows no line is missing. It does not show that a line has the right category.

**Debt needs notes.** Before segment lines were restored, 2,819 of 4,202 balance sheets
showed a debt line by keyword search (549 distinct tags, median two lines). Another 502
filings had debt cash flows but no such line. Some of those repaid all debt; others may
include it in another line. The statement rarely shows maturities, rates or covenants.

**Cost detail varies.** Share of income statements with a matching line: cost of sales
50%, depreciation or amortization 43% (91% in the cash flow statement), research and
development 35%, combined SG&A 32%. These are tag-name matches, not checked by hand.

## 6. Where a fact's definition can be found

| Source | What it tells us | In our local data |
|---|---|---|
| `plabel` in `pre.txt` | The company's own line label | Yes |
| Position and neighbouring lines | Which total it belongs to | Yes |
| Tag documentation (SEC `tag.txt`, filing label file) | Definition, including for company-specific tags | No |
| Calculation file in the filing | Which lines the company says add up to which total | No |
| Accounting policy and detail notes (filing, or SEC Financial Statement and Notes data sets) | How the company defines and splits the item | No |

The last three rows are from general knowledge of SEC filings, not tested here. A standard tag's documentation is the same for every company,
so the notes are the only source that explains one company's own treatment.

## 7. Recommended order

1. Map the missing debt tags and stop treating unknown debt as zero.
2. Fix the balance check and derive missing total liabilities.
3. Port the accounting checks; hand-verify about 30 company-years.
4. Add industry revenue rules, then the company-specific rule.
5. Store the source tag and a confidence flag with each canonical value.
