"""Unit tests for the EU xBRL-JSON extractor (fixture-driven)."""
import json
from pathlib import Path

import pytest

from src.globalfs.adapters.eu import xbrl_json_to_facts
from src.globalfs.schema import FACT_COLUMNS, validate_fact_frame

FIX = Path(__file__).parent.parent / "fixtures" / "globalfs" / "eu_xbrljson_sample.json"


def _oim():
    # Minimal xBRL-JSON (OIM) 'facts' map. One default-context Revenue, one
    # dimensional (segment) Revenue that MUST be filtered out, one prior-year.
    return {
        "facts": {
            "f1": {"dimensions": {"concept": "ifrs-full:Revenue",
                                   "entity": "lei:SAP", "period": "2023-01-01/2023-12-31",
                                   "unit": "iso4217:EUR"},
                   "value": "31207000000"},
            "f2": {"dimensions": {"concept": "ifrs-full:Revenue",
                                   "entity": "lei:SAP", "period": "2023-01-01/2023-12-31",
                                   "unit": "iso4217:EUR",
                                   "ifrs-full:OperatingSegmentsMember": "sap:CloudMember"},
                   "value": "12000000000"},
            "f3": {"dimensions": {"concept": "ifrs-full:Assets",
                                   "entity": "lei:SAP", "period": "2023-12-31",
                                   "unit": "iso4217:EUR"},
                   "value": "70000000000"},
            "f4": {"dimensions": {"concept": "ifrs-full:Revenue",
                                   "entity": "lei:SAP", "period": "2022-01-01/2022-12-31",
                                   "unit": "iso4217:EUR"},
                   "value": "30871000000"},
        }
    }


def test_extractor_keeps_default_context_own_period_only():
    facts = xbrl_json_to_facts(
        _oim(), entity_id="SAP_LEI", entity_name="SAP SE", fiscal_year=2023,
        filing_date="2024-02-27", source_filing_id="eu:SAP-2023",
        is_amendment=False, own_duration="2023-01-01/2023-12-31",
        own_instant="2023-12-31",
    )
    assert list(facts.columns) == FACT_COLUMNS
    validate_fact_frame(facts)
    rev = facts[facts["concept"] == "ifrs-full:Revenue"]
    assert len(rev) == 1                     # f2 (dimensional) + f4 (prior yr) dropped
    assert rev["value"].iloc[0] == 31207000000.0
    assert (facts["period_type"] == "FY").all()
    assert (facts["consolidated"]).all()     # ESEF detailed tagging = consolidated
    assert (facts["accounting_standard"] == "IFRS").all()
    # BS instant fact carries null period_start
    assets = facts[facts["concept"] == "ifrs-full:Assets"]
    assert assets["period_start"].isna().all()


_DUR = "2023-01-01/2023-12-31"


def _kwargs():
    return dict(entity_id="e", entity_name="E", fiscal_year=2023,
                filing_date="2024-01-01", source_filing_id="eu:e",
                is_amendment=False, own_duration=_DUR, own_instant="2023-12-31")


def test_anchored_fact_not_promoted_when_core_present():
    oim = {"facts": {
        "core": {"dimensions": {"concept": "ifrs-full:Revenue", "entity": "e",
                                "period": _DUR, "unit": "iso4217:EUR"},
                 "value": "100"},
        "ext": {"dimensions": {"concept": "sap:SoftwareRevenueExt", "entity": "e",
                               "period": _DUR, "unit": "iso4217:EUR"},
                "value": "40", "_anchor": "ifrs-full:Revenue"},
    }}
    facts = xbrl_json_to_facts(oim, **_kwargs())
    # core Revenue present -> the anchored extension is NOT promoted to Revenue.
    rev = facts[facts["concept"] == "ifrs-full:Revenue"]
    assert len(rev) == 1 and rev["value"].iloc[0] == 100.0
    # the extension fact is preserved under its own concept, unflagged (it was
    # not used via anchoring); it stays visible/mappable in the fact store.
    ext = facts[facts["concept"] == "sap:SoftwareRevenueExt"]
    assert len(ext) == 1
    assert bool(ext["mapped_via_anchor"].iloc[0]) is False


def test_anchored_fact_promoted_to_core_concept_when_core_absent():
    oim = {"facts": {
        "ext": {"dimensions": {"concept": "sap:SoftwareRevenueExt", "entity": "e",
                               "period": _DUR, "unit": "iso4217:EUR"},
                "value": "40", "_anchor": "ifrs-full:Revenue"},
    }}
    facts = xbrl_json_to_facts(oim, **_kwargs())
    # core Revenue ABSENT -> the anchored value is emitted UNDER THE CORE
    # concept (so fixed esef.csv mapping rows can match it), flagged so screens
    # can exclude anchored provenance.
    rev = facts[facts["concept"] == "ifrs-full:Revenue"]
    assert len(rev) == 1 and rev["value"].iloc[0] == 40.0
    assert bool(rev["mapped_via_anchor"].iloc[0]) is True


# --- Hardening deviation coverage (RED-FIRST; see commit body) ---


def test_all_filtered_returns_empty_frame():
    # Hardening 1 (empty-recs guard): an OIM whose facts are all comparatives or
    # dimensional empties recs. pd.DataFrame([]) is column-less and would crash
    # validate_fact_frame; must return the full-schema empty frame instead.
    oim = {"facts": {
        "prior": {"dimensions": {"concept": "ifrs-full:Revenue", "entity": "e",
                                 "period": "2022-01-01/2022-12-31",
                                 "unit": "iso4217:EUR"}, "value": "1"},
        "seg": {"dimensions": {"concept": "ifrs-full:Revenue", "entity": "e",
                               "period": _DUR, "unit": "iso4217:EUR",
                               "ifrs-full:OperatingSegmentsMember": "sap:X"},
                "value": "2"},
    }}
    facts = xbrl_json_to_facts(oim, **_kwargs())
    assert list(facts.columns) == FACT_COLUMNS
    assert len(facts) == 0


def test_unparseable_value_dropped_others_survive():
    # Hardening 2 (value hardening): a non-numeric string must be dropped, not
    # ValueError-abort the whole filing; valid facts still emitted.
    oim = {"facts": {
        "bad": {"dimensions": {"concept": "ifrs-full:Liabilities", "entity": "e",
                               "period": "2023-12-31", "unit": "iso4217:EUR"},
                "value": "N/A"},
        "good": {"dimensions": {"concept": "ifrs-full:Assets", "entity": "e",
                                "period": "2023-12-31", "unit": "iso4217:EUR"},
                 "value": "70000000000"},
    }}
    facts = xbrl_json_to_facts(oim, **_kwargs())
    assert set(facts["concept"]) == {"ifrs-full:Assets"}


def test_nan_string_value_dropped():
    # Hardening 2: the string "NaN" parses to a non-finite float that would leak
    # past validate_fact_frame (it only rejects ALL-null value columns); drop it.
    oim = {"facts": {
        "nan": {"dimensions": {"concept": "ifrs-full:Liabilities", "entity": "e",
                               "period": "2023-12-31", "unit": "iso4217:EUR"},
                "value": "NaN"},
        "good": {"dimensions": {"concept": "ifrs-full:Assets", "entity": "e",
                                "period": "2023-12-31", "unit": "iso4217:EUR"},
                 "value": "70000000000"},
    }}
    facts = xbrl_json_to_facts(oim, **_kwargs())
    assert set(facts["concept"]) == {"ifrs-full:Assets"}
    assert not facts["value"].isna().any()


def test_valid_numeric_string_value_parses():
    # Hardening 2: a plain numeric string must parse to float.
    oim = {"facts": {
        "good": {"dimensions": {"concept": "ifrs-full:Assets", "entity": "e",
                                "period": "2023-12-31", "unit": "iso4217:EUR"},
                 "value": "70000000000"},
    }}
    facts = xbrl_json_to_facts(oim, **_kwargs())
    assert len(facts) == 1
    assert facts["value"].iloc[0] == 70000000000.0


def test_missing_concept_fact_skipped():
    # Hardening 3 (missing-concept guard): a fact whose dimensions lack a
    # concept must be skipped, not KeyError-abort the extraction.
    oim = {"facts": {
        "noconcept": {"dimensions": {"entity": "e", "period": "2023-12-31",
                                     "unit": "iso4217:EUR"}, "value": "5"},
        "good": {"dimensions": {"concept": "ifrs-full:Assets", "entity": "e",
                                "period": "2023-12-31", "unit": "iso4217:EUR"},
                 "value": "70000000000"},
    }}
    facts = xbrl_json_to_facts(oim, **_kwargs())
    assert set(facts["concept"]) == {"ifrs-full:Assets"}


def test_datetime_instant_period_matches_and_emits_bare_date():
    # Fix 1a: OIM permits dateTime instants. "2023-12-31T00:00:00" must match
    # own_instant "2023-12-31" (exact-string compare would silently drop ALL
    # BS facts), and the emitted period_end must be the bare date.
    oim = {"facts": {
        "a": {"dimensions": {"concept": "ifrs-full:Assets", "entity": "e",
                             "period": "2023-12-31T00:00:00",
                             "unit": "iso4217:EUR"},
              "value": "70000000000"},
    }}
    facts = xbrl_json_to_facts(oim, **_kwargs())
    assert set(facts["concept"]) == {"ifrs-full:Assets"}
    assert facts["period_end"].iloc[0] == "2023-12-31"
    assert facts["period_start"].isna().all()


def test_datetime_duration_period_matches_and_emits_bare_dates():
    # Fix 1b: dateTime boundaries on a duration must match the bare-date
    # own_duration, and emitted period_start/period_end are bare dates.
    oim = {"facts": {
        "r": {"dimensions": {"concept": "ifrs-full:Revenue", "entity": "e",
                             "period": "2023-01-01T00:00:00/2023-12-31T00:00:00",
                             "unit": "iso4217:EUR"},
              "value": "100"},
    }}
    facts = xbrl_json_to_facts(oim, **_kwargs())
    assert set(facts["concept"]) == {"ifrs-full:Revenue"}
    assert facts["period_start"].iloc[0] == "2023-01-01"
    assert facts["period_end"].iloc[0] == "2023-12-31"


def test_datetime_period_with_different_date_still_dropped():
    # Fix 1c: normalization must not over-match — a genuinely different date
    # (even in dateTime form) is still a comparative and must be dropped.
    oim = {"facts": {
        "prior": {"dimensions": {"concept": "ifrs-full:Assets", "entity": "e",
                                 "period": "2022-12-31T00:00:00",
                                 "unit": "iso4217:EUR"},
                  "value": "60000000000"},
    }}
    facts = xbrl_json_to_facts(oim, **_kwargs())
    assert len(facts) == 0


# --- Canonical (end-exclusive) OIM periods — RED-FIRST from the real ASML ---
# --- FY2023 recording (Task 13 follow-up); see commit body.               ---


def test_canonical_end_exclusive_instant_matches_own_instant():
    # REAL filings.xbrl.org payloads (xbrl:canonicalValues; recorded ASML
    # FY2023) tag the Dec-31 balance sheet with instant 2024-01-01T00:00:00 —
    # the end-EXCLUSIVE midnight at which FY2023 ends. Bare-date matching
    # dropped EVERY BS fact of every real filing. Must match own_instant
    # 2023-12-31 and emit the bare inclusive date.
    oim = {"facts": {
        "a": {"dimensions": {"concept": "ifrs-full:Assets", "entity": "e",
                             "period": "2024-01-01T00:00:00",
                             "unit": "iso4217:EUR"},
              "value": "43078600000"},
    }}
    facts = xbrl_json_to_facts(oim, **_kwargs())
    assert set(facts["concept"]) == {"ifrs-full:Assets"}
    assert facts["period_end"].iloc[0] == "2023-12-31"
    assert facts["period_start"].isna().all()


def test_canonical_end_exclusive_duration_matches_own_duration():
    # FY2023 duration in canonical form: 2023-01-01T00:00:00/2024-01-01T00:00:00
    # (recorded ASML FY2023). Must match bare own_duration and emit bare dates.
    oim = {"facts": {
        "r": {"dimensions": {"concept": "ifrs-full:Revenue", "entity": "e",
                             "period": "2023-01-01T00:00:00/2024-01-01T00:00:00",
                             "unit": "iso4217:EUR"},
              "value": "27558500000"},
    }}
    facts = xbrl_json_to_facts(oim, **_kwargs())
    assert set(facts["concept"]) == {"ifrs-full:Revenue"}
    assert facts["period_start"].iloc[0] == "2023-01-01"
    assert facts["period_end"].iloc[0] == "2023-12-31"


def test_canonical_prior_year_duration_still_dropped():
    # Normalization must not over-match: the canonical FY2022 comparative
    # (2022-01-01T00:00:00/2023-01-01T00:00:00) is still dropped.
    oim = {"facts": {
        "r": {"dimensions": {"concept": "ifrs-full:Revenue", "entity": "e",
                             "period": "2022-01-01T00:00:00/2023-01-01T00:00:00",
                             "unit": "iso4217:EUR"},
              "value": "21173400000"},
    }}
    facts = xbrl_json_to_facts(oim, **_kwargs())
    assert len(facts) == 0


def test_canonical_opening_instant_still_dropped():
    # The opening balance instant 2023-01-01T00:00:00 (= 2022-12-31 inclusive)
    # is the PRIOR year's closing BS and must not match own_instant 2023-12-31.
    oim = {"facts": {
        "a": {"dimensions": {"concept": "ifrs-full:Assets", "entity": "e",
                             "period": "2023-01-01T00:00:00",
                             "unit": "iso4217:EUR"},
              "value": "36300000000"},
    }}
    facts = xbrl_json_to_facts(oim, **_kwargs())
    assert len(facts) == 0


def test_infer_own_duration_handles_canonical_periods():
    # fetch() derives own_duration from the payload: with canonical periods
    # no duration string-ends with '/2023-12-31', so the old inference fell
    # back to a synthetic 12-month span for EVERY real filing. Must pick the
    # longest duration ENDING at own_instant (inclusive reading) and return
    # it in bare inclusive form. The reporting period here is 15 months (a
    # real FYE-change case) so the 12-month fallback CANNOT fake a pass.
    from src.globalfs.adapters.eu import EUAdapter
    oim = {"facts": {
        "fy": {"dimensions": {"concept": "ifrs-full:Revenue", "entity": "e",
                              "period": "2022-10-01T00:00:00/2024-01-01T00:00:00",
                              "unit": "iso4217:EUR"}, "value": "1"},
        "q4": {"dimensions": {"concept": "ifrs-full:Revenue", "entity": "e",
                              "period": "2023-10-01T00:00:00/2024-01-01T00:00:00",
                              "unit": "iso4217:EUR"}, "value": "2"},
        "prior": {"dimensions": {"concept": "ifrs-full:Revenue", "entity": "e",
                                 "period": "2022-01-01T00:00:00/2023-01-01T00:00:00",
                                 "unit": "iso4217:EUR"}, "value": "3"},
    }}
    assert EUAdapter._infer_own_duration(oim, "2023-12-31") == "2022-10-01/2023-12-31"


def test_eu_list_filings_sends_plain_string_query_surface(monkeypatch, tmp_path):
    # Live-breaking bug (review-driven fix): Filing.LAST_END_DATE /
    # Filing.PROCESSED_TIME resolve to 'attributes.'-dotted names the live
    # server rejects with APIError "FilingSchema has no attribute attributes"
    # (reproduced twice, 2026-07-08). Plain data-attribute names
    # ('last_end_date', sort '-processed') verified working live same day.
    import pandas as pd
    import xbrl_filings_api as xf
    import src.globalfs.registry as registry

    reg_path = tmp_path / "reg.csv"
    registry.append_entities(pd.DataFrame([
        {"global_id": "eu:724500Y6DUVHQD6OXN27", "market": "eu",
         "local_id": "724500Y6DUVHQD6OXN27", "name": "ASML",
         "ticker": "", "sector_code": "", "sector_scheme": ""},
    ]), path=reg_path)
    monkeypatch.setattr(registry, "DEFAULT_PATH", reg_path)

    captured = []

    def fake_get_filings(filters=None, sort=None, limit=None, flags=None):
        captured.append((filters, sort))
        return []

    monkeypatch.setattr(xf, "get_filings", fake_get_filings)
    from src.globalfs.adapters.eu import EUAdapter
    list(EUAdapter().list_filings((2023, 2023)))
    assert captured, "list_filings made no query"
    for filters, sort in captured:
        for key in filters:
            assert "attributes." not in key, f"dotted filter key {key!r}"
            assert key == "last_end_date"
        assert sort == "-processed"


def test_classify_stmt_cash_and_cash_equivalents_is_cf():
    # Fix 2: real IFRS CF concepts without 'CashFlow' in the name (e.g.
    # IncreaseDecreaseInCashAndCashEquivalents) must classify as CF, not IS.
    oim = {"facts": {
        "cf": {"dimensions": {
                   "concept": "ifrs-full:IncreaseDecreaseInCashAndCashEquivalents",
                   "entity": "e", "period": _DUR, "unit": "iso4217:EUR"},
               "value": "500"},
    }}
    facts = xbrl_json_to_facts(oim, **_kwargs())
    assert len(facts) == 1
    assert facts["stmt"].iloc[0] == "CF"


def test_fixture_roundtrip():
    # Task 13: the on-disk fixture is now the SAP FY2023 golden payload —
    # full BS (Assets/Liabilities/Equity) + Revenue, hand-authored from
    # published figures, plus a dimensional (segment) Revenue and a prior-year
    # Revenue that the default-context / own-period filters must drop.
    oim = json.loads(FIX.read_text(encoding="utf-8"))
    facts = xbrl_json_to_facts(
        oim, entity_id="SAP_LEI", entity_name="SAP SE", fiscal_year=2023,
        filing_date="2024-02-27", source_filing_id="eu:SAP-2023",
        is_amendment=False, own_duration="2023-01-01/2023-12-31",
        own_instant="2023-12-31",
    )
    assert list(facts.columns) == FACT_COLUMNS
    validate_fact_frame(facts)
    # f2 (dimensional) and f4 (prior-year) dropped; Revenue + full BS survive.
    assert len(facts) == 4
    assert set(facts["concept"]) == {
        "ifrs-full:Revenue", "ifrs-full:Assets",
        "ifrs-full:Liabilities", "ifrs-full:Equity"}
    # Pin the surviving VALUES so fixture value drift fails the test. Balance:
    # Assets 68,331 = Liabilities 24,925 + Equity 43,406 (EUR million).
    rev = facts[facts["concept"] == "ifrs-full:Revenue"]
    assert rev["value"].iloc[0] == 31207000000.0
    assets = facts[facts["concept"] == "ifrs-full:Assets"]
    assert assets["value"].iloc[0] == 68331000000.0
    liab = facts[facts["concept"] == "ifrs-full:Liabilities"]
    assert liab["value"].iloc[0] == 24925000000.0
    equity = facts[facts["concept"] == "ifrs-full:Equity"]
    assert equity["value"].iloc[0] == 43406000000.0


def test_newer_dedup_is_fully_deterministic():
    # Review fix 5: _newer's docstring claims deterministic dedup, but a tie on
    # processed_time where NEITHER side is English previously depended on
    # encounter order. Chain: latest processed_time > language=='en' >
    # filing_index (final tiebreak).
    from types import SimpleNamespace as NS
    from src.globalfs.adapters.eu import EUAdapter
    newer = EUAdapter._newer

    def f(processed, lang, idx):
        return NS(processed_time=processed, language=lang, filing_index=idx)

    # 1) later processed_time wins regardless of language/index
    assert newer(f("2024-02-01", "de", "1"), f("2024-01-01", "en", "9"))
    assert not newer(f("2024-01-01", "en", "9"), f("2024-02-01", "de", "1"))
    # 2) processed tie -> English wins
    assert newer(f("2024-01-01", "en", "1"), f("2024-01-01", "de", "9"))
    assert not newer(f("2024-01-01", "de", "9"), f("2024-01-01", "en", "1"))
    # 3) processed + language tie (both non-en) -> higher filing_index wins,
    #    and the comparison is antisymmetric (order-independent dedup result)
    a, b = f("2024-01-01", "de", "2"), f("2024-01-01", "fr", "1")
    assert newer(a, b)
    assert not newer(b, a)
    # 4) both English tie -> still deterministic via filing_index
    a, b = f("2024-01-01", "en", "2"), f("2024-01-01", "en", "1")
    assert newer(a, b)
    assert not newer(b, a)


# SAP SE Legal Entity Identifier on filings.xbrl.org. If discovery returns no
# filings, verify/update this LEI (it is the only hard-coded discovery key).
_SAP_LEI = "529900D6BF99LW9R2E68"


@pytest.mark.live
def test_eu_live_discovery_extraction_and_anchoring_probe(tmp_path):
    """Spec 'verify early' check for EU (run manually — needs network).

    Discovers one SAP annual (ESEF) filing via xbrl-filings-api, downloads its
    xBRL-JSON (OIM), runs the extractor, and asserts (a) >=1 default-context
    primary-statement fact is extracted. It then PROBES open item (b): whether
    the per-filing xBRL-JSON exposes any anchoring linkbase data (extension->
    core). This is assert-or-WARN: the finding is printed, not asserted, because
    the whole point is answering the spec's question. filings.xbrl.org serves
    OIM facts only (concept/entity/period/unit dimensions); anchoring linkbases
    live in the taxonomy package, NOT the xBRL-JSON facts, so `_anchor` is
    expected to be ABSENT here — which is exactly the graceful-degradation path
    documented in eu.py (mapped_via_anchor stays all-False, coverage drops for
    extension-heavy filers, not fatal). If a future API/package change surfaces
    anchoring, this test prints it so Task 12c can wire it in.

    Uses the installed xbrl_filings_api surface (verified, not guessed):
      get_filings(filters={Entity.IDENTIFIER: <LEI>}, sort='-attributes.processed',
                  limit=N, flags=GET_ENTITY) -> FilingSet of Filing objects;
      Filing.reporting_date (period end), Filing.download('json', to_dir=...)
      writing to Filing.json_download_path.
    Deselected by the `live` marker (pytest.ini `-m "not live"`) by default.
    """
    from collections import Counter

    import xbrl_filings_api as xf
    from xbrl_filings_api.entity import Entity
    from xbrl_filings_api.scope_flag import ScopeFlag

    # (discovery) latest-processed SAP filings; dedup by picking the newest.
    fs = xf.get_filings(
        filters={Entity.IDENTIFIER: _SAP_LEI},
        sort="-attributes.processed", limit=5, flags=ScopeFlag.GET_ENTITY,
    )
    filings = list(fs)
    assert filings, f"no filings discovered for SAP LEI {_SAP_LEI} (verify LEI)"
    filing = filings[0]
    assert filing.reporting_date is not None, "filing has no reporting_date"

    # (download) fetch the OIM xBRL-JSON to a temp dir.
    filing.download("json", to_dir=str(tmp_path))
    assert filing.json_download_path, "json download path not set after download"
    oim = json.loads(Path(filing.json_download_path).read_text(encoding="utf-8"))
    assert "facts" in oim and oim["facts"], "downloaded OIM has no facts"

    # (own-period derivation) anchor to the filing's reporting date: own_instant
    # is that date; own_duration is the LONGEST default-context duration ending
    # on it (the full fiscal year, not an interim slice).
    rd = filing.reporting_date.isoformat()
    default_periods = [
        f["dimensions"].get("period", "")
        for f in oim["facts"].values()
        if isinstance(f.get("dimensions"), dict)
        and set(f["dimensions"]).issubset(
            {"concept", "entity", "period", "unit", "language"})
    ]
    durations_at_rd = [p for p in default_periods
                       if "/" in p and p.split("/")[1] == rd]
    assert durations_at_rd, f"no default-context duration ends at {rd}"
    own_duration = min(durations_at_rd, key=lambda p: p.split("/")[0])
    own_instant = rd

    facts = xbrl_json_to_facts(
        oim, entity_id=_SAP_LEI,
        entity_name=(filing.entity.name if filing.entity else "SAP SE"),
        fiscal_year=filing.reporting_date.year, filing_date=rd,
        source_filing_id=f"eu:{filing.filing_index}",
        is_amendment=False, own_duration=own_duration, own_instant=own_instant,
    )

    # (a) >=1 default-context primary-statement (core IFRS) fact extracted.
    validate_fact_frame(facts)
    core = facts[facts["concept"].astype(str).str.startswith("ifrs-full:")]
    assert len(core) >= 1, "no core ifrs-full: facts extracted"

    # (b) anchoring exposure probe (assert-or-warn): does any raw fact carry an
    # `_anchor` (or any non-standard dimension key hinting at anchoring)?
    anchored_raw = [k for k, f in oim["facts"].items()
                    if isinstance(f, dict) and "_anchor" in f]
    dim_keys = Counter()
    for f in oim["facts"].values():
        if isinstance(f.get("dimensions"), dict):
            dim_keys.update(f["dimensions"].keys())
    print(f"\n[EU anchoring probe] filing={filing.filing_index} "
          f"reporting_date={rd} facts_extracted={len(facts)} "
          f"core_facts={len(core)}")
    print(f"[EU anchoring probe] xBRL-JSON facts carrying '_anchor': "
          f"{len(anchored_raw)}")
    print(f"[EU anchoring probe] observed dimension keys: {dict(dim_keys)}")
    if not anchored_raw:
        print("[EU anchoring probe] FINDING: filings.xbrl.org xBRL-JSON does "
              "NOT expose anchoring in facts -> anchoring degrades gracefully "
              "(mapped_via_anchor all-False), per spec. Task 12c: anchoring "
              "would require parsing the taxonomy package linkbases, not the "
              "OIM facts.")
    else:
        print(f"[EU anchoring probe] FINDING: {len(anchored_raw)} anchored "
              "facts present -> Task 12c can wire anchoring promotion live.")
