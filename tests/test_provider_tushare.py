"""tushare provider：单位是手，因子是累计复权因子，指数接口原样保留。"""
from __future__ import annotations

import pandas as pd
import pytest

from etf_rotation.data.providers import base, tushare


def _day():
    return pd.DataFrame({
        "ts_code": ["513100.SH", "518880.SH"],
        "trade_date": ["20240102", "20240102"],
        "open": [1.0, 2.0], "high": [1.1, 2.1], "low": [0.9, 1.9],
        "close": [1.05, 2.05], "vol": [1000.0, 2000.0],
        "amount": [105000.0, 410000.0],
    })


def _symbols():
    return pd.DataFrame({
        "ticker": ["513100.SH", "518880.SH"],
        "currency": ["CNY", "CNY"],
        "exchange": ["XSHG", "XSHG"],
        "calendar": ["CN", "CN"],
        "volume_unit": ["lot", "lot"],
    })


def test_volume_unit_is_lot():
    assert tushare.TushareProvider().volume_unit == "lot"


def test_to_contract_keeps_volume_in_lots():
    out = tushare.to_contract([_day()], _symbols())
    assert list(out.columns) == list(base.BAR_COLUMNS)
    assert float(out.loc[0, "volume"]) == 1000.0


def test_to_contract_amount_matches_close_times_lot_value():
    """成交量单位是手，1 手 100 股，成交额 = close × 手数 × 100。"""
    out = tushare.to_contract([_day()], _symbols())
    assert float(out.loc[0, "amount"]) == pytest.approx(1.05 * 1000.0 * 100)


def test_to_contract_maps_adj_factor_when_given():
    adj = pd.DataFrame({
        "ts_code": ["513100.SH"], "trade_date": ["20240102"], "adj_factor": [3.14],
    })
    out = tushare.to_contract([_day()], _symbols(), [adj])
    assert float(out.loc[0, "adj_factor"]) == pytest.approx(3.14)
    assert float(out.loc[1, "adj_factor"]) == 1.0


def test_to_contract_accepts_bronze_frames():
    """bronze 读出的单帧（ts 已是 datetime、带 symbol 信息）也必须能转。"""
    bronze = pd.DataFrame({
        "ticker": ["513100.SH", "518880.SH"],
        "ts": pd.to_datetime(["2024-01-02", "2024-01-02"]),
        "open": [1.0, 2.0], "high": [1.1, 2.1], "low": [0.9, 1.9],
        "close": [1.05, 2.05], "volume": [1000.0, 2000.0],
    })
    out = tushare.to_contract([bronze], _symbols())
    assert list(out.columns) == list(base.BAR_COLUMNS)
    assert float(out.loc[0, "amount"]) == pytest.approx(1.05 * 1000.0 * 100)
    base.validate_bars(out)


def test_to_contract_does_not_multiply_by_100_for_share_unit():
    """单位是真值，不是常量：share 单位不得再乘 100。"""
    symbols = _symbols().assign(volume_unit=["share", "share"])
    out = tushare.to_contract([_day()], symbols)
    assert float(out.loc[0, "amount"]) == pytest.approx(1.05 * 1000.0)


def test_symbols_from_fund_basic_maps_columns():
    fb = pd.DataFrame({
        "ts_code": ["513100.SH"], "name": ["纳指ETF"],
        "fund_type": ["股票型"], "list_date": ["20130515"],
    })
    out = tushare.symbols_from_fund_basic(fb)
    assert list(out.columns) == list(base.SYMBOL_COLUMNS)
    assert out.loc[0, "currency"] == "CNY"
    assert out.loc[0, "calendar"] == "CN"
    assert out.loc[0, "exchange"] == "XSHG"
    assert out.loc[0, "volume_unit"] == "lot"


def test_unknown_ticker_suffix_raises():
    fb = pd.DataFrame({
        "ts_code": ["999999.XX"], "name": ["X"], "fund_type": ["股票型"],
        "list_date": ["20200101"],
    })
    with pytest.raises(ValueError, match="unsupported ticker suffix"):
        tushare.symbols_from_fund_basic(fb)
