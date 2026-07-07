"""Adapter contract. Every market adapter implements these three methods.

Adapters know NOTHING about the canonical schema — they only emit FactFrames
(pandas DataFrames with schema.FACT_COLUMNS). The mapping layer is downstream.
"""
from __future__ import annotations

from abc import ABC, abstractmethod

import pandas as pd


class Adapter(ABC):
    market: str  # 'us' | 'kr' | 'jp' | 'eu'

    @abstractmethod
    def list_filings(self, period_range: tuple[int, int], universe: str | None = None):
        """Discover filings over [start_year, end_year].

        universe: optional NAMED universe (knowledge/universes/<name>.csv, one
        global_id per row — see registry.load_universe_file). None means all
        registry entities for this market."""

    @abstractmethod
    def fetch(self, filing_ref):
        """Download one filing's raw payload, caching to raw_dir(market)."""

    @abstractmethod
    def extract_facts(self, payload) -> pd.DataFrame:
        """Turn one raw payload into a FactFrame (own-period contexts only)."""
