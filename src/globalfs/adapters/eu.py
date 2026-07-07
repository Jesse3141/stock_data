"""EU adapter: xbrl-filings-api discovery + own xBRL-JSON (OIM) fact extractor.

The extractor is the delicate part. filings.xbrl.org serves per-filing OIM
xBRL-JSON. We MUST, before emitting:
  1. keep DEFAULT-CONTEXT facts only — drop any fact whose `dimensions` carry a
     segment/geography axis (anything beyond concept/entity/period/unit/language),
     because dimensional breakdowns reuse the same concept as the consolidated
     total and would double-count.
  2. keep OWN-PERIOD facts only — duration facts must match own_duration
     ('start/end'), instant facts must match own_instant; comparatives dropped.
  3. anchoring: an extension concept carrying an `_anchor` to a core IFRS
     concept is PROMOTED — emitted under the ANCHOR'S CORE concept with
     mapped_via_anchor=True — but ONLY when that core concept is absent from
     the filing's kept facts. This is what makes anchored values reachable by
     the fixed esef.csv mapping rows (mapping tables list core concepts only;
     a company-specific extension name could never match them). When the core
     concept IS present, the extension fact is preserved under its own concept,
     unflagged (visible/queryable/mappable later, per spec). If the API does
     not expose anchoring linkbases (verify early, Task 10c), `_anchor` is
     absent and this path is a no-op — coverage drops for extension-heavy
     filers, not fatal.
ESEF detailed tagging is consolidated-only and annual-only -> consolidated=True,
period_type='FY', accounting_standard='IFRS'.
"""
from __future__ import annotations

import math

import pandas as pd

from src.globalfs.adapters.base import Adapter
from src.globalfs.schema import coerce_fact_frame, empty_fact_frame, validate_fact_frame

# Dimension keys that are ALLOWED in a default context. Anything else = a
# segment/geography/other axis -> dimensional fact -> dropped.
_DEFAULT_CONTEXT_KEYS = {"concept", "entity", "period", "unit", "language"}


def _is_default_context(dims: dict) -> bool:
    return set(dims.keys()).issubset(_DEFAULT_CONTEXT_KEYS)


def _datepart(s: str) -> str:
    """Normalize an OIM period boundary to a bare ISO date ('T...' stripped).

    OIM permits dateTime instants/boundaries ('2023-12-31T00:00:00'); an
    exact-string compare against a bare-date own_instant/own_duration would
    silently drop every such fact (ALL BS facts vanish if filings.xbrl.org
    ever serves timestamped periods). Defense-in-depth regardless of how Task
    12c derives meta: strip the time part on BOTH sides of every comparison
    and on the emitted period_start/period_end, so the frame always carries
    bare dates (validate_fact_frame requires YYYY-MM-DD).
    """
    return s.split("T")[0]


def _dur_dates(duration: str) -> tuple[str, str]:
    """'start/end' (either side possibly dateTime) -> (bare_start, bare_end)."""
    start, end = duration.split("/", 1)
    return _datepart(start), _datepart(end)


def _value(v) -> float | None:
    """Parse an OIM fact value (xBRL-JSON `value` is a string) to float, or None
    if missing/unparseable/non-finite.

    Hardening 2: the plan checked `val in (None, "")` then `float(val)`. An
    unparseable string ('N/A') raises ValueError killing the whole filing, and
    'NaN'/'inf' strings parse to non-finite floats that leak past
    validate_fact_frame (which only rejects ALL-null value columns) into
    parquet. None/empty/unparseable/non-finite all return None -> fact dropped,
    extraction continues. Mirrors jp.py/kr.py.
    """
    if v is None:
        return None
    if isinstance(v, float) and (math.isnan(v) or math.isinf(v)):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip()
    if s == "":
        return None
    try:
        parsed = float(s)
    except ValueError:
        return None
    if math.isnan(parsed) or math.isinf(parsed):
        return None
    return parsed


def xbrl_json_to_facts(oim: dict, *, entity_id, entity_name, fiscal_year,
                       filing_date, source_filing_id, is_amendment,
                       own_duration, own_instant) -> pd.DataFrame:
    """OIM xBRL-JSON dict -> FactFrame (default-context, own-period, FY).

    Two passes: pass 1 keeps default-context own-period facts and records which
    concepts are present; pass 2 promotes each anchored extension fact to its
    core anchor concept (mapped_via_anchor=True) IFF the core concept was not
    reported directly — otherwise the extension is kept under its own concept,
    unflagged.
    """
    # --- pass 1: filter and collect ---
    kept: list[dict] = []   # {concept, anchor, value, stmt, ps, pe, unit}
    for fact in oim.get("facts", {}).values():
        dims = fact.get("dimensions", {})
        if not _is_default_context(dims):
            continue  # dimensional fact -> drop
        concept = dims.get("concept")
        if concept is None:
            continue  # Hardening 3: malformed fact w/o concept -> skip, not KeyError
        period = dims.get("period", "")
        is_duration = "/" in period
        if is_duration:
            # Fix 1: compare on time-stripped boundaries (both sides) so OIM
            # dateTime periods still match a bare-date own_duration.
            ps, pe = _dur_dates(period)
            if (ps, pe) != _dur_dates(own_duration):
                continue
            stmt = _classify_stmt(concept)          # IS/CF for duration facts
        else:
            pe = _datepart(period)
            if pe != _datepart(own_instant):
                continue
            stmt = "BS"                              # instant facts are BS
            ps = None
        val = _value(fact.get("value"))
        if val is None:
            continue  # Hardening 2: missing/unparseable/non-finite -> drop
        kept.append({
            "concept": concept, "anchor": fact.get("_anchor"),
            "value": val, "stmt": stmt, "ps": ps, "pe": pe,
            "unit": dims.get("unit", ""),
        })

    present_concepts = {k["concept"] for k in kept}

    # --- pass 2: anchoring promotion + row assembly ---
    recs = []
    for k in kept:
        concept = k["concept"]
        anchored = False
        if k["anchor"] and k["anchor"] not in present_concepts:
            # core concept absent -> promote the extension value to the core
            # concept so mapping-table rows (which only know core names) match.
            concept = k["anchor"]
            anchored = True
        recs.append({
            "market": "eu", "entity_id": entity_id, "entity_name": entity_name,
            "fiscal_year": fiscal_year, "period_type": "FY",
            "period_start": k["ps"], "period_end": k["pe"], "stmt": k["stmt"],
            "concept": concept, "value": k["value"],
            "currency": _ccy(k["unit"]), "consolidated": True,
            "accounting_standard": "IFRS", "filing_date": filing_date,
            "is_amendment": is_amendment,
            "mapped_via_anchor": anchored,
            "source_filing_id": source_filing_id,
        })
    if not recs:
        # Hardening 1: all facts filtered (comparatives/dimensional/nil). An
        # empty pd.DataFrame([]) is column-less and crashes validate_fact_frame.
        # Return the full-schema empty frame instead (mirrors kr.py/jp.py).
        return empty_fact_frame()
    facts = coerce_fact_frame(pd.DataFrame(recs))
    validate_fact_frame(facts)
    return facts


def _ccy(unit: str) -> str:
    # 'iso4217:EUR' -> 'EUR'
    return unit.split(":")[-1] if unit else "EUR"


_CF_HINTS = ("CashFlow", "CashFlows", "CashAndCashEquivalents")


def _classify_stmt(concept: str) -> str:
    """Coarse IS/CF split for duration facts by concept namespace/name hints.

    Cash-flow concepts in the IFRS taxonomy contain 'CashFlow'/'CashFlows' or
    'CashAndCashEquivalents' (e.g. IncreaseDecreaseInCashAndCashEquivalents);
    everything else duration-scoped is treated as IS. BS is handled by the
    instant-context branch, not here. Refined via the mapping CSV downstream —
    stmt is advisory metadata, not a mapping key.
    """
    return "CF" if any(h in concept for h in _CF_HINTS) else "IS"


class EUAdapter(Adapter):
    market = "eu"

    def list_filings(self, period_range, universe: str | None = None):
        """Yield xbrl-filings-api Filing objects for FY reports of universe
        LEIs, deduplicated to ONE record per (LEI, period_end).

        filings.xbrl.org has multiple records per (LEI, period): language
        versions and resubmissions (spec 'verify early'). Dedup rule: keep the
        record with the LATEST processed/added timestamp; among equals prefer
        language == 'en'. Deterministic, and the canonical layer's
        latest-filing_date dedup provides a second safety net.
        """
        import xbrl_filings_api as xf
        from xbrl_filings_api import Filing, ScopeFlag
        from src.globalfs import registry

        reg = (registry.load_universe_file(universe) if universe
               else registry.load_registry())
        eu = reg[reg["market"] == "eu"]
        leis = set(eu["local_id"])
        self._names = dict(zip(eu["local_id"], eu["name"]))

        start, end = period_range
        best: dict[tuple, object] = {}
        # Query by period year; the API supports filtering on last_end_date.
        # KNOWN LIMITATION: only the four QUARTER-END dates are queried. The
        # rare filer with a non-quarter-end fiscal year end (e.g. 52/53-week
        # retail calendars, 01-31 year ends) is SILENTLY MISSED here — no
        # request key is ever generated, so it shows up in the coverage report
        # only as a registry entity with zero attempted/canonical rows.
        # Document this in the coverage-report interpretation; widen the date
        # list if such filers matter to a universe.
        #
        # API NOTE (deviation from plan literal): xbrl-filings-api 1.0 keys
        # filters/sort on the dotted query-attribute constants (Filing.*),
        # takes `limit` (not `max_size`), and needs ScopeFlag.GET_ENTITY to
        # populate f.entity. Verified against the installed package.
        for year in range(start, end + 1):
            filings = xf.get_filings(
                filters={Filing.LAST_END_DATE: [f"{year}-{m:02d}-{d:02d}"
                                                for m, d in [(12, 31), (3, 31),
                                                             (6, 30), (9, 30)]]},
                sort="-" + Filing.PROCESSED_TIME, limit=xf.NO_LIMIT,
                flags=ScopeFlag.GET_ENTITY,
            )
            for f in filings:
                lei = getattr(f.entity, "identifier", None) if f.entity else None
                if lei not in leis:
                    continue
                key = (lei, str(f.last_end_date))
                cur = best.get(key)
                if cur is None or self._newer(f, cur):
                    best[key] = f
        yield from best.values()

    @staticmethod
    def _newer(a, b) -> bool:
        """True if filing `a` should replace `b` in the (LEI, period) dedup.

        Fully deterministic chain (review fix 5): latest processed_time, then
        language == 'en' (Filing.language is a real data attribute on
        xbrl-filings-api 1.0 — verified via Filing.get_data_attributes()),
        then highest filing_index — so a tie on processed_time where neither
        (or both) sides are English no longer depends on encounter order.
        """
        pa, pb = str(a.processed_time or ""), str(b.processed_time or "")
        if pa != pb:
            return pa > pb
        ea = str(getattr(a, "language", "") or "") == "en"
        eb = str(getattr(b, "language", "") or "") == "en"
        if ea != eb:
            return ea
        return str(a.filing_index or "") > str(b.filing_index or "")

    def fetch(self, filing_ref):
        """Download one filing's xBRL-JSON -> (oim_dict, meta). Caches the JSON
        at raw_dir('eu')/<filing_index>.json; never re-fetched once present."""
        import json
        import urllib.request
        from src.globalfs.schema import fiscal_year_for
        from src.globalfs.storage import raw_dir

        f = filing_ref  # an xbrl-filings-api Filing object
        fid = str(f.filing_index).replace("/", "_")
        cache = raw_dir("eu") / f"{fid}.json"
        if cache.exists():
            oim = json.loads(cache.read_text())
        else:
            with urllib.request.urlopen(f.json_url) as resp:  # noqa: S310
                oim = json.loads(resp.read())
            cache.write_text(json.dumps(oim))

        own_instant = str(f.last_end_date)
        own_duration = self._infer_own_duration(oim, own_instant)
        lei = f.entity.identifier
        ds = own_duration.split("/")[0]
        meta = dict(
            entity_id=lei,
            entity_name=getattr(self, "_names", {}).get(lei, lei),
            fiscal_year=fiscal_year_for(ds, own_instant),
            filing_date=str(f.processed_time or "")[:10],
            source_filing_id=f"eu:{fid}", is_amendment=False,
            own_duration=own_duration, own_instant=own_instant,
        )
        return oim, meta

    @staticmethod
    def _infer_own_duration(oim: dict, own_instant: str) -> str:
        """The filing's own reporting duration = the LONGEST default-context
        duration period ending at own_instant (comparative periods end a year
        earlier; segment periods are excluded by the default-context filter at
        extract time, but excluding them here too keeps the inference clean)."""
        candidates = set()
        for fact in oim.get("facts", {}).values():
            dims = fact.get("dimensions", {})
            if not _is_default_context(dims):
                continue
            period = dims.get("period", "")
            if "/" in period and period.endswith("/" + own_instant.split("T")[0]):
                candidates.add(period)
        if not candidates:
            # 12-month fallback
            from src.globalfs.periods import full_year_span
            s, e = full_year_span(own_instant[:10])
            return f"{s}/{e}"
        return max(candidates, key=_duration_days)

    def extract_facts(self, payload) -> pd.DataFrame:
        oim, meta = payload
        return xbrl_json_to_facts(oim, **meta)


def _duration_days(period: str) -> int:
    import datetime as dt
    a, b = period.split("/")
    return (dt.date.fromisoformat(b[:10]) - dt.date.fromisoformat(a[:10])).days
