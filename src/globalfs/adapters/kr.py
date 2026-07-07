"""Korea adapter over OpenDartReader (DART fnlttSinglAcntAll).

extract_facts emits OWN-PERIOD facts only (thstrm = current period; comparative
frmtrm/bfefrmtrm columns are ignored). Interim IS/CF rows are cumulative from
FY start (DART reprt_code semantics). Consolidated vs separate via CFS/OFS.

Mapping key is `account_id` (IFRS taxonomy code). When account_id is
'-표준계정과목아님-' (non-standard), we fall back to a namespaced Korean label
'krname:<account_nm>' so a fallback mapping row can still catch high-frequency
names; the coverage report breaks out "unmapped because non-standard account_id".
"""
from __future__ import annotations

import math
import time

import pandas as pd

from src.globalfs.adapters.base import Adapter
from src.globalfs.schema import coerce_fact_frame, empty_fact_frame, validate_fact_frame
from src.globalfs.state import BudgetExhausted, IngestState

# DART report codes. Q2 half-year uses the HY(반기) code 11012; no separate Q2.
REPRT_CODE = {"FY": "11011", "HY": "11012", "Q1": "11013", "Q3": "11014"}

# DART sj_div (statement division) -> our stmt. CIS (comprehensive income) is
# CONDITIONALLY mapped to IS: only when the payload has no plain-IS rows at all
# (some K-IFRS filers report income solely via CIS). When an IS exists, CIS
# rows are dropped entirely — enforced in finstate_rows_to_facts.
_SJ_TO_STMT = {"BS": "BS", "IS": "IS", "CIS": "IS", "CF": "CF"}

_NONSTANDARD = "-표준계정과목아님-"
_KR_REQUEST_SPACING_S = 0.0  # DART is quota-limited, not spacing-limited


def _won(amount: str | float | None) -> float | None:
    """Parse a DART amount ('1,234,000' raw won, may be '', '-') to float.

    NaN (rows arriving via DataFrame.to_dict('records') carry float NaN for
    missing amounts) is treated as missing — NaN != anything, so a plain
    membership check would let it through and emit a NaN fact.
    """
    if isinstance(amount, float) and math.isnan(amount):
        return None
    if amount in (None, "", "-"):
        return None
    if isinstance(amount, (int, float)):
        return float(amount)
    return float(str(amount).replace(",", "").strip())


def finstate_rows_to_facts(rows, *, corp_code, entity_name, fiscal_year,
                           period_type, consolidated, filing_date,
                           source_filing_id, is_amendment,
                           period_start, period_end) -> pd.DataFrame:
    """Turn fnlttSinglAcntAll rows (own-period) into a FactFrame.

    `rows` is a list of dicts (or DataFrame records) from OpenDartReader; only
    thstrm_amount (current period) is read. BS rows carry null period_start.
    CIS policy: CIS rows are used (as IS) only when the payload contains no
    plain-IS rows; otherwise they are dropped.
    """
    rows = list(rows)
    # Count only PARSEABLE IS rows: an IS section whose amounts are all blank
    # must not suppress the CIS fallback (the income data would be lost).
    has_is = any(
        r.get("sj_div") == "IS" and _won(r.get("thstrm_amount")) is not None
        for r in rows
    )
    recs = []
    for r in rows:
        if r.get("sj_div") == "CIS" and has_is:
            continue  # a real IS exists -> ignore comprehensive-income lines
        stmt = _SJ_TO_STMT.get(r.get("sj_div"))
        if stmt is None:
            continue
        value = _won(r.get("thstrm_amount"))
        if value is None:
            continue
        acct = r.get("account_id")
        concept = f"krname:{r.get('account_nm')}" if acct == _NONSTANDARD else acct
        recs.append({
            "market": "kr", "entity_id": corp_code, "entity_name": entity_name,
            "fiscal_year": fiscal_year, "period_type": period_type,
            "period_start": None if stmt == "BS" else period_start,
            "period_end": period_end, "stmt": stmt, "concept": concept,
            "value": value, "currency": r.get("currency", "KRW"),
            "consolidated": consolidated, "accounting_standard": "K-IFRS",
            "filing_date": filing_date, "is_amendment": is_amendment,
            "mapped_via_anchor": False, "source_filing_id": source_filing_id,
        })
    if not recs:
        # Legitimate thin/blank payload: return the empty schema frame rather
        # than raising (validate would reject a column-less empty DataFrame,
        # and a deterministic raise would quarantine the filing after retries).
        return empty_fact_frame()
    facts = coerce_fact_frame(pd.DataFrame(recs))
    validate_fact_frame(facts)
    return facts


class KRAdapter(Adapter):
    market = "kr"

    def __init__(self, api_key: str, state: IngestState | None = None,
                 daily_budget: int = 18000, dart=None):
        # `dart` is a DI seam for unit tests (budget-exhaustion paths need a
        # KRAdapter without network or the OpenDartReader import). The import
        # stays lazy so fixture-driven tests never require the package.
        if dart is None:
            import OpenDartReader
            dart = OpenDartReader(api_key)
        self.dart = dart
        # SINGLE shared state instance. The CLI constructs IngestState (with
        # the daily budget) and passes it in, so budget consumption and
        # outcome records persist through the SAME save() call. If the adapter
        # created its own second instance, the adapter's budget counter would
        # never be saved: the CLI's save() would write a stale budget, a
        # same-day resume would restart the quota from zero, and post-quota
        # errors would be recorded as 'failed' — burning retries toward
        # quarantine for filings that were never actually attempted.
        self.state = state or IngestState("kr", daily_budget=daily_budget)

    def list_filings(self, period_range):
        """Yield (corp_code, year, period_type, consolidated) request keys for
        the universe × years × {FY,HY,Q1,Q3} × {CFS,OFS}.
        STUB here — Task 12c REPLACES this method with the registry-driven
        implementation (complete code in Task 12c Step 3)."""
        raise NotImplementedError("implemented in Task 12c")

    def fetch(self, filing_ref):
        """Call finstate_all for one (corp, year, period, basis).

        OpenDartReader signature (finstate_all):
            dart.finstate_all(corp, bsns_year, reprt_code=?, fs_div='CFS'|'OFS')
        where `corp` is corp_code or ticker, bsns_year is e.g. '2023',
        reprt_code from REPRT_CODE, fs_div selects consolidated(CFS)/separate(OFS).
        Returns a DataFrame; empty/None => DART status 013 (not filed) => 'empty'
        outcome (terminal). Respect self.state.consume_budget() before calling.
        """
        corp_code, year, period_type, consolidated = filing_ref
        if not self.state.consume_budget():
            # Task 7 contract: MUST be BudgetExhausted, not a generic error —
            # the ingest loop catches it specifically to stop cleanly; a plain
            # RuntimeError would fall to the generic failure handler, record
            # 'failed', and quarantine the unprocessed tail within three
            # budget-limited days.
            raise BudgetExhausted("daily DART budget exhausted; resume tomorrow")
        fs_div = "CFS" if consolidated else "OFS"
        if _KR_REQUEST_SPACING_S:
            time.sleep(_KR_REQUEST_SPACING_S)
        df = self.dart.finstate_all(
            corp_code, str(year), reprt_code=REPRT_CODE[period_type], fs_div=fs_div
        )
        return df  # None/empty handled by caller -> record 'empty'

    def extract_facts(self, payload) -> pd.DataFrame:
        """payload = (rows_df, meta_dict). meta carries corp_code, name, year,
        period_type, consolidated, filing_date, source_filing_id, is_amendment,
        period_start, period_end. CIS policy is enforced inside
        finstate_rows_to_facts: CIS rows become IS only when no IS rows exist."""
        rows_df, meta = payload
        rows = rows_df.to_dict("records") if hasattr(rows_df, "to_dict") else rows_df
        return finstate_rows_to_facts(rows, **meta)
