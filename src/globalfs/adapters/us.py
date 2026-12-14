"""US bridge adapter: secfsdstools joined pre-standardizer data -> FactFrame.

No download: reads the local secfsdstools cache (small_data/ in this repo) via
the same collector chain as src/prudence_score.py, but stops BEFORE .present()
so we keep raw joined native tags (us-gaap OR ifrs -- see _concept_and_standard).
US emits FY only (10-K/20-F/40-F); 10-Q interim stays in the existing
secfsdstools workflow, out of the canonical layer per spec. 20-F/40-F are the
foreign-private-issuer annual forms (e.g. Toyota/ASML 20-F, Nutrien/Suncor
40-F); their qtrs/fp behavior is identical to 10-K.
"""
from __future__ import annotations

import calendar
import re
import warnings

import pandas as pd

from src.globalfs.adapters.base import Adapter
from src.globalfs.schema import coerce_fact_frame, validate_fact_frame

# secfsdstools joined 'report' codes -> our stmt codes.
_REPORT_TO_STMT = {"BS": "BS", "IS": "IS", "CF": "CF"}

# A reporting currency is a bare ISO-4217-style 3-letter code (USD, JPY, CAD,
# EUR). Non-monetary uoms secfsdstools stamps into num_df ('shares', 'pure',
# compound units like 'USD/shares') never match.
_CURRENCY_RE = re.compile(r"^[A-Z]{3}$")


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


def _select_dominant_currency(df: pd.DataFrame) -> pd.DataFrame:
    """Per filing (adsh), keep only the dominant monetary currency's rows.

    Foreign private issuers routinely tag BOTH their native reporting
    currency AND a handful of USD convenience-translation facts in the same
    filing (real case: Toyota FY2011-12 20-F, JPY dominant with a few USD
    rows). extract_facts_for_cik no longer applies USDOnlyRawFilter (it would
    delete ~100% of a CAD/JPY/EUR filer's rows), so both currencies survive
    into this frame and the mapping layer cannot tell which is the "real"
    one. Keep the currency with the most rows for that adsh; drop the rest.
    Non-monetary uoms (shares, pure, ...) are never touched. A filing with
    genuinely >1 monetary currency emits a UserWarning (visible, not silent)
    naming the adsh, the kept currency, and the dropped currencies/counts.
    """
    if not len(df) or "uom" not in df.columns or "adsh" not in df.columns:
        return df
    is_monetary = df["uom"].astype(str).str.match(_CURRENCY_RE)
    drop_idx = []
    for adsh, g in df[is_monetary].groupby("adsh"):
        counts = g["uom"].value_counts()
        if len(counts) > 1:
            dominant = counts.idxmax()
            dropped = counts.drop(index=dominant).to_dict()
            warnings.warn(
                f"us adsh={adsh}: multiple monetary currencies in one filing "
                f"(keeping {dominant}: {counts[dominant]} row(s); dropping "
                f"{dropped})",
                UserWarning,
            )
            drop_idx.extend(g.index[g["uom"] != dominant])
    return df.drop(index=drop_idx) if drop_idx else df


# FSDS num_df 'version' strings are 'us-gaap/YYYY' or 'ifrs/YYYY' (NEVER
# 'ifrs-full/YYYY'); custom-tag rows carry version == adsh but those are
# already removed upstream by OfficialTagsOnlyRawFilter, so any OTHER family
# surviving into this frame is unexpected taxonomy drift, not a known case.
# Full family zoo observed in real FSDS num_df 'version' (scan of 2020q1/
# 2023q1/2025q1): us-gaap, srt, us-gaap-sup, srt-sup, dei, ifrs, plus
# extension tags (version == adsh, removed upstream by
# OfficialTagsOnlyRawFilter so they never reach here). srt (SEC Reporting
# Taxonomy) and the -sup annual supplements are official us-gaap companions —
# financial-sector filers tag monetary facts with them; their element names
# were moved OUT of us-gaap, so bare-tag keys cannot collide with
# mapping/us_gaap.csv rows. dei carries cover-page facts (shares outstanding
# etc.) — bare tag, harmless if unmapped. Anything else stays fail-loud.
_KNOWN_VERSION_FAMILIES = {
    "us-gaap": "US-GAAP",
    "us-gaap-sup": "US-GAAP",
    "srt": "US-GAAP",
    "srt-sup": "US-GAAP",
    "dei": "US-GAAP",
    "ifrs": "IFRS",
}


def _concept_and_standard(df: pd.DataFrame) -> tuple[pd.Series, pd.Series]:
    """Derive per-row (concept, accounting_standard) from num_df 'version'.

    Per row, not per company: one filer (Toyota) spans both us-gaap and ifrs
    across different fiscal years' filings, so this cannot be decided once
    for the whole frame. ifrs rows get the mapping/esef.csv colon-form prefix
    ('ifrs-full:' + tag); us-gaap rows keep the bare tag mapping/us_gaap.csv
    expects. Missing 'version' column (the synthetic pre-FPI test fixtures
    predate it) defaults every row to us-gaap/US-GAAP, matching the contract
    those fixtures were written against -- mirrors the existing defensive
    fallback in _drop_segment_and_partial_rows for the same reason.
    """
    if "version" not in df.columns:
        return df["tag"], pd.Series("US-GAAP", index=df.index)
    family = df["version"].astype(str).str.split("/", n=1).str[0]
    unknown = sorted(set(family[~family.isin(_KNOWN_VERSION_FAMILIES)]))
    if unknown:
        raise ValueError(
            f"us adapter: unknown taxonomy family/families in num_df 'version': {unknown}"
        )
    concept = df["tag"].where(family != "ifrs", "ifrs-full:" + df["tag"])
    standard = family.map(_KNOWN_VERSION_FAMILIES)
    return concept, standard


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
    df = _select_dominant_currency(df)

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
    concept, standard = _concept_and_standard(df)
    out["concept"] = concept
    out["value"] = df["value"].astype(float)
    # No fillna("USD"): a null uom means secfsdstools handed us a fact with no
    # known unit, and silently defaulting to USD would mislabel a non-USD
    # filer's data. Fail loud instead.
    if df["uom"].isna().any():
        bad = df.loc[df["uom"].isna(), "adsh"].unique().tolist()[:5]
        raise ValueError(f"us adapter: null uom on row(s) of adsh {bad}; cannot infer currency")
    out["currency"] = df["uom"]
    out["consolidated"] = df["coreg"].fillna("") == ""   # main coreg == consolidated
    out["accounting_standard"] = standard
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
        """Collect one company's 10-K/20-F/40-F joined data from the local
        cache -> facts. 20-F/40-F are the foreign-private-issuer annual forms
        (Toyota/ASML file 20-F, Nutrien/Suncor file 40-F)."""
        from secfsdstools.e_collector.companycollecting import CompanyReportCollector
        from secfsdstools.e_filter.rawfiltering import (
            MainCoregRawFilter, OfficialTagsOnlyRawFilter, ReportPeriodRawFilter,
        )

        collector = CompanyReportCollector.get_company_collector(
            ciks=[cik], forms_filter=["10-K", "20-F", "40-F"], stmt_filter=["BS", "IS", "CF"]
        )
        # NOT default_postloadfilter: that chain includes USDOnlyRawFilter,
        # which deletes ~100% of a CAD/JPY/EUR reporter's rows (Suncor CAD,
        # RBC CAD, Toyota JPY). Apply the same three filters explicitly and
        # handle currency per-row in joined_to_facts instead
        # (_select_dominant_currency).
        raw = collector.collect()
        raw = raw[ReportPeriodRawFilter()][MainCoregRawFilter()][OfficialTagsOnlyRawFilter()]
        joined = raw.join()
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
