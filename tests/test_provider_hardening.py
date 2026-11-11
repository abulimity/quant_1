"""终审修复：快照必须硬失败、写库要么全成要么全不成、对照口径与抓数降级。

每个用例对应终审报告的一条 Critical / Important：
- C1 缺失的进主表文件不许静默退出快照（否则「无数据」也返回合法 id）
- C2 写库要在一个事务里，校验放行的脏 ts 不能让已有行先被删掉
- I1 对照必须用 yahoo 复权价，不能用原始价
- I2 停牌占位 bar（成交量 0）不许当有效行情参与对照
- I3 单个 ticker 的契约错误不许拖垮整批
- I4 Ctrl-C 不许被当成「单标的失败」
- I5 缺补充源的依赖不许拖垮 tushare-only 建库
- I6 `--out` 之外的落盘位置必须听 `ETF_YAHOO_*`
- I7 `curate.adjusted_close` 的因子不许跨标的串号
- I9 `TushareProvider.fetch_bars` 要能跑通并产出契约表
"""
from __future__ import annotations

import duckdb
import importlib.util
import pandas as pd
import pytest
from pathlib import Path

from etf_rotation.data import curate, snapshot, sources
from etf_rotation.data.providers import base, tushare, yahoo


def _load_script(name: str):
    path = Path(__file__).resolve().parents[1] / "scripts" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# --- C1: 缺失的进主表文件必须硬失败，不许静默缩小快照 -----------------------

def test_warehouse_inputs_keep_declared_missing_files(tmp_path, monkeypatch):
    """声明了就要进快照：文件不在时由 hash 阶段报错，不在这里悄悄剔掉。"""
    missing = tmp_path / "missing.parquet"
    spec = sources.SourceSpec(
        name="tushare", bars=missing, symbols=missing, calendar=None,
        default_volume_unit="lot", feeds_warehouse=True)
    monkeypatch.setattr(sources, "all_sources", lambda: (spec,))
    assert sources.warehouse_inputs() == [missing]


def test_snapshot_id_fails_when_feeding_file_missing(tmp_path, monkeypatch):
    """改前是 FileNotFoundError，改后不许变成「另一个合法 id」。"""
    missing = tmp_path / "missing.parquet"
    spec = sources.SourceSpec(
        name="tushare", bars=missing, symbols=missing, calendar=None,
        default_volume_unit="lot", feeds_warehouse=True)
    monkeypatch.setattr(sources, "all_sources", lambda: (spec,))
    monkeypatch.setattr(snapshot, "MANIFEST", tmp_path / "absent-manifest.json")
    with pytest.raises(FileNotFoundError):
        snapshot.data_snapshot_id()


# --- C2: 校验放行的脏 ts + 先删后插 = 数据丢失 ------------------------------

def _warehouse_with_one_bar(path: Path) -> Path:
    con = duckdb.connect(str(path))
    con.execute(
        "CREATE TABLE symbols (symbol_id BIGINT PRIMARY KEY, ticker VARCHAR NOT NULL, "
        "exchange VARCHAR NOT NULL, calendar VARCHAR NOT NULL, currency VARCHAR NOT NULL, "
        "name VARCHAR, listed_on DATE)")
    con.execute(
        "CREATE TABLE bars_daily (symbol_id BIGINT, ts DATE NOT NULL, open DOUBLE, "
        "high DOUBLE, low DOUBLE, close DOUBLE, volume DOUBLE, currency VARCHAR, "
        "close_utc TIMESTAMP, available_utc TIMESTAMP NOT NULL, source VARCHAR NOT NULL, "
        "downloaded_at TIMESTAMP NOT NULL, snapshot_id VARCHAR NOT NULL, amount DOUBLE, "
        "PRIMARY KEY (symbol_id, ts, snapshot_id))")
    con.execute(
        "CREATE TABLE close_adj (symbol_id BIGINT, ts DATE NOT NULL, close_adj DOUBLE, "
        "adj_factor DOUBLE, method VARCHAR NOT NULL, available_utc TIMESTAMP NOT NULL, "
        "source VARCHAR NOT NULL, snapshot_id VARCHAR NOT NULL, "
        "PRIMARY KEY (symbol_id, ts, snapshot_id))")
    con.execute(
        "CREATE TABLE trading_calendar (exchange VARCHAR, ts DATE, is_open BOOLEAN, "
        "session_close_utc TIMESTAMP, source VARCHAR, PRIMARY KEY (exchange, ts))")
    con.execute("INSERT INTO symbols VALUES (1, '513100.SH', 'XSHG', 'CN', 'CNY', NULL, NULL)")
    con.execute(
        "INSERT INTO bars_daily VALUES (1, DATE '2024-01-02', 1, 1, 1, 1, 10, 'CNY', "
        "NULL, now(), 'tushare', now(), 'curated-1', 1000)")
    con.close()
    return path


def _bad_contract() -> pd.DataFrame:
    """ts 为 NaT：契约必须挡住，挡不住时写库也要整体回滚。"""
    return pd.DataFrame({
        "ticker": ["513100.SH"],
        "ts": [pd.NaT],
        "open": [1.0], "high": [1.0], "low": [1.0], "close": [1.0],
        "volume": [10.0], "amount": [1000.0], "adj_factor": [1.0],
        "currency": ["CNY"], "exchange": ["XSHG"], "calendar": ["CN"],
    })


def test_failed_write_rolls_back_and_keeps_existing_rows(tmp_path, monkeypatch):
    mod = _load_script("curate_data")
    db = _warehouse_with_one_bar(tmp_path / "wh.duckdb")

    stub_bars = tmp_path / "bars.parquet"
    stub_sym = tmp_path / "symbols.parquet"
    stub_extra = tmp_path / "adj.parquet"
    for p in (stub_bars, stub_sym, stub_extra):
        p.write_bytes(b"x")
    spec = sources.SourceSpec(
        name="tushare", bars=stub_bars, symbols=stub_sym, calendar=None,
        default_volume_unit="lot", feeds_warehouse=True, extra=(stub_extra,))

    monkeypatch.setattr(mod, "WAREHOUSE", db)
    monkeypatch.setattr(mod.sources, "all_sources", lambda: (spec,))
    monkeypatch.setattr(mod.curate, "load_contract", lambda s: _bad_contract())
    monkeypatch.setattr(
        mod, "_symbols_for",
        lambda s: pd.DataFrame({
            "ticker": ["513100.SH"], "exchange": ["XSHG"], "calendar": ["CN"],
            "currency": ["CNY"], "name": [None], "listed_on": [pd.NaT],
            "volume_unit": ["lot"],
        }))

    with pytest.raises(Exception):
        mod.main()

    con = duckdb.connect(str(db), read_only=True)
    try:
        rows = con.execute("SELECT count(*) FROM bars_daily").fetchone()[0]
    finally:
        con.close()
    assert rows == 1, "写库失败后旧行必须还在：先删后插且不回滚会把它删掉"


def test_validate_bars_rejects_nat_ts():
    df = pd.DataFrame({
        "ticker": ["513100.SH"], "ts": [pd.NaT],
        "open": [1.0], "high": [1.0], "low": [1.0], "close": [1.0],
        "volume": [10.0], "amount": [1000.0], "adj_factor": [1.0],
        "currency": ["CNY"], "exchange": ["XSHG"], "calendar": ["CN"],
    })
    with pytest.raises(ValueError, match="NaT"):
        base.validate_bars(df)


def test_validate_bars_rejects_intraday_ts():
    """warehouse 主键是 DATE：带时分秒的时间戳会撞主键，契约层先挡住。"""
    df = pd.DataFrame({
        "ticker": ["513100.SH", "513100.SH"],
        "ts": pd.to_datetime(["2024-01-02 09:30", "2024-01-02 15:00"]),
        "open": [1.0, 1.0], "high": [1.0, 1.0], "low": [1.0, 1.0],
        "close": [1.0, 1.0], "volume": [10.0, 10.0], "amount": [1000.0, 1000.0],
        "adj_factor": [1.0, 1.0], "currency": ["CNY", "CNY"],
        "exchange": ["XSHG", "XSHG"], "calendar": ["CN", "CN"],
    })
    with pytest.raises(ValueError, match="intraday"):
        base.validate_bars(df)


def test_validate_bars_accepts_string_ts_without_attribute_error():
    df = pd.DataFrame({
        "ticker": ["513100.SH"], "ts": ["2024-01-02"],
        "open": [1.0], "high": [1.0], "low": [1.0], "close": [1.0],
        "volume": [10.0], "amount": [1000.0], "adj_factor": [1.0],
        "currency": ["CNY"], "exchange": ["XSHG"], "calendar": ["CN"],
    })
    with pytest.raises(ValueError, match="datetime64"):
        base.validate_bars(df)


# --- I1 / I2: 对照口径 -------------------------------------------------------

def test_load_yahoo_close_rebases_adj_factor(tmp_path):
    """tushare 那边是后复权价，yahoo 这边也要复权，否则除息日会假报差异。"""
    mod = _load_script("crosscheck_sources")
    path = tmp_path / "bars.parquet"
    pd.DataFrame({
        "ticker": ["2800.HK", "2800.HK"],
        "ts": pd.to_datetime(["2024-01-02", "2024-01-03"]),
        "close": [1.0, 2.0],
        "adj_factor": [0.5, 1.0],
        "volume": [100.0, 100.0],
    }).to_parquet(path, index=False)
    s = mod.load_yahoo_close("2800.HK", path)
    assert float(s.iloc[0]) == pytest.approx(0.5)
    assert float(s.iloc[1]) == pytest.approx(2.0)


def test_load_yahoo_close_drops_non_traded_placeholder(tmp_path):
    """成交量 0 且四价相等是停牌占位，不是行情，不许参与日收益对照。"""
    mod = _load_script("crosscheck_sources")
    path = tmp_path / "bars.parquet"
    pd.DataFrame({
        "ticker": ["513100.SS", "513100.SS"],
        "ts": pd.to_datetime(["2024-01-02", "2024-01-03"]),
        "open": [1.0, 1.1], "high": [1.0, 1.2], "low": [1.0, 1.0],
        "close": [1.0, 1.1],
        "adj_factor": [1.0, 1.0],
        "volume": [0.0, 500.0],
    }).to_parquet(path, index=False)
    s = mod.load_yahoo_close("513100.SS", path)
    assert list(s.index.date.astype(str)) == ["2024-01-03"]


# --- I3 / I4: 抓数降级 -------------------------------------------------------

def _raw(close=16.94, adj=15.10, volume=211687554.0, dup=False):
    idx = pd.to_datetime(["2024-01-02", "2024-01-03"])
    if dup:
        idx = idx.append(pd.DatetimeIndex([idx[0]]))
    n = len(idx)
    return pd.DataFrame({
        "Open": [17.28] * n, "High": [17.40] * n, "Low": [16.90] * n,
        "Close": [close] * n, "Adj Close": [adj] * n, "Volume": [volume] * n,
    }, index=idx)


def test_fetch_bars_skips_contract_error_and_keeps_other_tickers(monkeypatch):
    def fake(ticker, start, end):
        if ticker == "BAD.HK":
            return _raw(dup=True)
        return _raw()

    monkeypatch.setattr(yahoo, "_fetch_raw", fake)
    monkeypatch.setattr(yahoo.time, "sleep", lambda s: None)
    out = yahoo.YahooProvider().fetch_bars(["SPY", "BAD.HK", "QQQ"], "2024-01-02", "2024-01-03")
    assert set(out["ticker"]) == {"SPY", "QQQ"}
    assert list(out.columns) == list(base.BAR_COLUMNS)


def test_fetch_bars_propagates_keyboard_interrupt(monkeypatch):
    def boom(ticker, start, end):
        raise KeyboardInterrupt()

    monkeypatch.setattr(yahoo, "_fetch_raw", boom)
    monkeypatch.setattr(yahoo.time, "sleep", lambda s: None)
    with pytest.raises(KeyboardInterrupt):
        yahoo.YahooProvider().fetch_bars(["SPY", "QQQ"], "2024-01-02", "2024-01-03")


# --- I5: 缺补充源依赖不许拖垮 tushare-only 建库 ------------------------------

def test_load_builtin_skips_unimportable_module(monkeypatch):
    from etf_rotation.data import providers

    monkeypatch.setattr(providers, "_BUILTIN_MODULES", ("tushare", "definitely_not_a_source_xyz"))
    names = providers.load_builtin()
    assert "tushare" in names


# --- I6: 默认落盘位置必须听 paths（也就听 ETF_YAHOO_*） ----------------------

class _Stub:
    name = "yahoo"
    volume_unit = "share"

    def fetch_bars(self, tickers, start, end):
        return pd.DataFrame({
            "ticker": ["SPY"], "ts": pd.to_datetime(["2024-01-02"]),
            "open": [1.0], "high": [1.0], "low": [1.0], "close": [1.0],
            "volume": [1.0], "amount": [1.0], "adj_factor": [1.0],
            "currency": ["USD"], "exchange": ["XNYS"], "calendar": ["US"],
        })

    def fetch_symbols(self, tickers=None):
        return pd.DataFrame({
            "ticker": ["SPY"], "name": ["SPY"], "currency": ["USD"],
            "exchange": ["XNYS"], "calendar": ["US"],
            "listed_on": pd.to_datetime(["1993-01-22"]), "volume_unit": ["share"],
        })


def test_default_output_follows_declared_paths(tmp_path, monkeypatch):
    mod = _load_script("fetch_yahoo")
    monkeypatch.setattr(mod, "_provider", lambda: _Stub())
    monkeypatch.setattr(mod.paths, "YAHOO_BARS", tmp_path / "custom" / "yh.parquet")
    monkeypatch.setattr(mod.paths, "YAHOO_SYMBOLS", tmp_path / "custom" / "yhs.parquet")
    assert mod.main(["2024-01-02", "2024-01-03"]) == 0
    assert (tmp_path / "custom" / "yh.parquet").exists()
    assert (tmp_path / "custom" / "yhs.parquet").exists()


# --- I7: 复权因子不许跨标的串号 ---------------------------------------------

def test_adjusted_close_does_not_leak_factor_across_tickers():
    bars = pd.DataFrame({
        "symbol_id": [1, 1, 2, 2],
        "ts": pd.to_datetime(["2024-01-02", "2024-01-03"] * 2),
        "close": [1.0, 2.0, 1.0, 2.0],
    })
    adj = pd.DataFrame({
        "symbol_id": [1, 1],
        "ts": pd.to_datetime(["2024-01-02", "2024-01-03"]),
        "adj_factor": [1.0, 2.0],
    })
    out = curate.adjusted_close(bars, adj)
    second = out[out["symbol_id"] == 2].set_index("ts")["close_adj"]
    assert float(second.iloc[0]) == pytest.approx(1.0)
    assert float(second.iloc[1]) == pytest.approx(2.0)


# --- I9: tushare provider 的抓数路径 ----------------------------------------

def test_tushare_fetch_bars_builds_contract(monkeypatch):
    class FakePro:
        def trade_cal(self, **kw):
            return pd.DataFrame({"cal_date": ["20240102", "20240103"]})

        def fund_daily(self, trade_date=None, fields=None):
            if trade_date != "20240102":
                return pd.DataFrame()
            return pd.DataFrame({
                "ts_code": ["513100.SH"], "trade_date": ["20240102"],
                "open": [1.0], "high": [1.1], "low": [0.9], "close": [1.05],
                "vol": [1000.0], "amount": [105000.0],
            })

        def fund_adj(self, trade_date=None):
            return pd.DataFrame({
                "ts_code": ["513100.SH"], "trade_date": ["20240102"],
                "adj_factor": [3.0],
            })

    monkeypatch.setattr(tushare.ts, "pro_api", lambda token: FakePro())
    monkeypatch.setattr(tushare.time, "sleep", lambda s: None)
    out = tushare.TushareProvider(token="x").fetch_bars(
        ["513100.SH"], "2024-01-01", "2024-01-03")
    assert list(out.columns) == list(base.BAR_COLUMNS)
    assert len(out) == 1
    assert float(out.loc[0, "volume"]) == 1000.0
    assert float(out.loc[0, "adj_factor"]) == pytest.approx(3.0)
    assert float(out.loc[0, "amount"]) == pytest.approx(1.05 * 1000.0 * 100)
