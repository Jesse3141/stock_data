"""Helpers shared by the BMRN / rare-disease peer notebooks.

secfsdstools joined data (10-K, 10-Q, 20-F) -> FactFrame -> one wide row per
(fiscal_year, period_type) with income-statement and cash-flow fields that the
canonical store does not carry (R&D, SG&A, ...).

Temporary home: port into src/globalfs once settled (gaps G6 and G9 in
docs/SECFSD_GAPS.md).
"""
from __future__ import annotations

import json
import urllib.request

import pandas as pd

from src.globalfs.adapters.us import _concept_and_standard, _iso, _select_dominant_currency
from src.globalfs.schema import coerce_fact_frame, validate_fact_frame

FP_TO_PT = {"Q1": "Q1", "Q2": "HY", "Q3": "Q3", "FY": "FY"}  # cumulative from year start
FP_QTRS = {"Q1": 1, "Q2": 2, "Q3": 3, "FY": 4}
PT_MONTHS = {"Q1": 3, "HY": 6, "Q3": 9, "FY": 12}


def joined_to_facts_all(df: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    """Like adapters.us.joined_to_facts, but keeps 10-Q periods too (year-to-date)."""
    df = df[df.fp.isin(FP_TO_PT) & df.report.isin(["BS", "IS", "CF"])]
    funnel = {"joined (FY+Q1-3)": len(df)}
    df = df[df.segments.fillna("") == ""]
    funnel["drop segments"] = len(df)
    is_bs = df.report == "BS"
    df = df[(is_bs & (df.qtrs == 0)) | (~is_bs & (df.qtrs == df.fp.map(FP_QTRS)))]
    funnel["keep YTD duration"] = len(df)
    df = _select_dominant_currency(df)
    funnel["dominant currency"] = len(df)
    concept, standard = _concept_and_standard(df)
    pe = df.ddate.map(_iso)
    # duration rows start qtrs*3 months before period end (day after); BS rows are instant
    pstart = [None if r == "BS" else
              (pd.Timestamp(e) - pd.DateOffset(months=3 * int(q)) + pd.Timedelta(days=1)).strftime("%Y-%m-%d")
              for r, e, q in zip(df.report, pe, df.qtrs)]
    out = pd.DataFrame({
        "market": "us", "entity_id": df.cik.astype(int).astype(str), "entity_name": df["name"],
        "fiscal_year": df.fy.astype("Int64"), "period_type": df.fp.map(FP_TO_PT),
        "stmt": df.report, "period_end": pe, "period_start": pstart, "concept": concept,
        "value": df.value.astype(float), "currency": df.uom, "consolidated": True,
        "accounting_standard": standard, "filing_date": df.filed.map(_iso),
        "is_amendment": df.form.str.contains("/A", regex=False), "mapped_via_anchor": False,
        "source_filing_id": "us:" + df.adsh})
    facts = coerce_fact_frame(out.reset_index(drop=True))
    validate_fact_frame(facts)
    return facts, funnel


# Priority-ordered tags per field; US-GAAP tags are bare, IFRS tags carry 'ifrs-full:'.
# First tag the company reports for that period wins (same rule as mapping/us_gaap.csv).
FIELDS = {
    "Revenue": ["Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax",
                "RevenueFromContractWithCustomerIncludingAssessedTax",
                "ifrs-full:Revenue", "ifrs-full:RevenueFromContractsWithCustomers"],
    "CostOfRevenue": ["CostOfGoodsAndServicesSold", "CostOfRevenue", "CostOfGoodsSold",
                      "CostOfGoodsAndServiceExcludingDepreciationDepletionAndAmortization",
                      "ifrs-full:CostOfSales"],
    "RnD": ["ResearchAndDevelopmentExpense",
            "ResearchAndDevelopmentExpenseExcludingAcquiredInProcessCost",
            "ifrs-full:ResearchAndDevelopmentExpense"],
    "SGA": ["SellingGeneralAndAdministrativeExpense", "ifrs-full:SellingGeneralAndAdministrativeExpense"],
    "AcquiredIPRD": ["ResearchAndDevelopmentAssetAcquiredOtherThanThroughBusinessCombinationWrittenOff"],
    "OperatingIncome": ["OperatingIncomeLoss", "ifrs-full:ProfitLossFromOperatingActivities"],
    "NetIncome": ["NetIncomeLoss", "ProfitLoss", "ifrs-full:ProfitLossAttributableToOwnersOfParent",
                  "ifrs-full:ProfitLoss"],
    "OCF": ["NetCashProvidedByUsedInOperatingActivities",
            "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations",
            "ifrs-full:CashFlowsFromUsedInOperatingActivities"],
    "CapExPPE": ["PaymentsToAcquirePropertyPlantAndEquipment", "PaymentsToAcquireProductiveAssets",
                 "ifrs-full:PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities"],
    "Intangibles": ["PaymentsToAcquireIntangibleAssets",
                    "ifrs-full:PurchaseOfIntangibleAssetsClassifiedAsInvestingActivities"],
    "Acquisitions": ["PaymentsToAcquireBusinessesNetOfCashAcquired",
                     "ifrs-full:CashFlowsUsedInObtainingControlOfSubsidiariesOrOtherBusinessesClassifiedAsInvestingActivities"],
    "SBC": ["ShareBasedCompensation", "ifrs-full:AdjustmentsForSharebasedPayments"],
    "Cash": ["CashAndCashEquivalentsAtCarryingValue", "ifrs-full:CashAndCashEquivalents"],
}
# Used only when no single SG&A tag exists: the parts are summed.
SGA_PARTS = [["SellingAndMarketingExpense", "GeneralAndAdministrativeExpense"],
             ["ifrs-full:SellingExpense", "ifrs-full:AdministrativeExpense"],
             ["ifrs-full:DistributionCosts", "ifrs-full:AdministrativeExpense"]]


def _first_by_priority(facts: pd.DataFrame, tags: list[str]) -> pd.Series:
    f = facts[facts.concept.isin(tags)].copy()
    f["prio"] = f.concept.map({t: i for i, t in enumerate(tags)})
    f = f.sort_values(["prio", "filing_date"], ascending=[True, False])
    return f.groupby(["fiscal_year", "period_type"]).value.first()


def resolve_fields(facts: pd.DataFrame) -> pd.DataFrame:
    """(fiscal_year, period_type) x field, year-to-date values, plus the resolved currency."""
    out = {field: _first_by_priority(facts, tags) for field, tags in FIELDS.items()}
    wide = pd.DataFrame(out)
    for parts in SGA_PARTS:
        have = [_first_by_priority(facts, [p]) for p in parts]
        if all(len(h) for h in have):
            summed = sum(have)
            wide["SGA"] = wide["SGA"].fillna(summed) if "SGA" in wide else summed
    money = facts[facts.currency.str.fullmatch(r"[A-Z]{3}", na=False)]
    wide["currency"] = money.groupby(["fiscal_year", "period_type"]).currency.agg(lambda s: s.mode().iat[0])
    return wide


def companyfacts(cik: int, ua: str = "edgar-api-research-script admin@example.org") -> dict:
    """SEC companyfacts JSON (us-gaap namespace). Generic UA: SEC only needs a descriptive one."""
    req = urllib.request.Request(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json",
                                 headers={"User-Agent": ua})
    return json.load(urllib.request.urlopen(req))["facts"].get("us-gaap", {})


def cf_value(cf: dict, tag: str, end: str, months: int | None = None, unit: str = "USD") -> float:
    """Latest-filed value for tag at period end; duration facts matched on span length.
    fy/fp in companyfacts describe the FILING, not the period, so never select on them."""
    rows = [r for r in cf.get(tag, {}).get("units", {}).get(unit, []) if r["end"] == end]
    if months is not None:
        rows = [r for r in rows if r.get("start") and
                round((pd.Timestamp(r["end"]) - pd.Timestamp(r["start"])).days / 30.4) == months]
    else:
        rows = [r for r in rows if not r.get("start")]
    return max(rows, key=lambda r: r["filed"])["val"] if rows else float("nan")


def fill_from_companyfacts(wide: pd.DataFrame, facts: pd.DataFrame, cf: dict,
                           year: int, pt: str, end: str) -> pd.DataFrame:
    """Add one (year, period_type) row from companyfacts, using for each field the tag the
    company used in its latest FSDS filing (so the series stays on the same tag)."""
    last = facts.sort_values("filing_date").source_filing_id.iloc[-1]
    used = set(facts.loc[facts.source_filing_id == last, "concept"])
    for field, tags in FIELDS.items():
        us_tags = [t for t in tags if ":" not in t]
        if not us_tags:
            continue
        # same tag as the last filing first, then the rest: filers switch tags between filings
        order = [t for t in us_tags if t in used] + [t for t in us_tags if t not in used]
        months = None if field == "Cash" else PT_MONTHS[pt]
        vals = [cf_value(cf, t, end, months) for t in order]
        wide.loc[(year, pt), field] = next((v for v in vals if pd.notna(v)), float("nan"))
    if "SGA" in wide and pd.isna(wide.loc[(year, pt), "SGA"]):
        parts = [cf_value(cf, t, end, PT_MONTHS[pt]) for t in SGA_PARTS[0]]
        wide.loc[(year, pt), "SGA"] = sum(parts)
    wide.loc[(year, pt), "currency"] = "USD"
    return wide.sort_index()
