"""yahoo provider：不打网络，只验证形状、换算与重试。"""
from __future__ import annotations

import pandas as pd
import pytest

from etf_rotation.data.providers import base, yahoo


def _raw(close=16.94, adj=15.10, volume=211687554.0, idx=None):
    idx = idx if idx is not None else pd.to_datetime(["2024-01-02", "2024-01-03"])
    return pd.DataFrame({
        "Open": [17.28, 16.72], "High": [17.40, 16.90],
        "Low": [16.90, 16.70], "Close": [close, close],
        "Adj Close": [adj, adj], "Volume": [volume, volume],
    }, index=idx)


def test_classify_ticker_us_hk_cn():
    assert yahoo.classify_ticker("SPY") == ("XNYS", "US", "USD")
    assert yahoo.classify_ticker("2800.HK") == ("XHKG", "HK", "HKD")
    assert yahoo.classify_ticker("513100.SS") == ("XSHG", "CN", "CNY")


def test_classify_ticker_rejects_unknown_suffix():
    with pytest.raises(ValueError, match="unsupported ticker suffix"):
        yahoo.classify_ticker("XYZ.AX")


def test_bars_from_raw_converts_adj_close_ratio_to_factor():
    """adj_factor = Adj Close / Close，复权价由 curate 用同一比例还原。"""
    out = yahoo.bars_from_raw("2800.HK", _raw(), volume_unit="share")
    assert list(out.columns) == list(base.BAR_COLUMNS)
    assert out.loc[0, "adj_factor"] == pytest.approx(15.10 / 16.94)
    assert out.loc[0, "currency"] == "HKD"
    assert out.loc[0, "amount"] == pytest.approx(16.94 * 211687554.0)


def test_bars_from_raw_normalizes_tz_index():
    """Ticker.history 的港股索引带 Asia/Hong_Kong，必须转成 naive 日期。"""
    idx = pd.DatetimeIndex(
        pd.to_datetime(["2024-01-02", "2024-01-03"]).tz_localize("Asia/Hong_Kong"))
    out = yahoo.bars_from_raw("2800.HK", _raw(idx=idx), volume_unit="share")
    assert out["ts"].dt.tz is None
    assert out.loc[0, "ts"] == pd.Timestamp("2024-01-02")


def test_bars_from_raw_fills_missing_adj_close_with_one():
    """Adj Close 全 NaN 的新上市标的：因子兜底 1.0，不许留 NaN。"""
    raw = _raw()
    raw["Adj Close"] = float("nan")
    out = yahoo.bars_from_raw("SPY", raw, volume_unit="share")
    assert list(out["adj_factor"]) == [1.0, 1.0]


def test_bars_from_raw_survives_zero_close():
    """Close 为 0 时 Adj Close / Close 是 inf，必须落回 1.0 并通过校验。"""
    raw = _raw()
    raw["Close"] = 0.0
    raw["Adj Close"] = 0.0
    out = yahoo.bars_from_raw("SPY", raw, volume_unit="share")
    assert list(out["adj_factor"]) == [1.0, 1.0]
    base.validate_bars(out)


def test_fetch_bars_retries_on_rate_limit(monkeypatch):
    calls = {"n": 0}

    def flaky(ticker, start, end):
        calls["n"] += 1
        if calls["n"] < 3:
            raise yahoo.YFRateLimitError()
        return _raw()

    monkeypatch.setattr(yahoo, "_fetch_raw", flaky)
    monkeypatch.setattr(yahoo.time, "sleep", lambda s: None)
    yahoo.YahooProvider().fetch_bars(["SPY"], "2024-01-02", "2024-01-03")
    assert calls["n"] == 3


def test_fetch_bars_retries_on_empty_result_then_gives_up(monkeypatch):
    """history 默认 raise_errors=False，限速也表现为空表，空表必须当可重试探子。"""
    calls = {"n": 0}

    def always_empty(ticker, start, end):
        calls["n"] += 1
        return _raw().iloc[0:0]

    monkeypatch.setattr(yahoo, "_fetch_raw", always_empty)
    monkeypatch.setattr(yahoo.time, "sleep", lambda s: None)
    out = yahoo.YahooProvider().fetch_bars(["SPY"], "2024-01-02", "2024-01-03")
    assert calls["n"] == yahoo.MAX_ATTEMPTS
    assert list(out.columns) == list(base.BAR_COLUMNS)
    assert out.empty


def test_fetch_symbols_falls_back_to_ticker_name(monkeypatch):
    """get_info 失败时返回单键字典，不抛异常，名字要退回 ticker。"""
    monkeypatch.setattr(yahoo, "_get_info", lambda t: {})
    out = yahoo.YahooProvider().fetch_symbols(["SPY"])
    assert list(out.columns) == list(base.SYMBOL_COLUMNS)
    assert out.loc[0, "name"] == "SPY"
    assert out.loc[0, "volume_unit"] == "share"
