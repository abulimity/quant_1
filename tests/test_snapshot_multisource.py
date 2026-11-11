"""快照身份：只枚举进 warehouse 的源，补充源不换 run 身份。"""
from __future__ import annotations

from pathlib import Path

from etf_rotation.data import snapshot, sources


def _spec(tmp_path: Path, name: str, files: dict[str, bytes],
          feeds: bool) -> sources.SourceSpec:
    made = {k: tmp_path / f"{name}-{k}.parquet" for k in files}
    for k, body in files.items():
        made[k].write_bytes(body)
    return sources.SourceSpec(
        name=name, bars=made["bars"], symbols=made["symbols"], calendar=None,
        default_volume_unit="share", feeds_warehouse=feeds)


def test_non_feeding_yahoo_file_keeps_snapshot_id(tmp_path, monkeypatch):
    """抓一次 yahoo 不许换掉所有历史 run 的身份。"""
    ts = _spec(tmp_path, "tushare", {"bars": b"a", "symbols": b"b"}, feeds=True)
    yh = _spec(tmp_path, "yahoo", {"bars": b"c", "symbols": b"d"}, feeds=False)
    monkeypatch.setattr(sources, "all_sources", lambda: (ts,))
    without_yahoo = snapshot.data_snapshot_id()
    monkeypatch.setattr(sources, "all_sources", lambda: (ts, yh))
    assert snapshot.data_snapshot_id() == without_yahoo


def test_feeding_source_file_changes_snapshot_id(tmp_path, monkeypatch):
    """进主表的新源必须进快照，否则换数据不换 id。"""
    ts = _spec(tmp_path, "tushare", {"bars": b"a", "symbols": b"b"}, feeds=True)
    third = _spec(tmp_path, "third", {"bars": b"z", "symbols": b"y"}, feeds=True)
    monkeypatch.setattr(sources, "all_sources", lambda: (ts,))
    before = snapshot.data_snapshot_id()
    monkeypatch.setattr(sources, "all_sources", lambda: (ts, third))
    assert snapshot.data_snapshot_id() != before


def test_third_source_needs_no_snapshot_edit(tmp_path, monkeypatch):
    """加第三个进主表的源不需要改 snapshot.py，文件进 warehouse_inputs 就进快照。"""
    ts = _spec(tmp_path, "tushare", {"bars": b"a", "symbols": b"b"}, feeds=True)
    third = _spec(tmp_path, "third", {"bars": b"q", "symbols": b"w"}, feeds=True)
    monkeypatch.setattr(sources, "all_sources", lambda: (ts,))
    before = set(snapshot._snapshot_inputs())
    monkeypatch.setattr(sources, "all_sources", lambda: (ts, third))
    after = set(snapshot._snapshot_inputs())
    # 只断言增量，不断言总数：MANIFEST 是否存在取决于本机跑没跑过 curate
    assert after - before == {third.bars, third.symbols}
