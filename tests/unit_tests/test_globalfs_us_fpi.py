"""Unit tests for foreign-private-issuer (20-F/40-F) support in the US bridge.

Fully mocked / no network / no secfsdstools data on disk: synthetic
secfsdstools-joined-shape fixtures only (same convention as
test_globalfs_us_adapter.py). Covers per-row taxonomy derivation from the
num_df 'version' column (us-gaap vs ifrs), dominant-currency selection for
non-USD FPI filers (Nutrien CAD, Suncor CAD, Toyota JPY, ASML EUR), the
20-F/40-F forms_filter wiring, and the fail-loud CLI/classification behavior.
"""
import pandas as pd
import pytest

from src.globalfs.adapters.us import joined_to_facts
from src.globalfs.schema import FACT_COLUMNS, empty_fact_frame, validate_fact_frame


def _row(**kw):
    base = dict(cik=999999, coreg="", form="20-F", fy=2020, fp="FY",
                filed="20210301", name="FPI CORP", segments="")
    base.update(kw)
    return base


def test_ifrs_version_prefixes_concept_and_sets_ifrs_standard():
    joined = pd.DataFrame([
        _row(adsh="0001-fpi-2020", tag="Assets", value=1000.0, report="BS",
             qtrs=0, ddate="20201231", uom="EUR", version="ifrs/2020"),
        _row(adsh="0001-fpi-2020", tag="Revenue", value=500.0, report="IS",
             qtrs=4, ddate="20201231", uom="EUR", version="ifrs/2020"),
    ])
    facts = joined_to_facts(joined)
    validate_fact_frame(facts)
    assert set(facts["concept"]) == {"ifrs-full:Assets", "ifrs-full:Revenue"}
    assert (facts["accounting_standard"] == "IFRS").all()


def test_us_gaap_version_keeps_bare_concept_and_us_gaap_standard():
    joined = pd.DataFrame([
        _row(adsh="0002-fpi-2023", tag="Assets", value=2000.0, report="BS",
             qtrs=0, ddate="20231231", uom="USD", version="us-gaap/2023"),
        _row(adsh="0002-fpi-2023", tag="Revenues", value=900.0, report="IS",
             qtrs=4, ddate="20231231", uom="USD", version="us-gaap/2023"),
    ])
    facts = joined_to_facts(joined)
    validate_fact_frame(facts)
    assert set(facts["concept"]) == {"Assets", "Revenues"}
    assert (facts["accounting_standard"] == "US-GAAP").all()


def test_toyota_style_mixed_currency_keeps_dominant_drops_minority():
    """JPY-dominant filing carrying a couple of USD convenience-translation
    rows (real case: Toyota FY2011-12 20-F). USDOnlyRawFilter is no longer
    applied upstream, so both currencies survive into this frame; the adapter
    must pick JPY (more rows) and drop the USD decoys, warning once."""
    adsh = "0003-toyota-2012"
    joined = pd.DataFrame([
        _row(adsh=adsh, tag="Assets", value=30_000_000.0, report="BS", qtrs=0,
             ddate="20120331", uom="JPY", version="us-gaap/2011"),
        _row(adsh=adsh, tag="Liabilities", value=20_000_000.0, report="BS",
             qtrs=0, ddate="20120331", uom="JPY", version="us-gaap/2011"),
        _row(adsh=adsh, tag="StockholdersEquity", value=10_000_000.0,
             report="BS", qtrs=0, ddate="20120331", uom="JPY",
             version="us-gaap/2011"),
        _row(adsh=adsh, tag="Revenues", value=18_000_000.0, report="IS",
             qtrs=4, ddate="20120331", uom="JPY", version="us-gaap/2011"),
        # USD convenience-translation decoys: same tags, different values
        _row(adsh=adsh, tag="Assets", value=375_000.0, report="BS", qtrs=0,
             ddate="20120331", uom="USD", version="us-gaap/2011"),
        _row(adsh=adsh, tag="Revenues", value=225_000.0, report="IS", qtrs=4,
             ddate="20120331", uom="USD", version="us-gaap/2011"),
    ])
    with pytest.warns(UserWarning, match="multiple monetary currencies"):
        facts = joined_to_facts(joined)
    validate_fact_frame(facts)
    assert len(facts) == 4                       # the two USD decoys dropped
    assert set(facts["currency"]) == {"JPY"}
    assert facts.loc[facts["concept"] == "Assets", "value"].iloc[0] == 30_000_000.0


def test_srt_version_treated_as_us_gaap_bare_tag():
    """srt (SEC Reporting Taxonomy) is the official us-gaap companion used by
    financial-sector filers (real case: Arch Capital and five other S&P 500
    financials failed ingest on it). Bare tag, US-GAAP standard."""
    joined = pd.DataFrame([
        _row(adsh="0005-insurer", tag="Assets", value=5000.0, report="BS",
             qtrs=0, ddate="20231231", uom="USD", version="us-gaap/2023"),
        _row(adsh="0005-insurer", tag="MalpracticeInsuranceAnnualCoverageLimit",
             value=100.0, report="BS", qtrs=0, ddate="20231231", uom="USD",
             version="srt/2023"),
        _row(adsh="0005-insurer", tag="SupplementalDeferredPurchasePrice",
             value=50.0, report="BS", qtrs=0, ddate="20231231", uom="USD",
             version="srt-sup/2023"),
        _row(adsh="0005-insurer", tag="EntityCommonStockSharesOutstanding",
             value=1000.0, report="BS", qtrs=0, ddate="20231231", uom="USD",
             version="dei/2023"),
    ])
    facts = joined_to_facts(joined)
    validate_fact_frame(facts)
    assert "MalpracticeInsuranceAnnualCoverageLimit" in set(facts["concept"])
    assert (facts["accounting_standard"] == "US-GAAP").all()
    assert len(facts) == 4                     # srt-sup + dei rows kept, bare


def test_unknown_version_family_raises_value_error():
    joined = pd.DataFrame([
        _row(adsh="0004-unknown", tag="Assets", value=1.0, report="BS",
             qtrs=0, ddate="20201231", uom="USD", version="bogus-taxo/2020"),
    ])
    with pytest.raises(ValueError, match="unknown taxonomy family"):
        joined_to_facts(joined)


def test_extract_facts_for_cik_requests_fpi_forms(monkeypatch):
    """20-F/40-F must be in the collector's forms_filter, and
    default_postloadfilter (which bundles USDOnlyRawFilter) must NOT be used."""
    import secfsdstools.e_collector.companycollecting as cc_mod
    from src.globalfs.adapters.us import USAdapter

    captured = {}

    empty_pre_num = pd.DataFrame(columns=[
        "adsh", "tag", "version", "coreg", "ddate", "qtrs", "uom",
        "segments", "value", "stmt",
    ])
    empty_sub = pd.DataFrame(columns=["adsh", "cik", "name", "form", "fy", "fp", "filed"])

    class _FakeJoined:
        def get_pre_num_copy(self):
            return empty_pre_num.copy()

        def get_sub_copy(self):
            return empty_sub.copy()

    class _FakeRaw:
        def __getitem__(self, _filter):
            return self          # ReportPeriod/MainCoreg/OfficialTagsOnly chain, no-ops

        def join(self):
            return _FakeJoined()

    class _FakeCollector:
        def collect(self):
            return _FakeRaw()

    def fake_get_company_collector(**kwargs):
        captured.update(kwargs)
        return _FakeCollector()

    monkeypatch.setattr(cc_mod.CompanyReportCollector, "get_company_collector",
                        fake_get_company_collector)

    facts = USAdapter().extract_facts_for_cik(999999)
    assert list(facts.columns) == FACT_COLUMNS
    assert captured["forms_filter"] == ["10-K", "20-F", "40-F"]
    assert captured["ciks"] == [999999]


def test_classify_error_empty_data_message_beats_valueerror_class():
    from src.globalfs.cli import _classify_error
    # the real secfsdstools message for a CIK with zero matching reports
    assert _classify_error(ValueError("No objects to concatenate")) == "empty_data"
    assert _classify_error(ValueError("no report found for cik 999999")) == "empty_data"


def test_classify_error_other_valueerror_is_validation():
    from src.globalfs.cli import _classify_error
    assert _classify_error(ValueError("value column is not numeric")) == "validation"


def test_ingest_us_zero_facts_records_empty_not_ok(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr("src.globalfs.storage.DATA_ROOT", tmp_path)
    from src.globalfs import cli, registry
    from src.globalfs.adapters import us as us_mod
    from src.globalfs.state import IngestState

    reg = pd.DataFrame({"market": ["us"], "local_id": [999999], "name": ["FPI CORP"]})
    monkeypatch.setattr(registry, "load_registry", lambda: reg)
    monkeypatch.setattr(us_mod.USAdapter, "extract_facts_for_cik",
                        lambda self, cik: empty_fact_frame())

    cli._ingest_us((2020, 2024))

    st = IngestState("us")
    assert st.outcome_counts().get("empty") == 1
    assert st.outcome_counts().get("ok") is None
    assert st.should_skip("999999")
    out = capsys.readouterr().out
    assert "[us] cik=999999 empty" in out
