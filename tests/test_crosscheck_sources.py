"""双源对照：只比对日收益，价格水平不同不算差异。"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pandas as pd
import pytest


def _load_script():
    path = Path(__file__).resolve().parents[1] / "scripts" / "crosscheck_sources.py"
    spec = importlib.util.spec_from_file_location("crosscheck_sources", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_identical_series_has_zero_diff():
    mod = _load_script()
    idx = pd.to_datetime(["2024-01-02", "2024-01-03", "2024-01-04", "2024-01-05"])
    s = pd.Series([1.0, 1.1, 1.05, 1.2], index=idx)
    out = mod.compare(s, s)
    assert out["overlap_days"] == 4
    assert out["max_abs_ret_diff"] == 0.0
    assert out["corr_daily_ret"] == pytest.approx(1.0)


def test_level_offset_does_not_create_diff():
    """两源价格水平不同（不同起点或复权锚），日收益必须一致。"""
    mod = _load_script()
    idx = pd.to_datetime(["2024-01-02", "2024-01-03", "2024-01-04", "2024-01-05"])
    a = pd.Series([1.0, 1.1, 1.05, 1.2], index=idx)
    out = mod.compare(a, a * 10.0)
    assert out["max_abs_ret_diff"] < 1e-12


def test_missing_days_are_dropped_not_filled():
    mod = _load_script()
    a = pd.Series([1.0, 1.1, 1.21],
                  index=pd.to_datetime(["2024-01-02", "2024-01-03", "2024-01-04"]))
    b = pd.Series([1.0, 1.21], index=pd.to_datetime(["2024-01-02", "2024-01-04"]))
    out = mod.compare(a, b)
    assert out["overlap_days"] == 2


def test_reports_worst_day_and_annualized_gap():
    """单日收益差最大的一天要能定位到具体日期，年化差按 ts − yh 定符号。"""
    mod = _load_script()
    idx = pd.to_datetime(["2024-01-02", "2024-01-03", "2024-01-04"])
    a = pd.Series([1.0, 1.1, 1.1], index=idx)
    b = pd.Series([1.0, 1.1, 1.32], index=idx)
    out = mod.compare(a, b)
    assert out["max_abs_ret_diff_date"] == "2024-01-04"
    assert out["max_abs_ret_diff"] == pytest.approx(abs(1.32 / 1.1 - 1.0))
    assert out["ann_ret_diff"] < 0


def test_load_yahoo_close_reads_bronze_contract(tmp_path):
    mod = _load_script()
    path = tmp_path / "bars.parquet"
    pd.DataFrame({
        "ticker": ["513100.SS", "513100.SS"],
        "ts": pd.to_datetime(["2024-01-02", "2024-01-03"]),
        "close": [1.0, 1.1],
    }).to_parquet(path, index=False)
    s = mod.load_yahoo_close("513100.SS", path)
    assert list(s.index.date.astype(str)) == ["2024-01-02", "2024-01-03"]
    assert float(s.iloc[-1]) == pytest.approx(1.1)
