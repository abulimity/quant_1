"""多源 curate：单位换算、字段取真值、主键就地保留。"""
from __future__ import annotations

import pandas as pd
import pytest

from etf_rotation.data import curate, sources


def _bars(ticker, currency, exchange, calendar, volume, close, volume_unit="lot"):
    mult = 100 if volume_unit == "lot" else 1
    return pd.DataFrame({
        "ticker": [ticker] * 2,
        "ts": pd.to_datetime(["2024-01-02", "2024-01-03"]),
        "open": [close, close], "high": [close, close], "low": [close, close],
        "close": [close, close], "volume": [volume, volume],
        "amount": [close * volume * mult] * 2,
        "adj_factor": [1.0, 1.0],
        "currency": [currency] * 2, "exchange": [exchange] * 2,
        "calendar": [calendar] * 2,
    })


def test_amount_lot_multiplies_by_100():
    v = pd.Series([1000.0])
    c = pd.Series([1.05])
    assert float(curate.amount_from_volume(v, c, "lot").iloc[0]) == 1.05 * 1000.0 * 100


def test_amount_share_does_not_multiply():
    v = pd.Series([1000.0])
    c = pd.Series([16.94])
    assert float(curate.amount_from_volume(v, c, "share").iloc[0]) == 16.94 * 1000.0


def test_amount_unknown_unit_raises():
    with pytest.raises(ValueError, match="volume_unit"):
        curate.amount_from_volume(pd.Series([1.0]), pd.Series([1.0]), "ton")


def test_merge_sources_stacks_two_markets():
    cn = _bars("513100.SH", "CNY", "XSHG", "CN", 1000.0, 1.05)
    hk = _bars("2800.HK", "HKD", "XHKG", "HK", 1000.0, 16.94, "share")
    out = curate.merge_sources([cn, hk])
    assert len(out) == 4
    assert set(out["currency"]) == {"CNY", "HKD"}


def test_merge_sources_rejects_conflict():
    cn = _bars("513100.SH", "CNY", "XSHG", "CN", 1000.0, 1.05)
    with pytest.raises(ValueError, match="conflict"):
        curate.merge_sources([cn, cn.copy()])


def test_assign_symbol_ids_bootstrap_is_dense_and_sorted():
    bars = pd.concat([
        _bars("2800.HK", "HKD", "XHKG", "HK", 1.0, 16.94, "share"),
        _bars("513100.SH", "CNY", "XSHG", "CN", 1.0, 1.05),
    ], ignore_index=True)
    symbols = pd.DataFrame({
        "ticker": ["513100.SH", "2800.HK"],
        "currency": ["CNY", "HKD"], "exchange": ["XSHG", "XHKG"],
        "calendar": ["CN", "HK"], "volume_unit": ["lot", "share"],
    })
    b1, s1 = curate.assign_symbol_ids(bars, symbols)
    b2, s2 = curate.assign_symbol_ids(bars.iloc[::-1].reset_index(drop=True), symbols)
    assert list(s1["symbol_id"]) == list(s2["symbol_id"])
    assert sorted(s1["symbol_id"]) == [1, 2]
    assert set(b1["symbol_id"]) == {1, 2}


def test_assign_symbol_ids_preserves_existing_ids():
    """已有标的不换号：新增 ticker 排在字典序最前也不许重排。"""
    bars = pd.concat([
        _bars("513100.SH", "CNY", "XSHG", "CN", 1.0, 1.05),
        _bars("518880.SH", "CNY", "XSHG", "CN", 1.0, 2.05),
    ], ignore_index=True)
    symbols = pd.DataFrame({
        "ticker": ["518880.SH", "513100.SH"],
        "currency": ["CNY", "CNY"], "exchange": ["XSHG", "XSHG"],
        "calendar": ["CN", "CN"], "volume_unit": ["lot", "lot"],
    })
    existing = pd.DataFrame({"symbol_id": [7, 9], "ticker": ["513100.SH", "518880.SH"]})
    _, s = curate.assign_symbol_ids(bars, symbols, existing)
    got = dict(zip(s["ticker"], s["symbol_id"]))
    assert got == {"513100.SH": 7, "518880.SH": 9}


def test_assign_symbol_ids_appends_new_tickers_after_max():
    bars = pd.concat([
        _bars("2800.HK", "HKD", "XHKG", "HK", 1.0, 16.94, "share"),
        _bars("513100.SH", "CNY", "XSHG", "CN", 1.0, 1.05),
    ], ignore_index=True)
    symbols = pd.DataFrame({
        "ticker": ["513100.SH", "2800.HK"],
        "currency": ["CNY", "HKD"], "exchange": ["XSHG", "XHKG"],
        "calendar": ["CN", "HK"], "volume_unit": ["lot", "share"],
    })
    existing = pd.DataFrame({"symbol_id": [7], "ticker": ["513100.SH"]})
    _, s = curate.assign_symbol_ids(bars, symbols, existing)
    got = dict(zip(s["ticker"], s["symbol_id"]))
    assert got == {"513100.SH": 7, "2800.HK": 8}


def test_calendar_for_exchange_maps_cn_and_rejects_unknown():
    assert curate.calendar_for_exchange("XSHG") == "CN"
    assert curate.calendar_for_exchange("XSHE") == "CN"
    assert curate.calendar_for_exchange("XHKG") == "HK"
    with pytest.raises(ValueError, match="exchange"):
        curate.calendar_for_exchange("XMOON")


def test_load_contract_rejects_unknown_source():
    spec = sources.SourceSpec(
        name="martian", bars=None, symbols=None, calendar=None,
        default_volume_unit="share", feeds_warehouse=True)
    with pytest.raises(ValueError, match="unsupported source"):
        curate.load_contract(spec)


def test_build_trading_calendar_still_returns_sse_single_calendar():
    bars = pd.DataFrame({"ts": pd.to_datetime(["2024-01-02", "2024-01-02", "2024-01-03"])})
    cal = curate.build_trading_calendar(bars)
    assert list(cal["ts"]) == [pd.Timestamp("2024-01-02"), pd.Timestamp("2024-01-03")]
    assert set(cal["exchange"]) == {"SSE"}
    assert cal["ts"].is_unique
