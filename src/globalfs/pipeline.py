"""Stage drivers: facts parquet -> canonical parquet, and coverage report.

Keeps the CLI thin: cli.py only parses args and calls these functions.
"""
from __future__ import annotations

import glob

import pandas as pd

from src.globalfs import mapping, storage

_MARKETS = ["kr", "jp", "eu", "us"]


def map_all() -> pd.DataFrame:
    """Read every facts/*/*.parquet, map to canonical, write canonical/all.parquet."""
    paths = glob.glob(str(storage.DATA_ROOT / "facts" / "*" / "*.parquet"))
    frames = [storage.read_parquet(p) for p in paths]
    if not frames:
        canon = pd.DataFrame()
    else:
        facts = pd.concat(frames, ignore_index=True)
        canon = mapping.map_facts_to_canonical(facts)
    storage.write_parquet(canon, storage.canonical_path())
    return canon


def coverage_report() -> pd.DataFrame:
    """Per-market "what am I missing": attempted vs ok vs empty vs failed vs
    quarantined (from ingest state) alongside mapped canonical_rows, mean
    coverage_score, and AssetsEqLiabEquity validation pass rate.

    A market appears if it has EITHER ingest state OR canonical rows, so a
    market whose every fetch failed still shows up (gaps stay visible per spec).
    """
    from src.globalfs.state import IngestState

    # --- ingest-state side ---
    state_rows = []
    for market in _MARKETS:
        if not storage.state_path(market).exists():
            continue
        st = IngestState(market)
        counts = st.outcome_counts()
        quarantined = len(st.quarantined_keys())
        state_rows.append({
            "market": market,
            "attempted": sum(counts.values()),
            "ok": counts.get("ok", 0),
            "empty": counts.get("empty", 0),
            "failed": counts.get("failed", 0),
            "quarantined": quarantined,
        })
    state_df = pd.DataFrame(
        state_rows,
        columns=["market", "attempted", "ok", "empty", "failed", "quarantined"],
    )

    # --- canonical side ---
    canon_cols = ["market", "canonical_rows", "mean_coverage", "validation_pass_rate"]
    path = storage.canonical_path()
    canon = storage.read_parquet(path) if path.exists() else pd.DataFrame()
    if len(canon):
        g = canon.groupby("market")
        canon_df = pd.DataFrame({
            "market": g.size().index,
            "canonical_rows": g.size().values,
            "mean_coverage": g["coverage_score"].mean().values,
            "validation_pass_rate": g["AssetsEqLiabEquity_cat"].apply(
                lambda s: (s <= 5).mean()).values,
        }).reset_index(drop=True)
    else:
        canon_df = pd.DataFrame(columns=canon_cols)

    rep = state_df.merge(canon_df, on="market", how="outer")
    for c in ["attempted", "ok", "empty", "failed", "quarantined", "canonical_rows"]:
        rep[c] = rep[c].fillna(0).astype(int)
    return rep.sort_values("market").reset_index(drop=True)
