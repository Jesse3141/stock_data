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


def test_fixture_roundtrip():
    # Hardening 4 (fixture must not be orphaned): load the on-disk fixture (same
    # content as _oim(); Task 13 replaces it with a real recording) and run the
    # full extraction path with the SAP meta.
    oim = json.loads(FIX.read_text(encoding="utf-8"))
    facts = xbrl_json_to_facts(
        oim, entity_id="SAP_LEI", entity_name="SAP SE", fiscal_year=2023,
        filing_date="2024-02-27", source_filing_id="eu:SAP-2023",
        is_amendment=False, own_duration="2023-01-01/2023-12-31",
        own_instant="2023-12-31",
    )
    assert list(facts.columns) == FACT_COLUMNS
    validate_fact_frame(facts)
    # f2 (dimensional) and f4 (prior-year) dropped; Revenue + Assets survive.
    assert len(facts) == 2
    assert set(facts["concept"]) == {"ifrs-full:Revenue", "ifrs-full:Assets"}
