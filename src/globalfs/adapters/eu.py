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


def _inclusive_end(s: str) -> str:
    """Inclusive calendar date of an OIM end boundary or instant.

    REAL filings.xbrl.org payloads (xbrl:canonicalValues; recorded ASML
    FY2023) use end-EXCLUSIVE midnights: FY2023's closing instant is
    '2024-01-01T00:00:00' — the moment the year ends. Its inclusive
    balance-sheet date is the PREVIOUS day (2023-12-31). Bare dates and
    non-midnight times read as-is (inclusive).
    """
    if "T" in s:
        date, time = s.split("T", 1)
        if time.rstrip("Z") in ("00:00:00", "00:00", "00:00:00.000"):
            import datetime as dt
            return (dt.date.fromisoformat(date) - dt.timedelta(days=1)).isoformat()
        return date
    return s


def _end_matches(fact_end: str, own_end: str) -> bool:
    """Do two end boundaries denote the same INCLUSIVE period end?

    Both sides are reduced to one inclusive calendar date via _inclusive_end and
    compared. That single rule reconciles the three producer conventions we see:

      * canonical OIM end-EXCLUSIVE midnight ('2024-01-01T00:00:00'): the year
        ends AT that instant, so the inclusive close is the previous day
        (2023-12-31). This is what the real filings.xbrl.org payloads emit
        (recorded ASML FY2023).
      * bare inclusive date ('2023-12-31'): read as-is.
      * same-day END-OF-DAY timestamp ('2023-12-31T23:59:59'): the date part is
        the inclusive close (non-midnight times are read literally).

    A midnight timestamp ('...T00:00:00') is deliberately interpreted
    EXCLUSIVELY ONLY — it never falls through to a bare date-part compare. What
    this COSTS: the (unattested) producer who emits a midnight timestamp meaning
    the SAME calendar day is now read as the day before and dropped. What it
    PROTECTS: the canonical exclusive-midnight producers — the only ones seen in
    real payloads — from a silent wrong-by-one-day acceptance. Concretely
    '2023-12-31T00:00:00' no longer matches own_end '2023-12-31' (it denotes the
    close of Dec-30), while '2024-01-01T00:00:00' correctly does.
    """
    return _inclusive_end(fact_end) == _inclusive_end(own_end)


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
            # Boundary-tolerant own-period match (see _end_matches): starts
            # compare on date parts (midnight STARTS a day), ends via
            # _end_matches (canonical end-exclusive vs inclusive producers).
            f_start, f_end = period.split("/", 1)
            o_start, o_end = own_duration.split("/", 1)
            if (_datepart(f_start) != _datepart(o_start)
                    or not _end_matches(f_end, o_end)):
                continue
            stmt = _classify_stmt(concept)          # IS/CF for duration facts
            # Emit the OWN period's inclusive bare dates: a canonical fact's
            # literal end date part ('2024-01-01') is NOT the statement date.
            ps = _datepart(o_start)
            pe = _inclusive_end(o_end)
        else:
            if not _end_matches(period, own_instant):
                continue
            stmt = "BS"                              # instant facts are BS
            ps = None
            pe = _inclusive_end(own_instant)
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
        from xbrl_filings_api import ScopeFlag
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
        # API NOTE (review-driven fix of a live-breaking bug, 2026-07-08):
        # the client's dotted constants (Filing.LAST_END_DATE ==
        # 'attributes.period_end', Filing.PROCESSED_TIME ==
        # 'attributes.processed') are REJECTED by the live server with
        # APIError "FilingSchema has no attribute attributes" (reproduced
        # twice). PLAIN data-attribute names — filter key 'last_end_date',
        # sort '-processed' — verified working live the same day (returned
        # real filings, no error). xbrl-filings-api 1.0 still takes `limit`
        # (not `max_size`) and needs ScopeFlag.GET_ENTITY for f.entity.
        for year in range(start, end + 1):
            filings = xf.get_filings(
                filters={"last_end_date": [f"{year}-{m:02d}-{d:02d}"
                                           for m, d in [(12, 31), (3, 31),
                                                        (6, 30), (9, 30)]]},
                sort="-processed", limit=xf.NO_LIMIT,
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

    def filing_key(self, filing_ref) -> str:
        """EU yields xbrl-filings-api Filing OBJECTS, so the tuple-joining
        default is wrong (a Filing is not a stable iterable of scalars). Key on
        filing_index — the globally-unique id (LEI-period-ESEF-country-seq) that
        also names the raw cache file and the source_filing_id, so it is stable
        and unique per filing across runs."""
        return str(filing_ref.filing_index)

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

        # Correctness guard (Finding 2): every emitted date and the fiscal_year
        # attribution below assume own_instant is the INCLUSIVE calendar close
        # (2023-12-31), not the OIM end-exclusive boundary (2024-01-01T00:00:00).
        # Normalize (not raise) — _inclusive_end is a no-op on a bare inclusive
        # date, so a well-behaved API is unaffected, while a stray exclusive
        # midnight boundary is pulled back one day instead of emitting late.
        own_instant = _inclusive_end(str(f.last_end_date))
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
        extract time, but excluding them here too keeps the inference clean).

        Ends are matched via _end_matches: canonical OIM durations end at the
        end-exclusive midnight ('.../2024-01-01T00:00:00' for a Dec-31 close;
        recorded ASML FY2023), which never string-matches a bare own_instant —
        the old suffix compare fell back to a synthetic 12-month span for
        EVERY real filing. Returns the bare INCLUSIVE 'start/end' form so
        downstream matching, fiscal_year_for and the emitted period columns
        all see plain dates.
        """
        candidates = set()
        for fact in oim.get("facts", {}).values():
            dims = fact.get("dimensions", {})
            if not _is_default_context(dims):
                continue
            period = dims.get("period", "")
            if "/" not in period:
                continue
            start, end = period.split("/", 1)
            if _end_matches(end, own_instant):
                candidates.add(f"{_datepart(start)}/{_inclusive_end(end)}")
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
