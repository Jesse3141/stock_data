# secfsdstools gaps log

What the library does not give us, and how the repo fills each gap. Found by working real companies end to end.
Status: **fixed** (in code), **workaround** (notebook or manual only), **open**.

| ID | Gap | Found on | Fill | Status |
|---|---|---|---|---|
| G1 | Debt held only as convertible notes is tagged `ConvertibleDebtNoncurrent`/`Current`. These tags were not in our mapping, so `LongTermDebt` read as empty | BMRN | Added to `mapping/us_gaap.csv` at priority 3. `LongTermDebtNoncurrent` still wins when present | fixed 2026-12-14 |
| G2 | `default_postloadfilter` includes `USDOnlyRawFilter`, which deletes every fact from a non-USD filer | Toyota, Novo | `adapters/us.py` applies the other three filters and keeps each filing's dominant currency | fixed |
| G3 | The default filter chain omits `NoSegmentInfoRawFilter`, so product and region rows share the consolidated tag | — | `_drop_segment_and_partial_rows` keeps `segments == ''` | fixed |
| G4 | One filing holds several durations per tag (3-month plus year-to-date in a 10-Q; Q4 3-month plus annual in a 10-K) | — | Keep `qtrs == 0` for BS and the full-span `qtrs` for IS/CF | fixed |
| G5 | Revenue tag changed under ASC 606 (`Revenues` to `RevenueFromContractWithCustomer…`) | BMRN 2018 | Priority list in `mapping/us_gaap.csv` | fixed |
| G6 | US ingest is 10-K only. Interim periods are absent from the canonical store, even though the schema and `discrete_quarters` support them | BMRN | Notebook `joined_to_facts_all` extends the adapter to 10-Q (fp Q1/Q2/Q3 to Q1/HY/Q3, year-to-date `qtrs`) | workaround; port into `adapters/us.py` |
| G7 | FSDS is published quarterly with a lag. The latest 10-Q is often missing (the BMRN Q3-2026 10-Q, filed 2026-11-03, was not in the 2026q3 zip) | BMRN | SEC `companyfacts` API (data.sec.gov, no key). Select by period end plus duration, not `fy`/`fp` | workaround |
| G8 | No filing text: MD&A, risk factors and notes are not in FSDS | BMRN Q2-2026 acquisition | `adsh` links to the EDGAR index URL. `edgartools` can extract items | open |
| G9 | Canonical schema lacks R&D, SG&A, D&A, share-based comp, acquisitions, acquired IPR&D, diluted shares | BMRN | Notebook resolves these from facts with priority lists | open; promote to canonical fields |
| G10 | `update()` skips silently if it last checked within 24h | store refresh | `update(force_update=True)` | workaround |
| G11 | 2017q2 parquet fails `IndexingTask` on update. Files are intact, but its filings are missing from the company index | store refresh | — | open |
| G12 | Placeholder `useragentemail` in `~/.secfsdstools.cfg` | store refresh | User sets it in config | fixed |
| G13 | `ingest eu` lists filings by querying every EU filing for each year-end date, then filters by LEI. The listing times out (filings.xbrl.org read timeout 30s) before reaching one company. Sobi's FY2025 ESEF report is also not on filings.xbrl.org yet | Sobi | Query by LEI (`filter entity.identifier`), then reuse `EUAdapter.fetch` and `extract_facts` | workaround; add a per-LEI listing path to `adapters/eu.py` |
| G14 | Filers switch tags between filings. BMRN's Q3-2026 10-Q moved R&D from `ResearchAndDevelopmentExpense` to `ResearchAndDevelopmentExpenseExcludingAcquiredInProcessCost` and split out a $288M acquired IPR&D write-off. Locking to the prior filing's tag returns nothing | BMRN | Try the prior filing's tag first, then the rest of the priority list | workaround (`notebooks/fsds_helpers.py`) |
| G15 | Foreign private issuers file quarterly results on 6-K with no XBRL, so FSDS has annual 20-F data only | ASND, AZN | none; annual comparison only | open |
| G16 | `OfficialTagsOnlyRawFilter` drops company extension tags. RARE, PTCT and SRPT tag cost of sales with their own tags, ASND its capex, so those lines vanish | RARE, PTCT, SRPT, ASND | Implied cost of revenue = operating costs − R&D − SG&A − acquired IPR&D (flagged in the peer notebook). Better: keep extension rows and map by `plabel` | workaround |
