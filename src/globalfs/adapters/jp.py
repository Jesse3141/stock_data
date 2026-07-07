"""Japan adapter over edinet-tools (alpha — pinned).

edinet-tools yields typed metrics plus a full `raw_facts` XBRL bag; we use
raw_facts for complete BS/IS/CF. Facts are already `decimals`-scaled by the lib
(verify — see live test). Own-period only: keep facts whose context matches the
report's own period; drop comparative prior-year contexts. v1 emits HY/FY only.
Taxonomy: jppfs (J-GAAP) vs jpigp (IFRS), chosen by declared standard.
"""
from __future__ import annotations

import math
import time

import pandas as pd

from src.globalfs.adapters.base import Adapter
from src.globalfs.schema import coerce_fact_frame, empty_fact_frame, validate_fact_frame

_JP_REQUEST_SPACING_S = 4.0  # 3-5 s spacing per spec


def _value(v) -> float | None:
    """Parse a raw fact value (edinet-tools Fact.value is str | float) to
    float, or None if missing/unparseable.

    None and NaN must both be treated as missing: float(None) raises TypeError
    (one nil-valued XBRL fact — routine in EDINET filings — would abort the
    whole filing's extraction), and NaN leaks past validate_fact_frame (which
    only rejects ALL-null value columns) into parquet. Mirrors KR's _won().
    """
    if v is None:
        return None
    if isinstance(v, float) and (math.isnan(v) or math.isinf(v)):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    try:
        parsed = float(str(v).strip())
    except ValueError:
        return None
    if math.isnan(parsed) or math.isinf(parsed):
        return None
    return parsed


def select_taxonomy(accounting_standard: str) -> str:
    return "jpigp" if accounting_standard == "IFRS" else "jppfs"


def raw_facts_to_facts(raw_facts, *, entity_id, entity_name, fiscal_year,
                       period_type, accounting_standard, consolidated,
                       filing_date, source_filing_id, is_amendment,
                       own_period_start, own_period_end) -> pd.DataFrame:
    """raw_facts (list of dicts) -> FactFrame, own-period contexts only.

    Own-period rule: a BS fact is own-period iff context_end == own_period_end;
    an IS/CF fact iff context_start == own_period_start AND context_end ==
    own_period_end. Everything else (comparatives) is dropped.
    """
    recs = []
    for f in raw_facts:
        stmt = f.get("stmt")
        if stmt not in {"BS", "IS", "CF"}:
            continue
        concept = f.get("concept")
        if concept is None:
            continue  # M1: no concept -> skip fact, don't abort extraction
        value = _value(f.get("value"))
        if value is None:
            continue  # I1: nil/NaN/unparseable value -> drop fact, continue
        cs, ce = f.get("context_start"), f.get("context_end")
        if stmt == "BS":
            if ce != own_period_end:
                continue
            ps = None
        else:
            if cs != own_period_start or ce != own_period_end:
                continue
            ps = own_period_start
        recs.append({
            "market": "jp", "entity_id": entity_id, "entity_name": entity_name,
            "fiscal_year": fiscal_year, "period_type": period_type,
            "period_start": ps, "period_end": own_period_end, "stmt": stmt,
            "concept": concept, "value": value,
            "currency": f.get("unit", "JPY"), "consolidated": consolidated,
            "accounting_standard": accounting_standard, "filing_date": filing_date,
            "is_amendment": is_amendment, "mapped_via_anchor": False,
            "source_filing_id": source_filing_id,
        })
    if not recs:
        # All facts were comparatives (or non-BS/IS/CF): pd.DataFrame([]) has no
        # columns and validate_fact_frame would crash. Return the full-schema
        # empty frame instead (schema contract; mirrors the KR adapter).
        return empty_fact_frame()
    facts = coerce_fact_frame(pd.DataFrame(recs))
    validate_fact_frame(facts)
    return facts


class JPAdapter(Adapter):
    market = "jp"

    def __init__(self, api_key: str):
        import edinet_tools  # noqa: F401
        self.api_key = api_key

    # EDINET docTypeCode: 120 = annual securities report (有価証券報告書),
    # 160 = semiannual report (半期報告書). Quarterly (140/150) SKIPPED per spec.
    _DOC_TYPES = {"120": "FY", "160": "HY"}

    def list_filings(self, period_range, universe: str | None = None):
        """Yield (doc_id, edinet_code, period_type, period_end) for FY + HY
        filings of universe jp entities.

        EDINET's document index is per-DATE (documents.json?date=...&type=2):
        iterate every day in the range, cache each day's index JSON under
        raw_dir('jp')/index/<date>.json so re-runs are free, filter to
        docTypeCode in _DOC_TYPES and edinetCode in the universe. NOTE:
        edinet-tools wraps this endpoint — pin the exact method against the
        pinned version at implementation time (candidates: client.get_document_list
        / edinet_tools.fetch_documents); the day-index shape below
        (docID/edinetCode/docTypeCode/periodEnd) is the official EDINET v2 API
        response and is stable regardless of wrapper.
        """
        import datetime as dt
        import json
        from src.globalfs import registry
        from src.globalfs.storage import raw_dir

        reg = (registry.load_universe_file(universe) if universe
               else registry.load_registry())
        jp = reg[reg["market"] == "jp"]
        codes = set(jp["local_id"])
        self._names = dict(zip(jp["local_id"], jp["name"]))

        start, end = period_range
        day = dt.date(start, 1, 1)
        last = dt.date(end, 12, 31)
        index_dir = raw_dir("jp") / "index"
        index_dir.mkdir(parents=True, exist_ok=True)
        while day <= last:
            cache = index_dir / f"{day.isoformat()}.json"
            if cache.exists():
                docs = json.loads(cache.read_text())
            else:
                docs = self._fetch_day_index(day)   # respects request spacing
                cache.write_text(json.dumps(docs, ensure_ascii=False))
            for doc in docs:
                if (doc.get("docTypeCode") in self._DOC_TYPES
                        and doc.get("edinetCode") in codes):
                    yield (doc["docID"], doc["edinetCode"],
                           self._DOC_TYPES[doc["docTypeCode"]],
                           doc.get("periodEnd"))
            day += dt.timedelta(days=1)

    def _fetch_day_index(self, day):
        """One documents.json call for `day` via edinet-tools (type=2 = with
        metadata). Sleeps _JP_REQUEST_SPACING_S before the request."""
        time.sleep(_JP_REQUEST_SPACING_S)
        import edinet_tools
        # PIN-TIME TODO: exact wrapper call for the pinned version, e.g.
        #   client = edinet_tools.EdinetClient(api_key=self.api_key)
        #   return client.list_documents(date=day)  # -> list[dict]
        raise NotImplementedError("pin edinet-tools day-index call here")

    def fetch(self, filing_ref):
        """Download one document's XBRL, extract raw_facts -> (raw_facts, meta).

        Steps (edinet-tools; pin exact calls):
          1. time.sleep(_JP_REQUEST_SPACING_S); download doc_id's XBRL zip,
             cache at raw_dir('jp')/<doc_id>.zip (skip download if cached).
          2. raw = edinet_tools raw_facts for the doc (concept, value,
             context_start, context_end, unit + statement role).
          3. accounting_standard from the filing's DEI accountingStandards
             element ('Japan GAAP' -> 'J-GAAP', 'IFRS' -> 'IFRS',
             'US GAAP' -> 'US-GAAP').
          4. own period: period_end from the index row; for FY,
             own_period_start = periods.full_year_span(period_end)[0]; for HY,
             own_period_start = fiscal-year start (HY is cumulative from FY
             start per the interim policy) = full_year_span(fy_end)[0] where
             fy_end = period_end + 6 months.
          5. fiscal_year = schema.fiscal_year_for(*periods.full_year_span(fy_end))
             — the FULL span, so HY inherits the parent FY's fiscal_year.
        """
        from src.globalfs.schema import fiscal_year_for
        from src.globalfs import periods
        import datetime as dt

        doc_id, edinet_code, period_type, period_end = filing_ref
        raw_facts, dei = self._download_and_parse(doc_id)  # pin-time TODO

        if period_type == "FY":
            fy_end = period_end
        else:  # HY: fiscal year ends 6 months after the interim period end
            import calendar
            e = dt.date.fromisoformat(period_end)
            m0 = e.month - 1 + 6
            y2, m2 = e.year + m0 // 12, m0 % 12 + 1
            # SNAP TO MONTH-END. Period ends are month-ends; naive
            # day-preserving +6 months turns 2023-09-30 into 2024-03-30,
            # full_year_span then yields fy_start 2023-03-31 instead of
            # 2023-04-01, and the own-period EXACT-match filter would drop
            # every JP HY IS/CF fact.
            last2 = calendar.monthrange(y2, m2)[1]
            d2 = last2 if e.day == calendar.monthrange(e.year, e.month)[1] \
                else min(e.day, last2)
            fy_end = dt.date(y2, m2, d2).isoformat()
        fy_start, _ = periods.full_year_span(fy_end)

        std_raw = str(dei.get("accountingStandards", "Japan GAAP"))
        standard = ("IFRS" if "IFRS" in std_raw
                    else "US-GAAP" if "US" in std_raw else "J-GAAP")
        meta = dict(
            entity_id=edinet_code,
            entity_name=getattr(self, "_names", {}).get(edinet_code, edinet_code),
            fiscal_year=fiscal_year_for(fy_start, fy_end),
            period_type=period_type, accounting_standard=standard,
            consolidated=True,  # raw_facts consolidated contexts; parent-only
                                # filers surface via dei WhetherConsolidated...
            filing_date=str(dei.get("submitDateTime", ""))[:10],
            source_filing_id=f"jp:{doc_id}", is_amendment=False,
            own_period_start=fy_start, own_period_end=period_end,
        )
        return raw_facts, meta

    def _download_and_parse(self, doc_id):
        """Download + parse one filing via edinet-tools. Cache the zip under
        raw_dir('jp'). Returns (raw_facts:list[dict], dei:dict). PIN-TIME TODO:
        exact edinet-tools calls for the pinned version; validated by the
        Task 9c live smoke test."""
        raise NotImplementedError("pin edinet-tools download/parse calls here")

    def extract_facts(self, payload) -> pd.DataFrame:
        raw_facts, meta = payload
        return raw_facts_to_facts(raw_facts, **meta)
