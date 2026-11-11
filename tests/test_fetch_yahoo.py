"""抓数脚本：不联网，验证落盘列、覆盖写与失败汇总。"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pandas as pd

from etf_rotation.data.providers import base


def _load_script():
    path = Path(__file__).resolve().parents[1] / "scripts" / "fetch_yahoo.py"
    spec = importlib.util.spec_from_file_location("fetch_yahoo", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _Stub:
    name = "yahoo"
    volume_unit = "share"

    def __init__(self, rows: int = 1, fail: bool = False) -> None:
        self.rows = rows
        self.fail = fail

    def fetch_bars(self, tickers, start, end):
        idx = list(range(self.rows))
        out = pd.DataFrame({
            "ticker": ["SPY"] * self.rows,
            "ts": pd.to_datetime(["2024-01-02"] * self.rows),
            "open": [1.0] * self.rows, "high": [1.0] * self.rows,
            "low": [1.0] * self.rows, "close": [1.0] * self.rows,
            "volume": [1.0] * self.rows, "amount": [1.0] * self.rows,
            "adj_factor": [1.0] * self.rows,
            "currency": ["USD"] * self.rows, "exchange": ["XNYS"] * self.rows,
            "calendar": ["US"] * self.rows,
        })
        # 模拟重复行：validate_bars 会拒绝
        if self.fail:
            return pd.concat([out, out], ignore_index=True)
        return out.drop(index=idx[1:])

    def fetch_symbols(self, tickers=None):
        return pd.DataFrame({
            "ticker": ["SPY"], "name": ["SPDR S&P 500"],
            "currency": ["USD"], "exchange": ["XNYS"], "calendar": ["US"],
            "listed_on": pd.to_datetime(["1993-01-22"]),
            "volume_unit": ["share"],
        })


def test_writes_contract_columns(tmp_path, monkeypatch):
    mod = _load_script()
    monkeypatch.setattr(mod, "_provider", lambda: _Stub())
    mod.main(["2024-01-02", "2024-01-03", "--out", str(tmp_path)])
    bars = pd.read_parquet(tmp_path / "bars_daily.parquet")
    syms = pd.read_parquet(tmp_path / "symbols.parquet")
    assert list(bars.columns) == list(base.BAR_COLUMNS)
    assert list(syms.columns) == list(base.SYMBOL_COLUMNS)
    assert set(bars["calendar"]) == {"US"}


def test_rerun_overwrites_instead_of_appending(tmp_path, monkeypatch):
    mod = _load_script()
    monkeypatch.setattr(mod, "_provider", lambda: _Stub())
    mod.main(["2024-01-02", "2024-01-03", "--out", str(tmp_path)])
    mod.main(["2024-01-02", "2024-01-03", "--out", str(tmp_path)])
    bars = pd.read_parquet(tmp_path / "bars_daily.parquet")
    assert len(bars) == 1


def test_duplicate_rows_exit_nonzero(tmp_path, monkeypatch):
    """重复 (ticker, ts) 必须硬失败，不能写进 bronze。"""
    mod = _load_script()
    monkeypatch.setattr(mod, "_provider", lambda: _Stub(fail=True))
    code = mod.main(["2024-01-02", "2024-01-03", "--out", str(tmp_path)])
    assert code == 1
