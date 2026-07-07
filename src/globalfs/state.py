"""Resumable ingest state.

State JSON (state/<market>_ingest.json):
  {
    "attempts": {"<request_key>": {"outcome": "ok|empty|failed", "n": <int>, "reason": <str|null>}},
    "budget": {"date": "YYYY-MM-DD", "used": <int>}
  }
A request_key uniquely identifies a (entity, year, period, basis) request.
- ok / empty  -> terminal, always skipped on resume.
- failed      -> retriable until n>=QUARANTINE_AFTER, then quarantined (skipped).
Failures are additionally appended to state/<market>_failures.jsonl as an
audit log only — it is never consumed programmatically; the retry command
and the coverage report read the state JSON.
"""
from __future__ import annotations

import datetime as _dt
import json
import os
from pathlib import Path

from src.globalfs.storage import state_path as _default_state_path
from src.globalfs.storage import failures_path as _default_failures_path

QUARANTINE_AFTER = 3


class BudgetExhausted(RuntimeError):
    """Raised by an adapter when the market's daily request budget is spent.

    The CLI catches this SPECIFICALLY (before the per-filing failure handler)
    and stops the run cleanly — it must NOT be recorded as a 'failed' outcome,
    or resume would burn retries on filings that were never attempted."""


class IngestState:
    def __init__(self, market: str, state_path: Path | None = None,
                 failures_path: Path | None = None, daily_budget: int | None = None):
        self.market = market
        self._state_path = state_path or _default_state_path(market)
        self._failures_path = failures_path or _default_failures_path(market)
        self.daily_budget = daily_budget
        self._data = {"attempts": {}, "budget": {"date": None, "used": 0}}
        if self._state_path.exists():
            try:
                self._data = json.loads(self._state_path.read_text())
            except json.JSONDecodeError as e:
                # Fail loudly: silently falling back to empty state would
                # re-burn quota on already-ingested filings.
                raise RuntimeError(
                    f"corrupt ingest state file: {self._state_path}"
                ) from e
            self._data.setdefault("attempts", {})
            self._data.setdefault("budget", {"date": None, "used": 0})

    # --- outcomes ---
    def record(self, key: str, outcome: str, reason: str | None = None) -> None:
        assert outcome in {"ok", "empty", "failed"}, outcome
        prev = self._data["attempts"].get(key, {"n": 0})
        n = prev["n"] + 1 if outcome == "failed" else prev["n"]
        self._data["attempts"][key] = {"outcome": outcome, "n": n, "reason": reason}
        if outcome == "failed":
            self._append_failure(key, reason)

    def should_skip(self, key: str) -> bool:
        a = self._data["attempts"].get(key)
        if a is None:
            return False
        if a["outcome"] in {"ok", "empty"}:
            return True
        return a["n"] >= QUARANTINE_AFTER   # quarantined failures are skipped

    def is_quarantined(self, key: str) -> bool:
        a = self._data["attempts"].get(key)
        return bool(a and a["outcome"] == "failed" and a["n"] >= QUARANTINE_AFTER)

    def outcome_counts(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for a in self._data["attempts"].values():
            counts[a["outcome"]] = counts.get(a["outcome"], 0) + 1
        return counts

    def quarantined_keys(self) -> list[str]:
        return [k for k in self._data["attempts"] if self.is_quarantined(k)]

    def reset_retriable_failures(self) -> int:
        """Drop non-quarantined 'failed' attempts so the next ingest re-tries
        them (the `retry` CLI command). Quarantined keys stay skipped; their
        failure count is preserved. Returns the number of keys requeued."""
        retriable = [
            k for k, a in self._data["attempts"].items()
            if a["outcome"] == "failed" and a["n"] < QUARANTINE_AFTER
        ]
        for k in retriable:
            del self._data["attempts"][k]
        return len(retriable)

    def reset_empty(self) -> int:
        """Drop 'empty' attempts so the next ingest re-tries them (the
        `retry --reset-empty` CLI flag). 'empty' is terminal by design (DART
        013 = never filed), but an operator who ingested a year BEFORE all
        filings landed would otherwise lose the late periods forever. This is
        operator-controlled — no date heuristics. 'ok' records and failure
        counts are untouched. Returns the number of keys requeued."""
        empty = [k for k, a in self._data["attempts"].items()
                 if a["outcome"] == "empty"]
        for k in empty:
            del self._data["attempts"][k]
        return len(empty)

    # --- daily budget (KR) ---
    def consume_budget(self) -> bool:
        """Return True if a request is permitted today; decrement the budget.

        Callers must call save() after consuming for budget durability."""
        if self.daily_budget is None:
            return True
        today = _dt.date.today().isoformat()
        b = self._data["budget"]
        if b["date"] != today:
            b["date"], b["used"] = today, 0
        if b["used"] >= self.daily_budget:
            return False
        b["used"] += 1
        return True

    # --- persistence ---
    def save(self) -> None:
        # Atomic write: a crash mid-write must never leave a truncated
        # state file (that would brick resume for the whole market).
        self._state_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._data, indent=2))
        os.replace(tmp, self._state_path)

    def _append_failure(self, key: str, reason: str | None) -> None:
        self._failures_path.parent.mkdir(parents=True, exist_ok=True)
        rec = {"key": key, "reason": reason, "ts": _dt.datetime.utcnow().isoformat()}
        with self._failures_path.open("a") as fh:
            fh.write(json.dumps(rec) + "\n")
