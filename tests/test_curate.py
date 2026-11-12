import pandas as pd
import pytest

from etf_rotation.data import curate


def _bars():
    return pd.DataFrame(
        {
            "symbol_id": [1, 1, 1],
            "ts": pd.to_datetime(["2024-01-02", "2024-01-03", "2024-01-04"]),
            "open": [1.0, 1.1, 1.2],
            "high": [1.2, 1.3, 1.4],
            "low": [0.9, 1.0, 1.1],
            "close": [1.0, 1.1, 1.2],
            "volume": [100, 100, 100],
        }
    )


def test_validate_flags_bad_ohlc():
    b = _bars()
    b.loc[1, "high"] = 0.5
    issues = curate.validate_ohlcv(b)
    assert issues["high_lt_low"] >= 1


def test_adjusted_close_is_backward_adjusted():
    """后复权：基准是每个标的**最早一期**因子，首期价格不动、后期按累计因子放大。

    因子 [2.0, 2.0, 1.0]、收盘 [1.0, 1.1, 1.2]：基准 2.0，故
    close_adj = [1.0×2/2, 1.1×2/2, 1.2×1/2] = [1.0, 1.1, 0.6]。
    改前这里写的是除以末日因子（前复权），末行会得 1.2，与本仓库
    `scripts/curate_data.py` 落库的后复权口径相反。
    """
    b = _bars()
    adj = pd.DataFrame(
        {
            "symbol_id": [1, 1, 1],
            "ts": pd.to_datetime(["2024-01-02", "2024-01-03", "2024-01-04"]),
            "adj_factor": [2.0, 2.0, 1.0],
        }
    )
    out = curate.adjusted_close(b, adj).reset_index(drop=True)
    assert list(out["close_adj"]) == [1.0, 1.1, 0.6]


def test_adjusted_close_takes_first_factor_by_time_not_by_row_order():
    """bronze 是倒序落盘的：基准必须按 ts 升序取最早一期，不能按物理行序取。"""
    bars = pd.DataFrame({
        "symbol_id": [1, 1],
        # 物理顺序是倒序：末日在前
        "ts": pd.to_datetime(["2024-01-04", "2024-01-02"]),
        "close": [1.2, 1.0],
    })
    adj = pd.DataFrame({
        "symbol_id": [1, 1],
        "ts": pd.to_datetime(["2024-01-04", "2024-01-02"]),
        "adj_factor": [1.0, 2.0],
    })
    out = curate.adjusted_close(bars, adj).set_index("ts")["close_adj"]
    assert float(out.loc["2024-01-02"]) == pytest.approx(1.0)
    # 末日：1.2 × 1.0 / 2.0
    assert float(out.loc["2024-01-04"]) == pytest.approx(0.6)


def test_build_trading_calendar():
    bars = pd.DataFrame({"ts": pd.to_datetime(["2024-01-02", "2024-01-02", "2024-01-03"])})
    cal = curate.build_trading_calendar(bars)
    assert list(cal["ts"]) == [pd.Timestamp("2024-01-02"), pd.Timestamp("2024-01-03")]
    assert bool(cal["is_open"].all())

