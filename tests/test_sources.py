"""源注册表与 bronze 位置：加源只改一处，快照按 feeds_warehouse 分流。"""
from __future__ import annotations

import pytest

from etf_rotation.data import providers, sources


class _Fake:
    def __init__(self, name: str = "fake") -> None:
        self.name = name
    volume_unit = "share"

    def fetch_bars(self, tickers, start, end):
        return None

    def fetch_symbols(self, tickers=None):
        return None

    def fetch_calendar(self, start, end):
        return None


def test_register_and_get():
    providers.register(_Fake())
    assert "fake" in providers.available()
    assert providers.get("fake").name == "fake"


def test_register_duplicate_name_raises():
    providers.register(_Fake(name="dup"))
    with pytest.raises(ValueError, match="already registered"):
        providers.register(_Fake(name="dup"))


def test_get_unknown_name_lists_available():
    with pytest.raises(KeyError):
        providers.get("nope")


def test_all_sources_cover_tushare_and_yahoo():
    names = {s.name for s in sources.all_sources()}
    assert names == {"tushare", "yahoo"}


def test_only_tushare_feeds_warehouse():
    """yahoo 只做 bronze 补充，不进 warehouse，也不进数据快照。"""
    feeds = {s.name: s.feeds_warehouse for s in sources.all_sources()}
    assert feeds == {"tushare": True, "yahoo": False}


def test_source_lookup():
    assert sources.source("tushare").name == "tushare"


def test_bronze_files_only_existing_and_sorted(tmp_path, monkeypatch):
    a = tmp_path / "a.parquet"
    b = tmp_path / "b.parquet"
    a.write_bytes(b"x")
    b.write_bytes(b"y")
    spec = sources.SourceSpec(
        name="t", bars=a, symbols=b, calendar=None,
        default_volume_unit="lot", feeds_warehouse=True)
    missing = tmp_path / "missing.parquet"
    spec2 = sources.SourceSpec(
        name="u", bars=missing, symbols=missing, calendar=None,
        default_volume_unit="share", feeds_warehouse=False)
    monkeypatch.setattr(sources, "all_sources", lambda: (spec, spec2))
    assert [p.name for p in sources.bronze_files()] == ["a.parquet", "b.parquet"]


def test_warehouse_inputs_skip_non_feeding_source(tmp_path, monkeypatch):
    """非主表源的文件存在也不进快照输入，否则抓一次 yahoo 就换掉全部历史 run。"""
    ts = tmp_path / "ts.parquet"
    yh = tmp_path / "yh.parquet"
    ts.write_bytes(b"a")
    yh.write_bytes(b"b")
    spec_ts = sources.SourceSpec(
        name="tushare", bars=ts, symbols=ts, calendar=None,
        default_volume_unit="lot", feeds_warehouse=True)
    spec_yh = sources.SourceSpec(
        name="yahoo", bars=yh, symbols=yh, calendar=None,
        default_volume_unit="share", feeds_warehouse=False)
    monkeypatch.setattr(sources, "all_sources", lambda: (spec_ts, spec_yh))
    assert sources.bronze_files() == [ts, yh]
    assert sources.warehouse_inputs() == [ts]


def test_fetched_glob_is_evaluated_per_call(tmp_path, monkeypatch):
    """extra 里的 glob 每次调用都重新求值，同进程新落盘的文件也能进快照。"""
    fetched = tmp_path / "fetched"
    fetched.mkdir()
    monkeypatch.setattr(sources.paths, "FETCHED", fetched)
    before = sources.source("tushare")
    (fetched / "new.parquet").write_bytes(b"z")
    after = sources.source("tushare")
    assert fetched / "new.parquet" not in before.extra
    assert fetched / "new.parquet" in after.extra
