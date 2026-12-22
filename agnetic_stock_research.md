# Open-Source Repositories and Free Libraries for Agentic Value Investing Workflows

## Executive summary

For an **agentic value-investing workflow** that needs to ingest real filings, normalize financials, and support text extraction and semantic search, the strongest open-source stack is **modular rather than monolithic**. In practice, the best current combination is: **EdgarTools** for U.S. SEC filings; **Arelle** as the cross-jurisdiction XBRL/iXBRL engine; **ESMA’s `esef_toolkit` plus `xbrl-filings-api`** for EU and UKSEF public iXBRL filings; **`edinet-tools`** for Japan; **OpenDartReader** or **`dart-fss`** for Korea; and, for India, **`niftyterminal`** plus **BseIndiaApi** as the most useful open-source options I found, although India remains the weakest jurisdiction for direct regulator-grade public-document automation in open source. For NLP and semantic retrieval, the best supporting layer is **PyMuPDF** or **Unstructured** for PDF/HTML conversion, combined with **LlamaIndex** or **Haystack** for indexing and retrieval. citeturn31view0turn30view1turn29view1turn15view1turn24view4turn23view4turn22view0turn22view1turn13view6turn13view7turn28view2turn27view1

The **best overall single repository for U.S. agentic workflows** is **[dgunning/edgartools](https://github.com/dgunning/edgartools)** because it combines filing retrieval, typed objects, standardized XBRL financial statements, historical concept queries, section extraction, full-text search, and LLM-ready output in one Python package. It supports 20+ form types, directly exposes revenue/EPS and other line items as DataFrames, and explicitly includes section extraction for MD&A and Risk Factors. citeturn31view0turn31view1

For **cross-border XBRL parsing**, **[Arelle/Arelle](https://github.com/Arelle/Arelle)** is the anchor dependency. It supports XBRL 2.1, Inline XBRL 1.1, xBRL-JSON, xBRL-CSV, and filing-program validation rules for the SEC, ESEF, HMRC, and others, which makes it the best base parser when you need one engine across U.S., EU, UK, Japan, and Korea. citeturn30view1turn18view2

For **EU and UK listed issuers**, the best free public-index route is currently **`filings.xbrl.org`**, which covers **ESEF** and **UKSEF** through a public API, and is wrapped nicely by **[lsalmela/xbrl-filings-api](https://github.com/lsalmela/xbrl-filings-api)**. If you want a regulator-backed extraction flow rather than just an API wrapper, **[European-Securities-Markets-Authority/esef_toolkit](https://github.com/European-Securities-Markets-Authority/esef_toolkit)** is the most relevant new project. The catch is that ESMA itself states this is **best-efforts** and **not fully comprehensive**, with national OAMs remaining the authoritative source until ESAP matures. citeturn23view5turn23view6turn15view1turn29view1turn29view2

For **Japan**, **[matthelmer/edinet-tools](https://github.com/matthelmer/edinet-tools)** is the standout open-source option I found. It is unusually strong: it parses **42 EDINET document types**, downloads **XBRL, PDF, and HTML**, preserves `raw_facts` and `text_blocks`, and explicitly handles Japanese issuers filing under **J-GAAP, IFRS, and U.S. GAAP**. That makes it one of the few jurisdiction-specific repos that is already close to a real analyst-grade ingestion layer. citeturn24view4turn25view3turn24view0

For **Korea**, **[FinanceData/OpenDartReader](https://github.com/financedata/opendartreader)** is the most convenient ingestion-and-query wrapper, while **[josw123/dart-fss](https://github.com/josw123/dart-fss)** is the stronger choice if you specifically want heavier scraping and financial-statement extraction. Korea is better served than India because the official OpenDART APIs already expose major accounts, full financial statements, financial indicators, original XBRL files, and notes-download endpoints. citeturn23view3turn23view4turn13view3turn13view4turn25view0

For **India**, the open-source landscape is materially weaker for direct statutory filings than for exchange-hosted results. The most practically useful repo I found is **[mwsurjith/niftyterminal](https://github.com/mwsurjith/niftyterminal)** because it normalizes **modern XBRL** and **legacy HTML** into a single schema and exposes quarterly and annual P&L, balance-sheet, cash-flow, and annual-report functions. **[BennyThadikaran/BseIndiaApi](https://github.com/BennyThadikaran/BseIndiaApi)** is useful for BSE corporate announcements and actions, but it is not a full filing parser. I did **not** find a similarly strong, well-maintained open-source repo that directly automates broad **MCA V3 public-document retrieval**; that is a real gap. This last sentence is an inference from the reviewed repositories and official MCA portal posture, not a regulator statement. citeturn22view0turn25view4turn22view1turn6search7turn6search1

## How the data pipeline fits together

The most robust architecture is to treat **regulator/exchange-specific fetchers** as the ingestion layer, **Arelle / py-xbrl / Brel / jurisdiction-specific wrappers** as the parsing layer, then run a separate **mapping and canonicalization layer** to normalize financial concepts, and finally feed the result into a **document extraction + vector search** layer for analyst and agent workflows. Repositories like EdgarTools and `niftyterminal` already blend several of these stages, but cross-country coverage still requires a composable stack. This is an inference from the reviewed repositories’ scope and coverage. citeturn31view0turn30view1turn15view1turn25view3turn23view4turn25view4turn27view1turn28view2

```mermaid
flowchart LR
    A[Official sources and public filing indexes] --> B[Ingestion layer]
    B --> C[Parsing layer]
    C --> D[Normalization layer]
    D --> E[Storage and history layer]
    E --> F[Analysis layer]

    A --> A1[SEC EDGAR]
    A --> A2[Companies House]
    A --> A3[filings.xbrl.org ESEF and UKSEF]
    A --> A4[Japan EDINET]
    A --> A5[Korea OpenDART]
    A --> A6[NSE and BSE India]

    B --> B1[EdgarTools]
    B --> B2[sec-edgar-downloader]
    B --> B3[ch-api]
    B --> B4[xbrl-filings-api]
    B --> B5[edinet-tools]
    B --> B6[OpenDartReader]
    B --> B7[dart-fss]
    B --> B8[niftyterminal]

    C --> C1[Arelle]
    C --> C2[py-xbrl]
    C --> C3[Brel]
    C --> C4[sec-parser]
    C --> C5[PyMuPDF and Unstructured]

    D --> D1[Concept mapping]
    D --> D2[Currency and unit normalization]
    D --> D3[Period alignment]
    D --> D4[Canonical metrics]

    E --> E1[Parquet or SQL]
    E --> E2[Vector indexes]
    E --> E3[Historical filing store]

    F --> F1[Screening and backtests]
    F --> F2[MD&A and risk-factor NLP]
    F --> F3[Semantic search]
    F --> F4[LLM agents and reports]
```

## Comparative table of top candidates

### Primary source, parsing, and standardization candidates

| Repository | Best use | Market coverage | Source(s) used | Formats | Standardization depth | Maturity snapshot |
|---|---|---|---|---|---|---|
| [dgunning/edgartools](https://github.com/dgunning/edgartools) | Best U.S. all-in-one library | US | SEC EDGAR | XBRL, HTML, textified filings | Strong: standardized income statement, balance sheet, cash flow, concept history, section extraction, DataFrames, RAG-ready text citeturn31view0turn31view1 | ~2k+ stars in GitHub topic/search snippets; active in 2026; MIT citeturn20search0turn19search12turn20search6turn20search11 |
| [jadchaar/sec-edgar-downloader](https://github.com/jadchaar/sec-edgar-downloader) | Simple bulk filing fetcher | US | SEC EDGAR | Raw filing packages, HTML/text payloads | Low: downloads all SEC filing types but leaves normalization to downstream tools citeturn13view1 | 710 stars; latest release Feb 2, 2026; MIT citeturn18view1 |
| [alphanome-ai/sec-parser](https://github.com/alphanome-ai/sec-parser) | Best SEC HTML structure extraction | US | SEC EDGAR via public data and `sec-downloader` | HTML | Medium for text only: semantic tree of sections, paragraphs, and tables; excellent for MD&A/Risk Factors NLP but not for canonical financial metrics citeturn17view0 | 288 stars; updated 4 days before Jul 6, 2026 in topic results; MIT citeturn18view3turn21search13 |
| [Arelle/Arelle](https://github.com/Arelle/Arelle) | Best universal XBRL/iXBRL parser and validator | Global; especially US, EU, UK | Any XBRL/iXBRL filing source | XBRL, iXBRL, xBRL-JSON, xBRL-CSV | Medium by itself: parses and validates broadly, but you still need your own concept mapping layer for canonical metrics citeturn30view1 | 214 stars; latest release Jun 25, 2026; Apache-2.0 citeturn18view2turn10search5 |
| [European-Securities-Markets-Authority/esef_toolkit](https://github.com/European-Securities-Markets-Authority/esef_toolkit) | Best EU listed-company extraction flow | EU, optionally GB | filings.xbrl.org as interim source; original OAMs remain authoritative | ZIP, iXBRL/XHTML | Strong for ESEF facts, dimensions, anchoring, presentation, calculations, EUR normalization, facts versioning citeturn29view1 | 4 stars; 4 commits; EUPL-1.2; early but regulator-backed citeturn29view0turn29view2 |
| [lsalmela/xbrl-filings-api](https://github.com/lsalmela/xbrl-filings-api) | Best public API wrapper for ESEF and UKSEF | EU, UK, Ukraine | filings.xbrl.org public API | ZIP, XHTML, xBRL-JSON | Medium: metadata retrieval, downloads, pandas and SQLite integration, but no deep canonical metric layer by itself citeturn15view1turn23view6 | 3 stars; 240 commits; MIT citeturn15view1 |
| [matthelmer/edinet-tools](https://github.com/matthelmer/edinet-tools) | Best Japan filing parser | Japan | EDINET | XBRL, PDF, HTML | Strong: typed fields, `raw_facts`, `text_blocks`, and standard-aware handling across J-GAAP / IFRS / US GAAP citeturn25view3turn24view4 | 47 stars; latest release Jun 12, 2026; MIT citeturn24view0 |
| [FinanceData/OpenDartReader](https://github.com/financedata/opendartreader) | Best convenient Korea wrapper | Korea | OpenDART | JSON, XML, downloaded HTML/XBRL attachments | Medium: easier access to official financial statements, XBRL XML files, sub-docs, attachments, and report-level querying; normalization mostly follows official API outputs citeturn23view4turn26view2 | 461 stars; MIT; pandas-oriented citeturn18view7turn21search0 |
| [josw123/dart-fss](https://github.com/josw123/dart-fss) | Best Korea statement extraction | Korea | OpenDART plus DART site scraping | XBRL, web disclosure pages, exported Excel | Medium to strong for Korean statements: company lookup, scraping, extracted financial statements, Excel export citeturn13view4turn25view0 | 372 stars; latest release May 22, 2026; MIT citeturn13view4 |
| [mwsurjith/niftyterminal](https://github.com/mwsurjith/niftyterminal) | Best India open-source fundamentals normalizer | India | NSE India APIs plus BSE-taxonomy-driven parsing | XBRL, legacy HTML | Medium: normalizes post-2018 XBRL and pre-2018 HTML into one schema for P&L, balance sheet, cash flow, and annual-report outputs citeturn22view0turn25view4 | Early-stage repo; latest release Mar 30, 2026; MIT citeturn22view0 |

### Supporting extraction, PDF, and retrieval layer

| Repository | Best use | Formats | Notes | Maturity snapshot |
|---|---|---|---|---|
| [release-art/ch-api](https://github.com/release-art/ch-api) | Modern async Companies House metadata client | API JSON | Strong for UK filing history, company profile, officers, PSC, charges; not a statement normalizer by itself citeturn16view0turn23view1 | 0 stars but clean modern client; MIT citeturn16view0 |
| [mrbrianevans/stream-read-xbrl](https://github.com/mrbrianevans/stream-read-xbrl) | UK Companies House XBRL-to-DataFrame conversion | Zipped XBRL | Converts Companies House XBRL archives into a 38-column DataFrame; forked revival with limited maintenance citeturn16view1 | 2 stars; MIT; “needs some work” per README citeturn16view1 |
| [ONSBigData/parsing_company_accounts](https://github.com/ONSBigData/parsing_company_accounts) | UK XBRL plus PDF account extraction research | XBRL, iXBRL, PDF | Good reference repo for mixed digital/PDF account extraction; explicitly under development and notebook-heavy citeturn16view2 | 52 stars; no releases; exploratory research repo citeturn16view2 |
| [manusimidt/py-xbrl](https://github.com/manusimidt/py-xbrl) | Lightweight general XBRL/iXBRL parser | XBRL, iXBRL | Good generic parser when Arelle is too heavy; less validation and less filing-program awareness than Arelle citeturn17view1 | 154 stars; latest release Mar 8, 2026; GPL-3.0 citeturn18view4 |
| [BrelLibrary/brel](https://github.com/BrelLibrary/brel) | Clean developer API for XBRL reports | XBRL | Elegant API for reading statements and cubes; less jurisdiction-specific ingestion than Arelle or EdgarTools citeturn17view2 | 44 stars; active in Mar 2026; Apache-2.0 citeturn18view5turn21search3 |
| [pymupdf/PyMuPDF](https://github.com/pymupdf/pymupdf) | Fast PDF extraction | PDF and more | Best low-level PDF control; strong for tables, layout, coordinates, and converting filings into Markdown/JSON via PyMuPDF4LLM citeturn13view7turn12search16 | ~10k stars; active Jul 2, 2026; AGPL-3.0 citeturn12search4 |
| [Unstructured-IO/unstructured](https://github.com/Unstructured-IO/unstructured) | Higher-level document chunking and preprocessing | PDF, HTML, Word, images, more | Strong for turning messy filings into structured chunks for LLMs; heavier dependency footprint than PyMuPDF citeturn13view6 | ~15k stars on org page; active Apr 2026; Apache-2.0-style OSS repo posture in GitHub/org view citeturn11search14turn13view6 |
| [run-llama/llama_index](https://github.com/run-llama/llama_index) | Agentic indexing and querying | Any parsed text/documents | Best if you want document agents, retrieval, and many integrations; use after parsing, not instead of parsing citeturn28view2 | 50.7k stars; latest release Jun 24, 2026; MIT citeturn28view2 |
| [deepset-ai/haystack](https://github.com/deepset-ai/haystack) | Transparent RAG and semantic search pipelines | Any parsed text/documents | Best if you want explicit retrieval/routing pipelines and production-friendly control over search and agents citeturn27view1 | 25.8k stars; latest release Jun 18, 2026; Apache-2.0 citeturn27view1 |

## Market-by-market findings

### United States

**[EdgarTools](https://github.com/dgunning/edgartools)** is the strongest U.S. choice because it spans all three layers you asked for: it fetches real SEC filings, it normalizes XBRL statements into comparable financial outputs, and it exposes textual sections for NLP. Its README explicitly shows standardized income statements, balance sheets, cash-flow statements, concept-history queries such as revenue, section extraction for MD&A and Risk Factors, full-text search, and LLM-ready text. It also states that SEC EDGAR has filings back to 1994 and that EdgarTools supports 20+ typed forms including 10-K, 10-Q, 8-K, 13F, Form 4, DEF 14A, S-1, N-CSR, N-PORT, and more. Language is Python; license is MIT. The repo is high-maturity by comparison to others in this space, with roughly 2k+ stars in GitHub search/topic surfaces and active issue/discussion traffic in 2026, although the exact last-commit timestamp was not cleanly surfaced in the retrieved snippet. Dependencies are not foregrounded in the README, but the package is designed around typed objects, pandas DataFrames, and optional MCP/RAG usage. Limitation: it is **U.S.-only**. citeturn31view0turn31view1turn20search0turn19search12turn20search6turn20search13

Example from the README: citeturn31view0turn31view1

```python
from edgar import Company

financials = Company("MSFT").get_financials()
financials.income_statement()   # revenue, net income, EPS

facts = Company("AAPL").get_facts()
facts.query().by_concept("Revenue").to_dataframe()
```

**[sec-edgar-downloader](https://github.com/jadchaar/sec-edgar-downloader)** is still an excellent low-friction ingest library when you want raw SEC filings on disk and you do not yet care about normalization. It supports downloading essentially all SEC form types, including 10-K, 10-Q, 8-K, 20-F, 40-F, DEF 14A, 13F-HR, and many others. Language is Python; license is MIT; maturity is solid at 710 stars with a February 2026 release. Limitation: it is a **fetcher, not a canonicalizer**; you will still need EdgarTools, Arelle, py-xbrl, or your own parser after download. citeturn13view1turn18view1

Example from the README: citeturn13view1

```python
from sec_edgar_downloader import Downloader

dl = Downloader("MyCompany", "me@example.com")
dl.get("10-K", "AAPL", limit=3)
```

**[sec-parser](https://github.com/alphanome-ai/sec-parser)** is the best **text-structure** companion for U.S. filings. It converts SEC filing HTML into a semantic tree of section titles, paragraphs, and tables. That makes it ideal for extracting MD&A, Risk Factors, notes-like narrative blocks, and table-aware chunks for downstream NLP. It is not a standardized financial metric library; pair it with EdgarTools or Arelle for that. Language is Python; license is MIT; maturity is healthy at 288 stars and recent visible GitHub activity in early July 2026. Dependencies in the README show an intended pairing with `sec-downloader` for acquisition. citeturn17view0turn18view3turn21search13

Example from the README: citeturn17view0

```python
from sec_downloader import Downloader

dl = Downloader("MyCompanyName", "email@example.com")
html = dl.get_filing_html(ticker="AAPL", form="10-Q")
# pass html into sec-parser to build a semantic tree
```

### Europe and the United Kingdom

For **EU listed issuers**, the cleanest open-source route today is **[ESMA’s `esef_toolkit`](https://github.com/European-Securities-Markets-Authority/esef_toolkit)**. It retrieves filing metadata, downloads issuer ZIPs, extracts facts and dimensions, extracts anchoring and presentation/calculation linkbases, and can normalize monetary facts to EUR and produce historical and latest-snapshot fact tables. That is unusually close to the standardized, analysis-ready layer you want. Its weaknesses are equally important: ESMA explicitly says the code currently relies on **`filings.xbrl.org` as an interim, best-efforts source**, is **not fully comprehensive**, and that the authoritative originals remain with each country’s OAM until ESAP becomes the central store. Language is Python; license is EUPL-1.2; maturity is still early with only 4 stars and 4 commits surfaced. citeturn29view1turn29view2turn23view7

Example from the README: citeturn29view1

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e .
esef-toolkit --country IE --year 2023 --download --out-name demo --table-name demo
```

**[lsalmela/xbrl-filings-api](https://github.com/lsalmela/xbrl-filings-api)** is the best wrapper around the **public `filings.xbrl.org` API**. It covers **ESEF, UKSEF, and the Ukraine Financial Reporting System**, provides parallel download of ZIP, XHTML, and xBRL-JSON, integrates with pandas and SQLite, and notes that the current repository’s reports start from **financial year 2020**. This is very useful when you want a cheap public index of listed-issuer annual reports in the EU and UK. Limitation: it is largely **metadata + download plumbing**, not a full normalization framework. Language is Python; license is MIT; maturity is low-star but reasonably substantial in commit count. citeturn23view5turn23view6turn15view1

Example from the README description: citeturn15view1

```python
# typical use pattern from the repo:
# query filings.xbrl.org, then download ZIP / XHTML / JSON and load into pandas or SQLite
```

For the **UK** more broadly, especially if you care about **Companies House** accounts rather than UKSEF listed-company annual reports, the best open-source pattern is a combination:

**[release-art/ch-api](https://github.com/release-art/ch-api)** gives you a modern async client for the Companies House public API, including company profile, filing history, officers, PSC, and charges. The official API itself is primarily **metadata-oriented** rather than “fully parsed financial statements” oriented, so this repo is best thought of as an ingestion and navigation helper. Language is Python; license is MIT; major dependencies called out in the README are `httpx` and `pydantic`. Limitation: it is not a statement parser. citeturn16view0turn23view1

Example from the README: citeturn16view0

```python
company = await client.get_company_profile("09370755")
filings = await client.get_company_filing_history("09370755")
```

**[mrbrianevans/stream-read-xbrl](https://github.com/mrbrianevans/stream-read-xbrl)** is useful specifically for converting **Companies House zipped XBRL** to a **38-column DataFrame**. That is attractive for large-scale historical ingestion, but the repo itself says it is a fork/revival and still “needs some work.” Language is Python; license is MIT; maturity is low. citeturn16view1

Example from the README summary: citeturn16view1

```python
# intended usage: point the package at Companies House zipped XBRL archives
# and convert them into a single DataFrame
```

**[ONSBigData/parsing_company_accounts](https://github.com/ONSBigData/parsing_company_accounts)** is more of a research reference than a production package, but it is valuable because it explicitly tackles both **XBRL/iXBRL** and **PDF/image-scan** account records from Companies House. It returns a flattened SQL-friendly representation with extracted elements, units, dates, accounting standards, and company numbers, and also includes OCR/PDF experiments. Its own README says it is **currently under development**, so I would not use it as the sole production parser, but it is a strong source of ideas and code for difficult UK account extraction problems. citeturn16view2

### Japan

**[matthelmer/edinet-tools](https://github.com/matthelmer/edinet-tools)** is the best Japan-specific repo I found. It is built directly on **Japan’s EDINET disclosure system**, which the repo correctly describes as the official source for securities reports, shareholding notices, tender offers, and other regulatory filings from listed Japanese companies. The repo’s design is unusually analyst-friendly: it has an API client for listings and downloads, typed parsers for all EDINET document types, and a “full capture” layer preserving `raw_fields`, `unmapped_fields`, `text_blocks`, and `raw_facts`. It explicitly supports document fetching in **XBRL, PDF, and HTML**. Its metric-standardization approach is more sophisticated than most country wrappers: it selects financial figures by accounting standard and avoids silently mixing consolidated and parent-only data. Language is Python; license is MIT; documented lightweight dependencies are `pandas`, `python-dateutil`, `chardet`, and `python-dotenv`. The repo says it parses **42 EDINET document types** and has **830+ tests**. citeturn25view3turn24view4turn24view0turn23view2

Example from the README: citeturn25view3turn24view4

```python
import edinet_tools

toyota = edinet_tools.entity("7203")
docs = toyota.documents(days=30)
report = docs[0].parse()
```

A subtle but important advantage is that **EDINET taxonomy materials are officially maintained across many yearly vintages**, and the EDINET site exposes API specifications and taxonomy materials through 2026 and earlier, which makes Japan one of the better jurisdictions for building a reproducible historical XBRL pipeline. Historical filing availability by exact form should still be verified per use case, but the taxonomy-history depth itself is clear. citeturn23view2

### Korea

**[FinanceData/OpenDartReader](https://github.com/financedata/opendartreader)** is the easiest Korea entry point. It wraps the official OpenDART API and exposes company lookup, filing listing, financial statements, original XBRL file download, report text lookup, sub-doc retrieval, original-document download, and attachment download. That lines up very well with your requirement to query historical reports and extract textual sections. Official OpenDART developer pages confirm that the API provides major accounts, full financial statements, major financial indicators, original XBRL files, and notes-related downloads for listed corporations and relevant unlisted IFRS filers. Language is Python; license is MIT; the repo is fairly mature at 461 stars. Dependencies are not highlighted in the surfaced README excerpt, but the repo is pandas-oriented and packaged for CLI use. Limitation: the normalization layer follows the official API shape more than a cross-country canonical schema. citeturn23view3turn23view4turn26view2turn18view7

Example from the README: citeturn26view2

```bash
dart finstate "삼성전자" 2023
dart finstate-xml 20220308000798
dart report "삼성전자" "배당" 2023
dart document 20220816001711
```

**[josw123/dart-fss](https://github.com/josw123/dart-fss)** is stronger when you want **heavier extraction behavior** rather than a simple wrapper. It uses OpenDART and DART-site data for electronic-disclosure lookup and financial-statement extraction, supports searching the company list, and can extract annual consolidated statements from 2012 onward in the example. It can also save extracted statements to Excel. Its dependencies, as declared in `pyproject.toml`, include `xmltodict`, `requests`, `arelle-release`, `numpy`, `pandas`, `tqdm`, `yaspin`, `fake-useragent`, `beautifulsoup4`, `appdirs`, and `lxml`, which reflects a more hands-on parsing/scraping approach. Language is Python; license is MIT; maturity is good at 372 stars and a May 2026 release. Limitation: compared with OpenDartReader, it is heavier and more scraper-like. citeturn13view4turn25view0

Example from the README: citeturn13view4

```python
import dart_fss as dart

dart.set_api_key(api_key="YOUR_KEY")
corp_list = dart.get_corp_list()
samsung = corp_list.find_by_corp_name("삼성전자", exactly=True)[0]
fs = samsung.extract_fs(bgn_de="20120101")
```

### India

India is the hardest target in this set if your standard is “free, well-maintained, open-source, broadly usable for real statutory filings.” The strongest practical library I found is **[mwsurjith/niftyterminal](https://github.com/mwsurjith/niftyterminal)**. It is not an MCA V3 document-harvester; instead, it works from **NSE India** APIs and explicitly normalizes **post-2018 XBRL** and **pre-2018 legacy HTML** into consistent JSON objects. It exposes quarterly and annual financials, annual reports, balance sheets, and cash-flow statements, and specifically says its parsers support both regular and banking/IndAS taxonomies. That makes it the best India repository here for **normalized fundamentals**, not for full regulator-grade primary-document retrieval. Language is Python; license is MIT; key dependencies called out in the README include `httpx`, `asyncio`, and optional CLI packages `click` and `rich`. Maturity is still early, but the project is recent and moving. citeturn22view0turn25view4

Example from the README: citeturn22view0turn25view4

```python
from niftyterminal import get_stock_financials, get_stock_annual_report

data = await get_stock_financials("TCS", consolidated=True, period="Quarterly")
report = await get_stock_annual_report("INFY")
```

**[BennyThadikaran/BseIndiaApi](https://github.com/BennyThadikaran/BseIndiaApi)** is a useful secondary library for **BSE announcements and corporate actions**. It can fetch scrip codes, actions, quotes, and announcements, which is valuable for monitoring results releases and event filings, but it is not a rich financial-statement parser. Language is Python; license is GPL-3.0; maturity is decent at 75 stars with a May 2026 release. citeturn22view1

Example from the README: citeturn22view1

```python
from bse import BSE

with BSE(download_folder="./") as bse:
    scrip = bse.getScripCode("tcs")
    data = bse.actions(scripcode=scrip)
```

The important caveat is this: I did **not** find a comparably strong open-source repo for **broad MCA V3 public-document retrieval and parsing**. The official MCA ecosystem is real and active, but the open-source layer around it is far thinner than in the U.S., Japan, or Korea. That conclusion is an inference from the reviewed repos and the official MCA ecosystem references, not a claim that such tooling is impossible. citeturn6search7turn6search1turn22view0turn22view1

## Cross-market parsing, normalization, and NLP layer

**[Arelle/Arelle](https://github.com/Arelle/Arelle)** should be your baseline XBRL/iXBRL engine if you need one parser spanning jurisdictions. It supports XBRL 2.1, Inline XBRL 1.1, xBRL-JSON, xBRL-CSV, and filing-rule validation for the SEC, ESEF, HMRC, and other programs. This makes it the best “universal parser + validator,” but not a ready-made canonical metrics layer. In other words: use Arelle to get **accurate facts and taxonomy relationships**, then build your own mapping tables or plug it into country-specific normalizers. citeturn30view1turn18view2

Example from Arelle’s viewer tooling: citeturn30view2

```bash
python3 Arelle/arelleCmdLine.py \
  --plugins=<path to iXBRLViewerPlugin> \
  -f ixbrl-report.html \
  --save-viewer ixbrl-report-viewer.html
```

**[manusimidt/py-xbrl](https://github.com/manusimidt/py-xbrl)** is a good lighter-weight alternative when you want a general-purpose Python parser without the heft of Arelle. It parses both XBRL and iXBRL and automatically downloads referenced schemas and linkbases. It is best when you want to build your own custom canonicalization logic in Python. Language is Python; license is GPL-3.0; maturity is respectable with 154 stars and a March 2026 release. Limitation: less filing-program awareness and less ecosystem depth than Arelle. citeturn17view1turn18view4

**[BrelLibrary/brel](https://github.com/BrelLibrary/brel)** is the cleanest developer-facing API among the generic XBRL libraries I reviewed. It is expressly designed for reading and analyzing financial reports, including balance sheets, income statements, and cash-flow statements, and it models XBRL’s cube-like structure in a more elegant way than many low-level parsers. The tradeoff is that Brel is more a parsing/representation layer than an ingestion framework. Language is Python; license is Apache-2.0; its visible maturity is moderate rather than massive. citeturn17view2turn18view5

For **PDF- and document-heavy markets**, **[pymupdf/PyMuPDF](https://github.com/pymupdf/pymupdf)** is the best low-level choice. It provides high-performance extraction with fine-grained control over text positions, tables, rendering, and conversion, and it is complemented by **PyMuPDF4LLM** for Markdown/JSON output suited to RAG and embeddings. In contrast, **[Unstructured-IO/unstructured](https://github.com/Unstructured-IO/unstructured)** is the better high-level framework when you want document partitioning, chunking, and generalized pre-processing across PDFs, HTML, Word files, and images. In practice, PyMuPDF is what I would pick when I care about **fidelity and control**; Unstructured when I care about **pipeline convenience and many formats**. citeturn13view7turn12search16turn13view6

Example from the repos’ documented patterns: citeturn12search16turn13view6

```python
import pymupdf4llm
# turn PDFs into Markdown / JSON for retrieval pipelines

# or use unstructured to partition PDFs / HTML into structured chunks
```

For **semantic search and agent orchestration**, **[run-llama/llama_index](https://github.com/run-llama/llama_index)** and **[deepset-ai/haystack](https://github.com/deepset-ai/haystack)** are the best open-source layers to sit on top of parsed filings. LlamaIndex is stronger if your end state is **document agents** and broad integration coverage; Haystack is stronger if you want **explicit retrieval/routing pipelines** with a production-RAG mindset. Neither replaces filing-specific ingestion or financial normalization; both depend on it. LlamaIndex is MIT-licensed and extremely mature at 50.7k stars with a June 2026 release; Haystack is Apache-2.0 and also very mature at 25.8k stars with a June 2026 release. citeturn28view2turn27view1

Example snippets from the READMEs: citeturn27view0turn27view1

```python
# LlamaIndex
from llama_index.core import VectorStoreIndex, SimpleDirectoryReader
docs = SimpleDirectoryReader("YOUR_DATA_DIRECTORY").load_data()
index = VectorStoreIndex.from_documents(docs)
```

```python
# Haystack
# install: pip install haystack-ai
# then build a retrieval pipeline over your parsed filing chunks
```

## Ranked recommendations

If your goal is **the best multi-country coverage with the least reinvention**, the winning architecture is **Arelle + jurisdiction-specific fetchers**. No single open-source repository I reviewed gives first-class ingestion, normalization, and text extraction across **US, EU, UK, Japan, Korea, and India** simultaneously, so the practical answer is a composable stack: EdgarTools for SEC, ESMA ESEF Toolkit or `xbrl-filings-api` for ESEF/UKSEF, `ch-api` plus Companies House XBRL parsers for UK company accounts, `edinet-tools` for Japan, OpenDartReader or `dart-fss` for Korea, and `niftyterminal` for India. That is an inference from the coverage boundaries in the reviewed repos. citeturn31view0turn29view1turn15view1turn16view0turn16view1turn25view3turn23view4turn25view4

If you want the **best XBRL parser**, choose **Arelle**. It has the broadest standard support, the strongest validation posture, and explicit filing-program coverage spanning SEC, ESEF, and HMRC workflows. If you want a lighter Python library instead, choose **py-xbrl** or **Brel**, but they are narrower. citeturn30view1turn17view1turn17view2

If you want the **best PDF extraction stack**, choose **PyMuPDF** first and add **Unstructured** only where you benefit from higher-level partitioning and chunking. PyMuPDF provides the stronger extraction substrate; Unstructured provides the more turnkey LLM-preprocessing layer. citeturn13view7turn12search16turn13view6

If you want the **best standardized financial-metric layer**, the winners are **EdgarTools** for the U.S., **ESMA’s `esef_toolkit`** for EU-listed ESEF flows, **`edinet-tools`** for Japan, **OpenDartReader / `dart-fss`** for Korea, and **`niftyterminal`** for India. Among these, **EdgarTools** is the most polished and ready for agentic research out of the box. citeturn31view1turn29view1turn25view3turn23view4turn25view4

If you want the **best text-section extraction for NLP**, the U.S. answer is **sec-parser** plus EdgarTools; the EU/UK answer is **Arelle / ESEF Toolkit + XHTML downloads**; Japan’s best answer is **`edinet-tools`** because it preserves `text_blocks`; Korea’s is **OpenDartReader** because it can target report text and attachments; and for India you will need a heavier fallback to PDF/HTML extraction because the open-source filings layer is thinner. citeturn17view0turn31view1turn29view1turn25view3turn26view2turn25view4

## Important gaps and caveats

The biggest practical gap is **India statutory-filings automation**. The reviewed open-source repos are much better at **exchange-hosted annual/quarterly financial outputs** than at **broad MCA V3 filing retrieval and parsing**. If India is central to your workflow, you should expect to build more of the ingestion layer yourself or rely on non-open-source services for statutory-document scale. That is the weakest link in the otherwise workable cross-country stack. citeturn22view0turn22view1turn6search7turn6search1

The second major caveat is that **EU coverage through `filings.xbrl.org` is explicitly interim and best-efforts**. For serious work, you should treat it as a discovery and convenience layer, then fall back to national OAMs for authoritative originals where needed. This matters if you are building an investment workflow that must be reproducible under legal or audit scrutiny. citeturn29view1turn23view5turn23view6turn23view7

The third caveat is that **cross-country standardization is not “free” even in XBRL**. Arelle, py-xbrl, and Brel can parse facts correctly, but they do not automatically solve concept harmonization across **US GAAP, IFRS, J-GAAP, Korean taxonomies, and Indian exchange taxonomies**. Repositories like EdgarTools, `esef_toolkit`, `edinet-tools`, and `niftyterminal` are valuable precisely because they each add some jurisdiction-specific normalization on top of raw parsing. citeturn30view1turn17view1turn17view2turn31view1turn29view1turn25view3turn25view4

The practical conclusion is straightforward: if you want an **agentic value-investing research system today**, do **not** look for one magical library. Build on **official sources first**, use **jurisdiction-specific ingestion repos** where they are strong, standardize with **Arelle plus country-aware mappings**, and push everything into a **retrieval layer** such as Haystack or LlamaIndex only after your filing data has been parsed and normalized. That stack is rigorous, open-source, and actually workable. citeturn23view0turn23view1turn23view2turn23view4turn31view0turn29view1turn25view3turn27view1turn28view2