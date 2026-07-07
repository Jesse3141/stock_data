"""Unit tests for the entity registry."""
import pandas as pd
import pytest

from src.globalfs import registry


def test_registry_columns():
    assert registry.REGISTRY_COLUMNS == [
        "global_id", "market", "local_id", "name", "ticker",
        "sector_code", "sector_scheme",
    ]


def test_make_global_id():
    assert registry.make_global_id("kr", "00126380") == "kr:00126380"
    assert registry.make_global_id("us", 320193) == "us:320193"


def test_append_entities_dedups_on_global_id(tmp_path):
    path = tmp_path / "global_companies.csv"
    a = pd.DataFrame([{"global_id": "kr:1", "market": "kr", "local_id": "1",
                       "name": "A", "ticker": "", "sector_code": "K64",
                       "sector_scheme": "KSIC"}])
    registry.append_entities(a, path=path)
    registry.append_entities(a, path=path)  # duplicate
    out = pd.read_csv(path, dtype=str)
    assert len(out) == 1


def test_append_entities_dedups_within_single_df(tmp_path):
    path = tmp_path / "global_companies.csv"
    df = pd.DataFrame([
        {"global_id": "kr:1", "market": "kr", "local_id": "1", "name": "First",
         "ticker": "", "sector_code": "", "sector_scheme": ""},
        {"global_id": "kr:1", "market": "kr", "local_id": "1", "name": "Second",
         "ticker": "", "sector_code": "", "sector_scheme": ""},
    ])
    registry.append_entities(df, path=path)
    out = pd.read_csv(path, dtype=str)
    assert len(out) == 1
    assert out.loc[0, "name"] == "First"  # first wins


def test_append_entities_writes_nan_as_empty(tmp_path):
    # NaN/None cells must round-trip as empty, never literal "nan"/"None".
    path = tmp_path / "global_companies.csv"
    df = pd.DataFrame([{"global_id": "kr:1", "market": "kr", "local_id": "1",
                        "name": "A", "ticker": None, "sector_code": float("nan"),
                        "sector_scheme": ""}])
    registry.append_entities(df, path=path)
    out = pd.read_csv(path, dtype=str, keep_default_na=False)
    assert out.loc[0, "ticker"] == ""
    assert out.loc[0, "sector_code"] == ""


def test_load_universe_filters_by_id_list(tmp_path):
    path = tmp_path / "global_companies.csv"
    df = pd.DataFrame([
        {"global_id": "kr:1", "market": "kr", "local_id": "1", "name": "A",
         "ticker": "", "sector_code": "", "sector_scheme": ""},
        {"global_id": "kr:2", "market": "kr", "local_id": "2", "name": "B",
         "ticker": "", "sector_code": "", "sector_scheme": ""},
    ])
    registry.append_entities(df, path=path)
    uni = registry.load_universe(["kr:2"], registry_path=path)
    assert list(uni["global_id"]) == ["kr:2"]


def test_load_universe_file_reads_named_id_list(tmp_path):
    # Universe file format: knowledge/universes/<name>.csv with ONE column
    # `global_id`, one id per row. Comments/blank rows are not supported.
    reg_path = tmp_path / "global_companies.csv"
    registry.append_entities(pd.DataFrame([
        {"global_id": "kr:1", "market": "kr", "local_id": "1", "name": "A",
         "ticker": "", "sector_code": "", "sector_scheme": ""},
        {"global_id": "kr:2", "market": "kr", "local_id": "2", "name": "B",
         "ticker": "", "sector_code": "", "sector_scheme": ""},
    ]), path=reg_path)
    uni_dir = tmp_path / "universes"
    uni_dir.mkdir()
    (uni_dir / "kospi_large.csv").write_text("global_id\nkr:2\n")
    uni = registry.load_universe_file("kospi_large", universes_dir=uni_dir,
                                      registry_path=reg_path)
    assert list(uni["global_id"]) == ["kr:2"]


def test_load_universe_file_missing_raises(tmp_path):
    with pytest.raises(FileNotFoundError, match="no_such"):
        registry.load_universe_file("no_such", universes_dir=tmp_path)
