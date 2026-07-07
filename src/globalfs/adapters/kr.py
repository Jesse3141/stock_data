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

    def list_filings(self, period_range, universe: str | None = None):
        """Yield (corp_code, year, period_type, consolidated) request keys:
        universe kr entities x years x {FY,HY,Q1,Q3} x {CFS(True),OFS(False)}.
        Korea emits Q1/Q3 (cumulative quarterlies) + HY + FY per spec."""
        from src.globalfs import registry
        start, end = period_range
        reg = (registry.load_universe_file(universe) if universe
               else registry.load_registry())
        kr = reg[reg["market"] == "kr"]
        self._names = dict(zip(kr["local_id"], kr["name"]))  # for fetch meta
        for corp_code in kr["local_id"]:
            for year in range(start, end + 1):
                for period_type in ("FY", "HY", "Q1", "Q3"):
                    for consolidated in (True, False):
                        yield (corp_code, year, period_type, consolidated)

    def fetch(self, filing_ref):
        """One finstate_all call -> (rows_df, meta) payload, or None if the
        company did not file that period/basis (DART status 013 -> 'empty').

        OpenDartReader call:
            dart.finstate_all(corp, bsns_year, reprt_code=?, fs_div='CFS'|'OFS')
        reprt_code: FY=11011, HY=11012, Q1=11013, Q3=11014 (REPRT_CODE).
        Raises BudgetExhausted (never a per-filing failure) when the daily
        quota is spent — the CLI stops cleanly and resumes tomorrow.
        """
        from src.globalfs.schema import fiscal_year_for
        from src.globalfs.state import BudgetExhausted
        from src.globalfs import periods

        corp_code, year, period_type, consolidated = filing_ref
        if not self.state.consume_budget():
            raise BudgetExhausted(f"kr daily budget spent at {corp_code}:{year}")
        fs_div = "CFS" if consolidated else "OFS"
        df = self.dart.finstate_all(
            corp_code, str(year), reprt_code=REPRT_CODE[period_type], fs_div=fs_div
        )
        if df is None or len(df) == 0:
            return None  # orchestrator records 'empty' (terminal)

        ps, pe = periods.kr_period_bounds(year, period_type)
        # Prefer the payload's actual dates when parseable: thstrm_dt looks
        # like '2023.01.01 ~ 2023.12.31' (duration) or '2023.12.31' (instant).
        dt_raw = str(df.iloc[0].get("thstrm_dt", "") or "")
        if "~" in dt_raw:
            a, b = [s.strip().replace(".", "-") for s in dt_raw.split("~")]
            if len(a) == 10 and len(b) == 10:
                ps, pe = a, b

        rcept = str(df.iloc[0].get("rcept_no", "") or "")
        filing_date = (f"{rcept[0:4]}-{rcept[4:6]}-{rcept[6:8]}"
                       if len(rcept) >= 8 else f"{year + 1}-03-31")
        fy_full_start, fy_full_end = periods.kr_period_bounds(year, "FY")
        meta = dict(
            corp_code=corp_code,
            entity_name=getattr(self, "_names", {}).get(corp_code, corp_code),
            # normative fiscal_year from the FULL fiscal-year span; interim
            # rows inherit it (schema.fiscal_year_for contract).
            fiscal_year=fiscal_year_for(fy_full_start, fy_full_end),
            period_type=period_type, consolidated=consolidated,
            filing_date=filing_date, source_filing_id=f"kr:{rcept or corp_code}",
            is_amendment=False,  # DART re-issues under a new rcept_no; latest wins
            period_start=ps, period_end=pe,
        )
        return df, meta

    def extract_facts(self, payload) -> pd.DataFrame:
        """payload = (rows_df, meta_dict). meta carries corp_code, name, year,
        period_type, consolidated, filing_date, source_filing_id, is_amendment,
        period_start, period_end. CIS policy is enforced inside
        finstate_rows_to_facts: CIS rows become IS only when no IS rows exist."""
        rows_df, meta = payload
        rows = rows_df.to_dict("records") if hasattr(rows_df, "to_dict") else rows_df
        return finstate_rows_to_facts(rows, **meta)
