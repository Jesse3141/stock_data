"""Filesystem layout + parquet IO helpers shared across the pipeline.

All globalfs data lives under data/globalfs/ (git-ignored). Centralising path
construction here means no adapter or stage hand-rolls a path.
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
DATA_ROOT = _REPO_ROOT / "data" / "globalfs"


def _ensure(p: Path) -> Path:
    p.mkdir(parents=True, exist_ok=True)
    return p


def raw_dir(market: str) -> Path:
    return _ensure(DATA_ROOT / "raw" / market)


def facts_path(market: str, year: int) -> Path:
    return _ensure(DATA_ROOT / "facts" / market) / f"{year}.parquet"


def canonical_path() -> Path:
    return _ensure(DATA_ROOT / "canonical") / "all.parquet"


def fx_path() -> Path:
    return _ensure(DATA_ROOT / "fx") / "ecb_rates.parquet"


def state_path(market: str) -> Path:
    return _ensure(DATA_ROOT / "state") / f"{market}_ingest.json"


def failures_path(market: str) -> Path:
    return _ensure(DATA_ROOT / "state") / f"{market}_failures.jsonl"


def write_parquet(df: pd.DataFrame, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(path, engine="pyarrow", index=False)
    return path


def read_parquet(path: Path) -> pd.DataFrame:
    return pd.read_parquet(path, engine="pyarrow")
