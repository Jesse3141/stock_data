"""Entity registry: knowledge/global_companies.csv.

One row per issuer per market. global_id = '<market>:<local_id>' e.g.
kr:00126380 (DART corp_code), jp:E02144 (EDINET code), eu:<LEI>, us:320193 (CIK).
Universes are named id-list filter files over this registry.
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd

_KNOWLEDGE = Path(__file__).resolve().parent.parent.parent / "knowledge"
DEFAULT_PATH = _KNOWLEDGE / "global_companies.csv"

REGISTRY_COLUMNS = [
    "global_id", "market", "local_id", "name", "ticker",
    "sector_code", "sector_scheme",
]


def make_global_id(market: str, local_id) -> str:
    return f"{market}:{local_id}"


# NOTE: every function resolves its default path AT CALL TIME (`path or
# DEFAULT_PATH`), never in the `def` line. A `def f(path=DEFAULT_PATH)` default
# is bound at import time and cannot be redirected by tests monkeypatching
# `registry.DEFAULT_PATH` — the Task 12c list_filings test relies on this.
def append_entities(df: pd.DataFrame, path: Path | None = None) -> Path:
    """Append rows to the registry CSV, deduped on global_id (first wins).

    Append-only: existing rows always win over incoming rows with the same
    global_id; to refresh registry data (renamed issuers, back-filled
    sector_codes), delete the CSV and rebuild it from scratch.
    """
    path = path or DEFAULT_PATH
    df = df[REGISTRY_COLUMNS].fillna("").astype(str)
    if path.exists():
        existing = pd.read_csv(path, dtype=str)
        df = pd.concat([existing, df], ignore_index=True)
    df = df.drop_duplicates(subset="global_id", keep="first")
    path.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(path, index=False)
    return path


def load_registry(path: Path | None = None) -> pd.DataFrame:
    return pd.read_csv(path or DEFAULT_PATH, dtype=str)


COMPANIES_INFO_PATH = _KNOWLEDGE / "companies_info.csv"


def ensure_us_entities(ciks, path: Path | None = None,
                       info_path: Path | None = None) -> list[str]:
    """Make sure every CIK has a us registry row; return the global_ids added.

    A CIK missing from the registry gets its row built from companies_info.csv
    (cik_str, ticker, title, industry=SIC) and appended. A CIK absent from both
    raises ValueError — ingesting an unknown entity would silently produce
    nothing. Paths resolve at call time (see DEFAULT_PATH note above).
    """
    path = path or DEFAULT_PATH
    reg = load_registry(path) if path.exists() else pd.DataFrame(columns=REGISTRY_COLUMNS)
    have = set(reg.loc[reg["market"] == "us", "local_id"].astype(str))
    missing = [str(int(c)) for c in ciks if str(int(c)) not in have]
    if not missing:
        return []
    info = pd.read_csv(info_path or COMPANIES_INFO_PATH, dtype=str)
    info = info.drop_duplicates(subset="cik_str").set_index("cik_str")
    unknown = [c for c in missing if c not in info.index]
    if unknown:
        raise ValueError(f"CIK(s) {', '.join(unknown)} not in the registry or "
                         f"companies_info.csv")
    rows = pd.DataFrame([{
        "global_id": make_global_id("us", c), "market": "us", "local_id": c,
        "name": info.at[c, "title"], "ticker": info.at[c, "ticker"],
        "sector_code": info.at[c, "industry"], "sector_scheme": "SIC",
    } for c in missing])
    append_entities(rows, path=path)
    return rows["global_id"].tolist()


def resolve_ticker(ticker: str, market: str,
                   path: Path | None = None) -> str | None:
    """local_id for an exact (case-insensitive) ticker in one market, else None."""
    reg = load_registry(path)
    hit = reg[(reg["market"] == market)
              & (reg["ticker"].fillna("").str.upper() == str(ticker).strip().upper())]
    return None if hit.empty else str(hit.iloc[0]["local_id"])


def load_universe(global_ids: list[str],
                  registry_path: Path | None = None) -> pd.DataFrame:
    """Registry rows for the given ids, in registry order (not requested-id
    order); ids absent from the registry are omitted."""
    reg = load_registry(registry_path)
    return reg[reg["global_id"].isin(global_ids)].reset_index(drop=True)


UNIVERSES_DIR = _KNOWLEDGE / "universes"


def load_universe_file(name: str, universes_dir: Path | None = None,
                       registry_path: Path | None = None) -> pd.DataFrame:
    """Load a NAMED universe: knowledge/universes/<name>.csv.

    Universe file format: exactly one column `global_id`, one id per row, e.g.
        global_id
        kr:00126380
        kr:00164742
    Returns the registry rows for those ids (so callers get local_id/name too).
    Ids missing from the registry are silently dropped — the coverage report
    surfaces the gap.
    """
    universes_dir = universes_dir or UNIVERSES_DIR
    path = Path(universes_dir) / f"{name}.csv"
    if not path.exists():
        raise FileNotFoundError(f"no universe file '{name}': {path}")
    ids = pd.read_csv(path, dtype=str)["global_id"].dropna().tolist()
    return load_universe(ids, registry_path=registry_path)


# --- per-market master builders (skeletons; adapters flesh these out) ---
def build_kr_master(dart_corpcode_xml: Path) -> pd.DataFrame:
    """Parse DART corpCode.xml (~120k corps) -> registry rows. STUB.

    corpCode.xml element schema: <list><corp_code/><corp_name/><stock_code/>
    <modify_date/></list>. Map corp_code->local_id, corp_name->name,
    stock_code->ticker, market='kr', sector_scheme='KSIC' (sector_code filled
    later from a separate KSIC lookup — leave blank in v1).
    """
    raise NotImplementedError("Task 8 fills this using OpenDartReader corp_codes")


def build_jp_master(edinet_codelist_csv: Path) -> pd.DataFrame:
    """Parse the EDINET code list -> registry rows. STUB (Task 9)."""
    raise NotImplementedError("Task 9")


def build_eu_master() -> pd.DataFrame:
    """Pull filings.xbrl.org entity index -> registry rows. STUB (Task 10)."""
    raise NotImplementedError("Task 10")
