"""Unit tests for the yfinance latest-close price feed.

All yfinance access is mocked — zero real network calls. `fetch_prices` takes
an injectable `quote` callable (defaults to the live yfinance path), so tests
never import/monkeypatch yfinance internals directly; they just supply a fake
`quote`.
"""
import pandas as pd
import pytest

from src.globalfs import prices


# --------------------------------------------------------------------------- #
# yf_symbols: market -> yfinance symbol suffix mapping
# --------------------------------------------------------------------------- #
def test_yf_symbols_us_is_bare_ticker():
    assert prices.yf_symbols("us", "AAPL") == ["AAPL"]


def test_yf_symbols_jp_appends_dot_t():
    assert prices.yf_symbols("jp", "7203") == ["7203.T"]


def test_yf_symbols_kr_tries_kospi_then_kosdaq():
    assert prices.yf_symbols("kr", "005930") == ["005930.KS", "005930.KQ"]


def test_yf_symbols_eu_unsupported_returns_empty():
    # Registry ticker doesn't encode the exchange for EU listings, so no
    # reliable symbol can be built.
    assert prices.yf_symbols("eu", "SOMELEI") == []


def test_yf_symbols_blank_ticker_returns_empty():
    assert prices.yf_symbols("us", "") == []
    assert prices.yf_symbols("us", None) == []


def test_yf_symbols_unknown_market_returns_empty():
    assert prices.yf_symbols("mars", "XYZ") == []


def test_yf_symbols_market_case_and_whitespace_insensitive():
    assert prices.yf_symbols(" US ", " aapl ") == ["aapl"]


# --------------------------------------------------------------------------- #
# fetch_prices: registry-shaped frame in -> price frame keyed by global_id out
# --------------------------------------------------------------------------- #
def _entities():
    return pd.DataFrame([
        {"global_id": "us:320193", "market": "us", "local_id": "320193",
         "name": "APPLE INC", "ticker": "AAPL", "sector_code": "3571",
         "sector_scheme": "SIC"},
        {"global_id": "jp:E02144", "market": "jp", "local_id": "E02144",
         "name": "TOYOTA", "ticker": "7203", "sector_code": "",
         "sector_scheme": ""},
        {"global_id": "eu:LEI1", "market": "eu", "local_id": "LEI1",
         "name": "SOME EU CO", "ticker": "", "sector_code": "",
         "sector_scheme": ""},
    ])


def test_fetch_prices_returns_expected_columns_and_rows():
    def fake_quote(symbol):
        return {"price": 123.45, "currency": "USD", "market_cap": 2e12,
                "as_of_date": "2026-07-10"}

    out = prices.fetch_prices(_entities(), quote=fake_quote)
    assert list(out.columns) == prices.PRICE_COLUMNS
    # EU row has no ticker -> no yfinance symbol -> skipped entirely.
    assert set(out["global_id"]) == {"us:320193", "jp:E02144"}


def test_fetch_prices_maps_symbol_and_fields_per_row():
    def fake_quote(symbol):
        return {"price": 100.0, "currency": "USD", "market_cap": 1.0,
                "as_of_date": "2026-07-10"}

    out = prices.fetch_prices(_entities(), quote=fake_quote)
    row = out[out["global_id"] == "us:320193"].iloc[0]
    assert row["ticker"] == "AAPL"
    assert row["yf_symbol"] == "AAPL"
    assert row["price"] == 100.0
    assert row["currency"] == "USD"
    assert row["market_cap"] == 1.0
    assert row["as_of_date"] == "2026-07-10"

    jp_row = out[out["global_id"] == "jp:E02144"].iloc[0]
    assert jp_row["yf_symbol"] == "7203.T"


def test_fetch_prices_isolates_per_ticker_failures():
    # One bad symbol must not abort the whole batch: AAPL succeeds, 7203.T
    # raises -> jp row is skipped, us row still comes back.
    def fake_quote(symbol):
        if symbol == "AAPL":
            return {"price": 100.0, "currency": "USD", "market_cap": None,
                    "as_of_date": "2026-07-10"}
        raise ValueError(f"no data for {symbol!r}")

    out = prices.fetch_prices(_entities(), quote=fake_quote)
    assert list(out["global_id"]) == ["us:320193"]


def test_fetch_prices_kr_falls_back_from_kospi_to_kosdaq():
    entities = pd.DataFrame([
        {"global_id": "kr:1", "market": "kr", "local_id": "1", "name": "A",
         "ticker": "005930", "sector_code": "", "sector_scheme": ""},
    ])
    tried = []

    def fake_quote(symbol):
        tried.append(symbol)
        if symbol.endswith(".KS"):
            raise ValueError("no data on KOSPI")
        return {"price": 50.0, "currency": "KRW", "market_cap": None,
                "as_of_date": "2026-07-10"}

    out = prices.fetch_prices(entities, quote=fake_quote)
    assert tried == ["005930.KS", "005930.KQ"]
    assert out.iloc[0]["yf_symbol"] == "005930.KQ"
    assert out.iloc[0]["price"] == 50.0


def test_fetch_prices_empty_entities_returns_empty_frame():
    out = prices.fetch_prices(pd.DataFrame(columns=[
        "global_id", "market", "local_id", "name", "ticker",
        "sector_code", "sector_scheme"]), quote=lambda s: {})
    assert out.empty
    assert list(out.columns) == prices.PRICE_COLUMNS


# --------------------------------------------------------------------------- #
# save_prices / load_prices roundtrip
# --------------------------------------------------------------------------- #
def test_save_and_load_prices_roundtrip(tmp_path):
    path = tmp_path / "prices.parquet"
    df = pd.DataFrame([
        {"global_id": "us:320193", "ticker": "AAPL", "yf_symbol": "AAPL",
         "price": 100.0, "currency": "USD", "market_cap": 1.0,
         "as_of_date": "2026-07-10"},
    ], columns=prices.PRICE_COLUMNS)
    out_path = prices.save_prices(df, path=path)
    assert out_path == path
    assert path.exists()

    loaded = prices.load_prices(path)
    assert list(loaded.columns) == prices.PRICE_COLUMNS
    assert loaded.iloc[0]["global_id"] == "us:320193"
    assert loaded.iloc[0]["price"] == 100.0


def test_save_prices_creates_parent_directories(tmp_path):
    path = tmp_path / "nested" / "dir" / "prices.parquet"
    df = pd.DataFrame([], columns=prices.PRICE_COLUMNS)
    prices.save_prices(df, path=path)
    assert path.exists()


def test_load_prices_missing_file_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        prices.load_prices(tmp_path / "no_such.parquet")


# --------------------------------------------------------------------------- #
# get_price: cache hit / miss / no-cache — must never touch the network
# --------------------------------------------------------------------------- #
def test_get_price_hit(tmp_path):
    path = tmp_path / "prices.parquet"
    df = pd.DataFrame([
        {"global_id": "us:320193", "ticker": "AAPL", "yf_symbol": "AAPL",
         "price": 100.0, "currency": "USD", "market_cap": 1.0,
         "as_of_date": "2026-07-10"},
    ], columns=prices.PRICE_COLUMNS)
    prices.save_prices(df, path=path)

    rec = prices.get_price("us:320193", prices_path=path)
    assert rec is not None
    assert rec["price"] == 100.0
    assert rec["currency"] == "USD"


def test_get_price_miss_in_populated_cache(tmp_path):
    path = tmp_path / "prices.parquet"
    df = pd.DataFrame([
        {"global_id": "us:320193", "ticker": "AAPL", "yf_symbol": "AAPL",
         "price": 100.0, "currency": "USD", "market_cap": 1.0,
         "as_of_date": "2026-07-10"},
    ], columns=prices.PRICE_COLUMNS)
    prices.save_prices(df, path=path)

    assert prices.get_price("jp:E02144", prices_path=path) is None


def test_get_price_no_cache_file_returns_none(tmp_path):
    assert prices.get_price("us:320193", prices_path=tmp_path / "absent.parquet") is None


# --------------------------------------------------------------------------- #
# select_entities: registry / universe narrowing (thin wrapper over registry)
# --------------------------------------------------------------------------- #
def test_select_entities_filters_by_market(tmp_path):
    from src.globalfs import registry
    reg_path = tmp_path / "global_companies.csv"
    registry.append_entities(pd.DataFrame([
        {"global_id": "us:1", "market": "us", "local_id": "1", "name": "A",
         "ticker": "AAA", "sector_code": "", "sector_scheme": ""},
        {"global_id": "jp:1", "market": "jp", "local_id": "1", "name": "B",
         "ticker": "1111", "sector_code": "", "sector_scheme": ""},
    ]), path=reg_path)

    out = prices.select_entities(market="us", registry_path=reg_path)
    assert list(out["global_id"]) == ["us:1"]


def test_select_entities_uses_universe_file(tmp_path, monkeypatch):
    from src.globalfs import registry
    reg_path = tmp_path / "global_companies.csv"
    registry.append_entities(pd.DataFrame([
        {"global_id": "us:1", "market": "us", "local_id": "1", "name": "A",
         "ticker": "AAA", "sector_code": "", "sector_scheme": ""},
        {"global_id": "us:2", "market": "us", "local_id": "2", "name": "B",
         "ticker": "BBB", "sector_code": "", "sector_scheme": ""},
    ]), path=reg_path)
    uni_dir = tmp_path / "universes"
    uni_dir.mkdir()
    (uni_dir / "small.csv").write_text("global_id\nus:2\n")
    # select_entities() only exposes market/universe/registry_path — the
    # universes directory itself is registry.UNIVERSES_DIR, so redirect that.
    monkeypatch.setattr(registry, "UNIVERSES_DIR", uni_dir)

    out = prices.select_entities(universe="small", registry_path=reg_path)
    assert list(out["global_id"]) == ["us:2"]


# --------------------------------------------------------------------------- #
# attach_prices (query.py): offline left-join over the cache
# --------------------------------------------------------------------------- #
def test_attach_prices_left_join_adds_yf_columns(tmp_path):
    from src.globalfs import query

    price_path = tmp_path / "prices.parquet"
    pdf = pd.DataFrame([
        {"global_id": "us:320193", "ticker": "AAPL", "yf_symbol": "AAPL",
         "price": 210.5, "currency": "USD", "market_cap": 3e12,
         "as_of_date": "2026-07-10"},
    ], columns=prices.PRICE_COLUMNS)
    prices.save_prices(pdf, path=price_path)

    df = pd.DataFrame([
        {"market": "us", "entity_id": "320193", "entity_name": "APPLE INC"},
        {"market": "jp", "entity_id": "E02144", "entity_name": "TOYOTA"},
    ])
    out = query.attach_prices(df, prices_path=price_path)

    assert "yf_price" in out.columns
    hit = out[out["entity_id"] == "320193"].iloc[0]
    assert hit["yf_price"] == 210.5
    assert hit["yf_currency"] == "USD"
    assert hit["yf_market_cap"] == 3e12
    assert hit["yf_as_of"] == "2026-07-10"

    miss = out[out["entity_id"] == "E02144"].iloc[0]
    assert pd.isna(miss["yf_price"])


def test_attach_prices_no_cache_file_is_noop(tmp_path):
    from src.globalfs import query

    df = pd.DataFrame([{"market": "us", "entity_id": "320193"}])
    out = query.attach_prices(df, prices_path=tmp_path / "absent.parquet")
    # Unchanged frame: no yf_* columns added, no network/cache access attempted.
    pd.testing.assert_frame_equal(out, df)


def test_attach_prices_empty_frame_is_noop(tmp_path):
    from src.globalfs import query

    price_path = tmp_path / "prices.parquet"
    prices.save_prices(pd.DataFrame([], columns=prices.PRICE_COLUMNS), path=price_path)

    df = pd.DataFrame(columns=["market", "entity_id"])
    out = query.attach_prices(df, prices_path=price_path)
    assert out.empty


# --------------------------------------------------------------------------- #
# CLI wiring: `prices` subcommand must actually dispatch to prices.py
# --------------------------------------------------------------------------- #
def test_cli_prices_invokes_fetch_and_save(monkeypatch, capsys):
    import src.globalfs.prices as prices_mod
    from src.globalfs.cli import main

    calls = {}

    def fake_select_entities(market=None, universe=None, registry_path=None):
        calls["select"] = (market, universe)
        return pd.DataFrame([{"global_id": "us:1"}])

    def fake_fetch_prices(entities, **kw):
        calls["fetch"] = len(entities)
        return pd.DataFrame([{"global_id": "us:1", "price": 1.0}])

    def fake_save_prices(df, path=None):
        calls["save"] = (len(df), path)
        return path or prices_mod.DEFAULT_PRICES_PATH

    monkeypatch.setattr(prices_mod, "select_entities", fake_select_entities)
    monkeypatch.setattr(prices_mod, "fetch_prices", fake_fetch_prices)
    monkeypatch.setattr(prices_mod, "save_prices", fake_save_prices)

    main(["prices", "--market", "us", "--out", "out.parquet"])

    assert calls["select"] == ("us", None)
    assert calls["fetch"] == 1
    assert calls["save"] == (1, "out.parquet")
    assert "wrote 1 price(s)" in capsys.readouterr().out


# --------------------------------------------------------------------------- #
# live smoke: real yfinance path for the US registry slice (run manually)
# --------------------------------------------------------------------------- #
@pytest.mark.live
def test_prices_live_us_smoke():
    """End-to-end against real yfinance for the US registry entities.

    Deselected by the `live` marker (pytest.ini `-m "not live"`) so CI/offline
    runs skip it. Proves the live `_quote` path returns sane, positive USD
    prices — Apple should be a plausible share price with a trillion-scale cap.
    Run: `pytest -m live tests/unit_tests/test_globalfs_prices.py`.
    """
    ents = prices.select_entities(market="us")
    assert len(ents) > 0, "no US entities in registry to price"

    out = prices.fetch_prices(ents)  # real network
    assert list(out.columns) == prices.PRICE_COLUMNS
    assert len(out) > 0

    # Every returned row must carry a positive price and a currency.
    assert (out["price"] > 0).all()
    assert out["currency"].notna().all()

    aapl = out[out["ticker"] == "AAPL"]
    assert len(aapl) == 1, "Apple missing from live US price fetch"
    row = aapl.iloc[0]
    assert row["yf_symbol"] == "AAPL"
    assert row["currency"] == "USD"
    assert 10 < row["price"] < 100_000        # a share price, not an index/typo
    assert row["market_cap"] > 1e11           # mega-cap, trillion-ish scale
