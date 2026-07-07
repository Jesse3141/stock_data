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
