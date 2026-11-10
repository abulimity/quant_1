"""bar 长表契约：列、类型、去重、因子非负、量纲单位。"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from etf_rotation.data.providers import base


def _ok() -> pd.DataFrame:
    return pd.DataFrame({
        "ticker": ["2800.HK", "2800.HK"],
        "ts": pd.to_datetime(["2024-01-02", "2024-01-03"]),
        "open": [17.28, 16.72], "high": [17.40, 16.90],
        "low": [16.90, 16.70], "close": [16.94, 16.79],
        "volume": [211687554.0, 455797370.0], "amount": [3.6e9, 7.6e9],
        "adj_factor": [0.9531, 0.9530],
        "currency": ["HKD", "HKD"], "exchange": ["XHKG", "XHKG"],
        "calendar": ["HK", "HK"],
    })


def test_accepts_conforming_frame():
    df = _ok()
    assert base.validate_bars(df) is df


def test_bars_columns_are_fixed():
    assert base.BAR_COLUMNS == (
        "ticker", "ts", "open", "high", "low", "close", "volume", "amount",
        "adj_factor", "currency", "exchange", "calendar")


def test_rejects_missing_column():
    df = _ok().drop(columns=["adj_factor"])
    with pytest.raises(ValueError, match="bars validation failed"):
        base.validate_bars(df)


def test_rejects_extra_column():
    """各源不得偷偷塞列：多余列会让不同源的契约悄悄分叉。"""
    df = _ok().assign(downloaded_at=pd.Timestamp("2024-01-02"))
    with pytest.raises(ValueError, match="unexpected"):
        base.validate_bars(df)


def test_rejects_duplicate_ticker_ts():
    df = pd.concat([_ok(), _ok().iloc[[0]]], ignore_index=True)
    with pytest.raises(ValueError, match="duplicate"):
        base.validate_bars(df)


def test_rejects_tz_aware_ts():
    df = _ok()
    df["ts"] = df["ts"].dt.tz_localize("Asia/Hong_Kong")
    with pytest.raises(ValueError, match="tz"):
        base.validate_bars(df)


def test_rejects_nonpositive_adj_factor():
    df = _ok()
    df.loc[0, "adj_factor"] = 0.0
    with pytest.raises(ValueError, match="adj_factor"):
        base.validate_bars(df)


def test_rejects_nonfinite_adj_factor():
    """Close 为 0 时 Adj Close / Close 产出 inf，必须在契约层挡住。"""
    df = _ok()
    df.loc[0, "adj_factor"] = np.inf
    with pytest.raises(ValueError, match="adj_factor"):
        base.validate_bars(df)


def test_rejects_negative_volume():
    df = _ok()
    df.loc[0, "volume"] = -1.0
    with pytest.raises(ValueError, match="volume"):
        base.validate_bars(df)


def test_rejects_unknown_currency():
    df = _ok()
    df["currency"] = ["HKD", "hkd"]
    with pytest.raises(ValueError, match="currency"):
        base.validate_bars(df)


def test_volume_unit_must_be_known():
    assert base.VOLUME_UNITS == ("lot", "share")
