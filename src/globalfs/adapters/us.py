"""US bridge adapter: secfsdstools joined pre-standardizer data -> FactFrame.

No download: reads the local secfsdstools cache (small_data/ in this repo) via
the same collector chain as src/prudence_score.py, but stops BEFORE .present()
so we keep raw joined native us-gaap tags. US emits FY only (10-K); 10-Q interim
stays in the existing secfsdstools workflow, out of the canonical layer per spec.
"""
from __future__ import annotations

import calendar

import pandas as pd

from src.globalfs.adapters.base import Adapter
from src.globalfs.schema import coerce_fact_frame, validate_fact_frame

# secfsdstools joined 'report' codes -> our stmt codes.
_REPORT_TO_STMT = {"BS": "BS", "IS": "IS", "CF": "CF"}


def _iso(yyyymmdd) -> str | None:
    if pd.isna(yyyymmdd):
        return None
    s = str(int(yyyymmdd))
    return f"{s[0:4]}-{s[4:6]}-{s[6:8]}"


def _fy_period_start(ddate_iso: str | None) -> str | None:
    """Approximate FY period_start as one year before period_end.

    secfsdstools joined data does not carry an explicit period_start for every
    row; FY duration facts span ~1 year. period_end (ddate) is authoritative;
    period_start is derived for duration (IS/CF) rows only.

    The day is clamped to the target month's length so a Feb-29 period_end in a
    leap year yields a VALID prior-year date (2024-02-29 -> 2023-02-28, not the
    nonexistent 2023-02-29, which would pass format-only validation but crash
    date.fromisoformat downstream in the FX layer).
    """
    if ddate_iso is None:
        return None
    y, m, d = (int(x) for x in ddate_iso.split("-"))
    y -= 1
    d = min(d, calendar.monthrange(y, m)[1])
    return f"{y:04d}-{m:02d}-{d:02d}"


def _drop_segment_and_partial_rows(df: pd.DataFrame) -> pd.DataFrame:
    """Drop the two duplicate-tag sources that leak past default_postloadfilter.

    default_postloadfilter applies ReportPeriodRawFilter, MainCoregRawFilter,
    OfficialTagsOnlyRawFilter and USDOnlyRawFilter but OMITS
    NoSegmentInfoRawFilter, and it never separates durations. So the joined
    frame still carries, under the SAME native `tag` as the consolidated total:

      1. Dimensional (segment) rows — a non-empty `segments` value (equity
         components broken out by the equity-components axis; product/geography
         revenue segments). secfsdstools' own standardizer drops these via
         NoSegmentInfoRawFilter (keep `segments == ''`); we mirror that here.
      2. Duration partials — a Q4 flow fact (`qtrs == 1`) shares the annual
         fact's `ddate`, so ReportPeriodRawFilter keeps both. Instant/BS facts
         are `qtrs == 0`; annual duration (IS/CF) facts are `qtrs == 4`. Keep
         only the full-year span for flows.

    Both filters are DEFENSIVE: a frame missing the column (the synthetic test
    fixtures pre-date these columns) is treated as all-consolidated / not
    partial, so nothing is dropped and the fixture contract is preserved.
    `consolidated` (from `coreg`) is a DIFFERENT axis and is left untouched.
    """
    if "segments" in df.columns:
        df = df[df["segments"].fillna("") == ""]
    if "qtrs" in df.columns:
        is_bs = df["report"] == "BS"
        # BS/instant -> qtrs 0; IS/CF/duration -> qtrs 4 (full fiscal year).
        keep = (is_bs & (df["qtrs"] == 0)) | (~is_bs & (df["qtrs"] == 4))
        df = df[keep]
    return df


def joined_to_facts(joined: pd.DataFrame) -> pd.DataFrame:
    """Reshape a secfsdstools joined DataFrame into a FactFrame.

    Expected input columns (secfsdstools num+pre joined): cik, adsh, tag, value,
    coreg, report, qtrs, ddate, form, fy, fp, filed, name, uom, segments.
    Only FY rows (fp == 'FY') are emitted — US canonical is annual-only.
    Only own-period rows are kept (secfsdstools ReportPeriodRawFilter upstream).
    Dimensional (segment) rows and duration partials are dropped so the mapping
    layer never has to pick between a consolidated total and a same-tag decoy
    (see _drop_segment_and_partial_rows).
    """
    df = joined.copy()
    df = df[df["fp"] == "FY"]
    df = df[df["report"].isin(_REPORT_TO_STMT)]
    df = _drop_segment_and_partial_rows(df)

    # CRITICAL: build `out` on df's index. `pd.DataFrame()` followed by scalar
    # assignment creates a ZERO-ROW column, and every later Series assignment
    # aligns to that empty index — the function would silently return an empty
    # FactFrame.
    out = pd.DataFrame(index=df.index)
    out["market"] = "us"
    out["entity_id"] = df["cik"].astype(int).astype(str)
    out["entity_name"] = df["name"]
    out["fiscal_year"] = df["fy"].astype("Int64")
    out["period_type"] = "FY"
    out["stmt"] = df["report"].map(_REPORT_TO_STMT)
    ddate_iso = df["ddate"].map(_iso)
    out["period_end"] = ddate_iso
    # BS facts are instant -> null period_start; IS/CF get a derived 1yr span.
    out["period_start"] = [
        None if stmt == "BS" else _fy_period_start(pe)
        for stmt, pe in zip(out["stmt"], ddate_iso)
    ]
    out["concept"] = df["tag"]
    out["value"] = df["value"].astype(float)
    out["currency"] = df["uom"].fillna("USD")
    out["consolidated"] = df["coreg"].fillna("") == ""   # main coreg == consolidated
    out["accounting_standard"] = "US-GAAP"
    out["filing_date"] = df["filed"].map(_iso)
    # literal "/A" suffix match (10-K/A amendments), not a regex pattern
    out["is_amendment"] = df["form"].astype(str).str.contains("/A", na=False, regex=False)
    out["mapped_via_anchor"] = False
    out["source_filing_id"] = "us:" + df["adsh"].astype(str)

    facts = coerce_fact_frame(out.reset_index(drop=True))
    validate_fact_frame(facts)
    return facts


class USAdapter(Adapter):
    market = "us"

    def list_filings(self, period_range, universe=None):
        raise NotImplementedError("US bridge reads local secfsdstools cache; see extract_facts_for_cik")

    def fetch(self, filing_ref):
        raise NotImplementedError("US bridge does not download; data is local")

    def extract_facts(self, payload) -> pd.DataFrame:
        return joined_to_facts(payload)

    def extract_facts_for_cik(self, cik: int) -> pd.DataFrame:
        """Collect one company's 10-K joined data from the local cache -> facts."""
        from secfsdstools.e_collector.companycollecting import CompanyReportCollector
        from secfsdstools.u_usecases.bulk_loading import default_postloadfilter

        collector = CompanyReportCollector.get_company_collector(
            ciks=[cik], forms_filter=["10-K"], stmt_filter=["BS", "IS", "CF"]
        )
        joined = default_postloadfilter(collector.collect()).join()
        return joined_to_facts(_normalize_joined(joined))


def _normalize_joined(joined) -> pd.DataFrame:
    """Adapt a live secfsdstools JoinedDataBag to joined_to_facts' input shape.

    The fixture shape (see tests) is the CONTRACT; this shim only exists to bridge
    the real bag's native layout to it. The bag's pre+num frame
    (JoinedDataBag.get_pre_num_copy / .pre_num_df) carries the statement code in a
    'stmt' column and does NOT include the submission-level fields (cik, name,
    form, fy, fp, filed) — those live in sub_df and are merged in on 'adsh'.
    joined_to_facts expects the statement code in a 'report' column, so we rename.
    """
    if hasattr(joined, "get_pre_num_copy"):
        pre_num = joined.get_pre_num_copy()
    else:  # older/newer versions: instance attribute set in __init__
        pre_num = joined.pre_num_df.copy()
    sub = joined.get_sub_copy() if hasattr(joined, "get_sub_copy") else joined.sub_df.copy()

    sub_cols = ["adsh", "cik", "name", "form", "fy", "fp", "filed"]
    # Fail LOUD on secfsdstools schema drift: if pre_num ever grows one of the
    # sub-level columns, a default merge would silently suffix both sides and
    # joined_to_facts would break on missing plain names downstream.
    overlap = (set(pre_num.columns) & set(sub_cols)) - {"adsh"}
    if overlap:
        raise ValueError(
            f"secfsdstools schema drift: pre_num already carries {sorted(overlap)}; "
            "update _normalize_joined"
        )
    df = pre_num.merge(sub[sub_cols], on="adsh", how="left", validate="many_to_one")

    # joined_to_facts keys off 'report' as the statement code; secfsdstools names
    # that column 'stmt' and uses 'report' for a numeric grouping. Remap.
    if "report" not in df.columns or df["report"].dtype != object:
        if "stmt" in df.columns:
            df = df.drop(columns=[c for c in ["report"] if c in df.columns])
            df = df.rename(columns={"stmt": "report"})
    return df
