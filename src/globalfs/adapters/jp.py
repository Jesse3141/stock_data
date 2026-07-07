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
    if isinstance(v, float) and math.isnan(v):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return float(str(v).strip())
    except ValueError:
        return None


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

    def list_filings(self, period_range):
        """Discover HY + FY securities reports (有価証券報告書 / 半期報告書) for the
        universe over the year range via edinet-tools document listing. Skip
        quarterly securities reports (四半期報告書) entirely per spec.
        STUB here — Task 12c REPLACES this with the full implementation."""
        raise NotImplementedError("implemented in Task 12c")

    def fetch(self, filing_ref):
        """Download one EDINET document's XBRL and extract raw_facts via
        edinet-tools. Cache the raw zip under raw_dir('jp'). Respect
        _JP_REQUEST_SPACING_S between calls. Returns (raw_facts, meta).
        STUB here — Task 12c REPLACES this with the full implementation."""
        raise NotImplementedError("implemented in Task 12c")

    def extract_facts(self, payload) -> pd.DataFrame:
        raw_facts, meta = payload
        return raw_facts_to_facts(raw_facts, **meta)
