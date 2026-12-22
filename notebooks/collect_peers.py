"""Cache inputs for notebooks/rare_disease_peers.ipynb. Run from repo root:

    python notebooks/collect_peers.py

SEC filers: joined FSDS data (10-K, 10-Q, 20-F) -> data/globalfs/peers/joined_<cik>.parquet.
Sobi: ESEF facts by LEI -> data/globalfs/peers/facts_sobi.parquet (bypasses
EUAdapter.list_filings, which times out; gap G13). Delete a file to refresh it.
"""
import sys
import time
from pathlib import Path

REPO = Path.cwd()
sys.path.insert(0, str(REPO))

PEERS = {  # cik: ticker
    1048477: "BMRN", 1515673: "RARE", 1612042: "ASND", 1070081: "PTCT",
    1743881: "BBIO", 901832: "AZN", 1178670: "ALNY", 873303: "SRPT", 875320: "VRTX",
}


def collect_sobi(out):
    import pandas as pd
    import xbrl_filings_api as xf
    from xbrl_filings_api import ScopeFlag
    from src.globalfs.adapters.eu import EUAdapter

    LEI = "549300124Y3MQI87PT35"
    filings = xf.get_filings(filters={"entity.identifier": LEI}, limit=xf.NO_LIMIT,
                             flags=ScopeFlag.GET_ENTITY)
    best = {}
    ad = EUAdapter()
    ad._names = {LEI: "Swedish Orphan Biovitrum AB (publ)"}
    for f in filings:
        if f.entity is None or f.entity.identifier != LEI:
            continue
        k = str(f.last_end_date)
        if k not in best or ad._newer(f, best[k]):
            best[k] = f
    print("filings:", sorted(best))
    frames = [ad.extract_facts(ad.fetch(f)) for f in best.values()]
    facts = pd.concat(frames, ignore_index=True)
    facts.to_parquet(out / "facts_sobi.parquet")
    print(facts.groupby(["fiscal_year", "currency"]).size())


if __name__ == "__main__":
    from secfsdstools.e_collector.companycollecting import CompanyReportCollector
    from secfsdstools.e_filter.rawfiltering import (
        ReportPeriodRawFilter, MainCoregRawFilter, OfficialTagsOnlyRawFilter)
    from src.globalfs.adapters.us import _normalize_joined

    out = REPO / "data" / "globalfs" / "peers"
    out.mkdir(parents=True, exist_ok=True)
    for cik, tk in PEERS.items():
        dest = out / f"joined_{cik}.parquet"
        if dest.exists():
            print(tk, "cached"); continue
        t = time.time()
        raw = CompanyReportCollector.get_company_collector(
            ciks=[cik], forms_filter=["10-K", "10-Q", "20-F", "10-K/A"],
            stmt_filter=["BS", "IS", "CF"]).collect()
        bag = raw[ReportPeriodRawFilter()][MainCoregRawFilter()][OfficialTagsOnlyRawFilter()]
        joined = _normalize_joined(bag.join())
        joined.to_parquet(dest)
        forms = raw.sub_df.form.value_counts().to_dict()
        print(f"{tk}: {len(joined)} rows, forms {forms}, last filed {raw.sub_df.filed.max()}, "
              f"{time.time() - t:.0f}s", flush=True)
    if not (out / "facts_sobi.parquet").exists():
        collect_sobi(out)
