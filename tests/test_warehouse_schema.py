"""warehouse 建表、corporate_actions 落库与 symbols 真值字段。

覆盖四条改前缺口：
- 空库跑 curate 会抛 CatalogException：DDL 必须在版本库里，`ensure_schema` 幂等；
- bronze 的 `corporate_actions.parquet` 有数据但没有任何代码写入：现在落进 warehouse；
- `symbols.name` 2861 行全空：从 fund_basic 补齐，顺带 `lot_size` / `invest_type`；
- `corporate_actions` 只做留存，不许进 `data_snapshot_id`（进快照会换掉历史 run 身份）。
"""
from __future__ import annotations

import duckdb
import importlib.util
import pandas as pd
import pytest
from pathlib import Path

from etf_rotation.data import curate, schema, snapshot, sources


def _load_curate_data():
    path = Path(__file__).resolve().parents[1] / "scripts" / "curate_data.py"
    spec = importlib.util.spec_from_file_location("curate_data", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _contract() -> pd.DataFrame:
    """一份最小可写的契约长表：两个标的、两个交易日。"""
    return pd.DataFrame({
        "ticker": ["513100.SH", "513100.SH", "518880.SH", "518880.SH"],
        "ts": pd.to_datetime(["2024-01-02", "2024-01-03"] * 2),
        "open": [1.0, 1.1, 2.0, 2.1], "high": [1.1, 1.2, 2.1, 2.2],
        "low": [0.9, 1.0, 1.9, 2.0], "close": [1.05, 1.15, 2.05, 2.15],
        "volume": [1000.0] * 4, "amount": [105000.0, 115000.0, 205000.0, 215000.0],
        "adj_factor": [3.0, 3.0, 1.0, 1.0],
        "currency": ["CNY"] * 4, "exchange": ["XSHG"] * 4, "calendar": ["CN"] * 4,
    })


# --- schema：空库必须能建起来 ------------------------------------------------

def test_ensure_schema_creates_five_tables_on_empty_db(tmp_path):
    con = duckdb.connect(str(tmp_path / "empty.duckdb"))
    created = schema.ensure_schema(con)
    assert set(created) == set(schema.TABLES)
    assert set(created) == {
        "symbols", "bars_daily", "close_adj", "trading_calendar", "corporate_actions"}
    con.close()


def test_ensure_schema_is_idempotent(tmp_path):
    """第二次调用不许报错，也不许重复建表。"""
    con = duckdb.connect(str(tmp_path / "w.duckdb"))
    schema.ensure_schema(con)
    assert schema.ensure_schema(con) == []
    con.close()


def test_ensure_schema_does_not_touch_existing_data(tmp_path):
    """已有库上调用是空操作：不 DROP、不改行。"""
    con = duckdb.connect(str(tmp_path / "w.duckdb"))
    schema.ensure_schema(con)
    con.execute("INSERT INTO symbols (symbol_id, ticker, exchange, calendar, currency) "
                "VALUES (7, '513100.SH', 'XSHG', 'CN', 'CNY')")
    schema.ensure_schema(con)
    assert con.execute("SELECT count(*) FROM symbols").fetchone()[0] == 1
    assert con.execute("SELECT ticker FROM symbols").fetchone()[0] == "513100.SH"
    con.close()


def test_schema_ddl_matches_live_warehouse():
    """schema.py 的 DDL 必须与既有 warehouse 逐字一致，否则重建会造出另一套表。"""
    from etf_rotation.data.paths import WAREHOUSE

    if not WAREHOUSE.exists():
        pytest.skip("warehouse 不存在（未 curate 过）")
    real = duckdb.connect(str(WAREHOUSE), read_only=True)
    fresh = duckdb.connect()  # 外键要求按依赖顺序建，所以整组一起建
    try:
        schema.ensure_schema(fresh)
        for table in schema.TABLES:
            got = real.execute(
                "SELECT sql FROM duckdb_tables() WHERE table_name = ?", [table]).fetchone()
            if got is None:
                pytest.skip(f"warehouse 缺 {table} 表")
            want = fresh.execute(
                "SELECT sql FROM duckdb_tables() WHERE table_name = ?", [table]).fetchone()
            assert _norm(got[0]) == _norm(want[0]), table
    finally:
        real.close()
        fresh.close()


def _norm(sql: str) -> str:
    return "".join(sql.split())


# --- corporate_actions -------------------------------------------------------

def test_load_actions_keeps_available_utc_from_bronze(tmp_path):
    """available_utc 是「公告何时公开」的时点，不许改写成本次 curate 的运行时刻。"""
    src = tmp_path / "actions.parquet"
    sym = tmp_path / "symbols.parquet"
    pd.DataFrame({"symbol_id": [1], "ticker": ["513100.SH"]}).to_parquet(sym, index=False)
    pd.DataFrame({
        "symbol_id": [1], "ex_date": pd.to_datetime(["2024-01-02"]).date,
        "kind": ["dividend"], "ratio": [None], "cash": [0.1],
        "pay_date": pd.to_datetime(["2024-01-05"]).date,
        "available_utc": pd.to_datetime(["2023-12-28"]),
        "source": ["tushare"], "snapshot_id": ["old"],
    }).to_parquet(src, index=False)
    spec = sources.SourceSpec(
        name="tushare", bars=src, symbols=sym, calendar=None,
        default_volume_unit="lot", feeds_warehouse=True, actions=src)
    out = curate.load_actions(spec)
    assert len(out) == 1
    assert pd.Timestamp(out.loc[0, "available_utc"]) == pd.Timestamp("2023-12-28")
    assert "snapshot_id" not in out.columns, "旧 snapshot_id 必须丢掉，由写库时统一赋值"
    assert out.loc[0, "ticker"] == "513100.SH", "主键必须还原成 ticker，provider 不碰主键"


def test_load_actions_drops_rows_violating_table_check(tmp_path):
    """表上有 CHECK：split 必须有 ratio，dividend 必须有 cash，越界行写库会整笔回滚。"""
    src = tmp_path / "actions.parquet"
    sym = tmp_path / "symbols.parquet"
    pd.DataFrame({
        "symbol_id": [1, 2, 3],
        "ticker": ["513100.SH", "518880.SH", "159915.SZ"],
    }).to_parquet(sym, index=False)
    pd.DataFrame({
        "symbol_id": [1, 2, 3],
        "ex_date": pd.to_datetime(["2024-01-02"] * 3).date,
        "kind": ["split", "split", "dividend"],
        "ratio": [None, 2.0, None],
        "cash": [None, None, None],
        "pay_date": pd.to_datetime(["2024-01-05"] * 3).date,
        "available_utc": pd.to_datetime(["2023-12-28"] * 3),
        "source": ["tushare"] * 3, "snapshot_id": ["old"] * 3,
    }).to_parquet(src, index=False)
    spec = sources.SourceSpec(
        name="tushare", bars=src, symbols=sym, calendar=None,
        default_volume_unit="lot", feeds_warehouse=True, actions=src)
    out = curate.load_actions(spec)
    # split 缺 ratio 被丢，dividend 缺 cash 被丢，只剩 split 带 ratio 的那行
    assert list(out["kind"]) == ["split"]
    assert float(out["ratio"].iloc[0]) == 2.0
    assert out.loc[0, "ticker"] == "518880.SH"


def test_load_actions_drops_rows_with_unknown_bronze_symbol(tmp_path):
    """bronze 的 symbol_id 查不到 ticker 时丢弃，不产生无主键的行。"""
    src = tmp_path / "actions.parquet"
    sym = tmp_path / "symbols.parquet"
    pd.DataFrame({"symbol_id": [1], "ticker": ["513100.SH"]}).to_parquet(sym, index=False)
    pd.DataFrame({
        "symbol_id": [1, 77],
        "ex_date": pd.to_datetime(["2024-01-02"] * 2).date,
        "kind": ["dividend"] * 2, "ratio": [None] * 2, "cash": [0.1, 0.2],
        "pay_date": pd.to_datetime(["2024-01-05"] * 2).date,
        "available_utc": pd.to_datetime(["2023-12-28"] * 2),
        "source": ["tushare"] * 2, "snapshot_id": ["old"] * 2,
    }).to_parquet(src, index=False)
    spec = sources.SourceSpec(
        name="tushare", bars=src, symbols=sym, calendar=None,
        default_volume_unit="lot", feeds_warehouse=True, actions=src)
    out = curate.load_actions(spec)
    assert len(out) == 1
    assert out.loc[0, "ticker"] == "513100.SH"


def test_load_actions_missing_file_returns_empty(tmp_path):
    """缺文件不许抛异常：corporate_actions 是留存表，不该拖垮整次建库。"""
    spec = sources.SourceSpec(
        name="tushare", bars=tmp_path / "x", symbols=tmp_path / "y", calendar=None,
        default_volume_unit="lot", feeds_warehouse=True,
        actions=tmp_path / "absent.parquet")
    assert curate.load_actions(spec).empty


def test_assign_action_symbol_ids_remaps_by_ticker():
    """bronze 与 warehouse 的 symbol_id 同号是巧合，必须按 ticker 重映射。

    actions 的 ticker 来自 bronze 映射（`load_actions` 已做），这里只负责
    ticker → 本次分配的 symbol_id。3 号 ticker 不在 symbols 里，必须丢掉：
    表上有外键，孤儿行会让整笔写入回滚。
    """
    symbols = pd.DataFrame({"symbol_id": [10, 20], "ticker": ["513100.SH", "518880.SH"]})
    actions = pd.DataFrame({
        "ticker": ["518880.SH", "513100.SH", "999999.XX"],
        "ex_date": pd.to_datetime(["2024-01-02"] * 3).date,
        "kind": ["dividend"] * 3, "ratio": [None] * 3, "cash": [0.1, 0.2, 0.3],
    })
    out = curate.assign_action_symbol_ids(actions, symbols)
    assert len(out) == 2
    got = dict(zip(out["ticker"], out["symbol_id"]))
    assert got == {"518880.SH": 20, "513100.SH": 10}


def test_assign_action_symbol_ids_drops_unmapped_rows():
    """映射不到的行必须丢掉：外键指向 symbols，留孤儿行会让整笔写入回滚。"""
    symbols = pd.DataFrame({"symbol_id": [10], "ticker": ["513100.SH"]})
    actions = pd.DataFrame({
        "ticker": ["513100.SH", "999999.XX"],
        "ex_date": pd.to_datetime(["2024-01-02"] * 2).date,
        "kind": ["dividend"] * 2, "ratio": [None] * 2, "cash": [0.1, 0.2],
    })
    out = curate.assign_action_symbol_ids(actions, symbols)
    assert len(out) == 1
    assert int(out.loc[0, "symbol_id"]) == 10


# --- sources：corporate_actions 仅留存 --------------------------------------

def test_corporate_actions_not_in_snapshot_inputs(tmp_path, monkeypatch):
    """进快照会换掉全部历史 run 身份，而策略根本不读这张表。"""
    bars = tmp_path / "bars.parquet"
    symbols = tmp_path / "symbols.parquet"
    actions = tmp_path / "actions.parquet"
    for p in (bars, symbols, actions):
        p.write_bytes(b"x")
    spec = sources.SourceSpec(
        name="tushare", bars=bars, symbols=symbols, calendar=None,
        default_volume_unit="lot", feeds_warehouse=True, actions=actions)
    monkeypatch.setattr(sources, "all_sources", lambda: (spec,))
    assert actions not in sources.warehouse_inputs()
    assert actions in sources.bronze_files()


def test_corporate_actions_file_does_not_change_snapshot_id(tmp_path, monkeypatch):
    bars = tmp_path / "bars.parquet"
    symbols = tmp_path / "symbols.parquet"
    actions = tmp_path / "actions.parquet"
    for p in (bars, symbols):
        p.write_bytes(b"x")
    spec = sources.SourceSpec(
        name="tushare", bars=bars, symbols=symbols, calendar=None,
        default_volume_unit="lot", feeds_warehouse=True, actions=actions)
    monkeypatch.setattr(sources, "all_sources", lambda: (spec,))
    monkeypatch.setattr(snapshot, "MANIFEST", tmp_path / "absent.json")
    before = snapshot.data_snapshot_id()
    actions.write_bytes(b"y")
    assert snapshot.data_snapshot_id() == before


# --- symbols 真值字段 --------------------------------------------------------

def test_symbols_carry_name_and_lot_size_from_fund_basic(tmp_path, monkeypatch):
    """bronze symbols 没有 name 列，必须从 fund_basic 补，否则 warehouse 全空。"""
    mod = _load_curate_data()
    bronze_symbols = tmp_path / "symbols.parquet"
    pd.DataFrame({
        "symbol_id": [1, 2], "ticker": ["513100.SH", "518880.SH"],
        "exchange": ["XSHG", "XSHG"], "calendar": ["XSHG", "XSHG"],
        "currency": ["CNY", "CNY"], "isin": [None, None],
        "lot_size": [100, 100],
        "listed_on": pd.to_datetime(["2013-05-15", "2013-07-18"]),
        "delisted_on": [pd.NaT, pd.NaT],
    }).to_parquet(bronze_symbols, index=False)

    fund_basic = pd.DataFrame({
        "ts_code": ["513100.SH", "518880.SH"],
        "name": ["纳指ETF", "黄金ETF"],
        "fund_type": ["股票型", "股票型"],
        "invest_type": ["被动指数型", "被动指数型"],
        "list_date": pd.to_datetime(["2013-05-15", "2013-07-18"]),
        "delist_date": [pd.NaT, pd.NaT],
    })
    monkeypatch.setattr(mod, "_fund_basic", lambda: fund_basic)

    spec = sources.SourceSpec(
        name="tushare", bars=bronze_symbols, symbols=bronze_symbols, calendar=None,
        default_volume_unit="lot", feeds_warehouse=True)
    out = mod._symbols_for(spec).set_index("ticker")

    assert out.loc["513100.SH", "name"] == "纳指ETF"
    assert out.loc["513100.SH", "invest_type"] == "被动指数型"
    assert int(out.loc["513100.SH", "lot_size"]) == 100
    assert out.loc["513100.SH", "exchange"] == "XSHG"
    assert out.loc["513100.SH", "calendar"] == "CN"


def test_symbols_fall_back_when_fund_basic_missing(tmp_path, monkeypatch):
    """缺 fund_basic 时只丢名称，不让整次建库失败。"""
    mod = _load_curate_data()
    bronze_symbols = tmp_path / "symbols.parquet"
    pd.DataFrame({
        "symbol_id": [1], "ticker": ["513100.SH"],
        "exchange": ["XSHG"], "calendar": ["XSHG"], "currency": ["CNY"],
        "isin": [None], "lot_size": [100],
        "listed_on": pd.to_datetime(["2013-05-15"]), "delisted_on": [pd.NaT],
    }).to_parquet(bronze_symbols, index=False)
    monkeypatch.setattr(mod, "_fund_basic", lambda: pd.DataFrame(
        columns=["ts_code", "name", "fund_type", "invest_type", "list_date", "delist_date"]))

    spec = sources.SourceSpec(
        name="tushare", bars=bronze_symbols, symbols=bronze_symbols, calendar=None,
        default_volume_unit="lot", feeds_warehouse=True)
    out = mod._symbols_for(spec)
    assert out.loc[0, "ticker"] == "513100.SH"
    assert pd.isna(out.loc[0, "name"])
    assert pd.Timestamp(out.loc[0, "listed_on"]) == pd.Timestamp("2013-05-15")


# --- 端到端：空库能建起来 ----------------------------------------------------

def test_curate_builds_empty_warehouse_from_scratch(tmp_path, monkeypatch):
    """删库后必须能重建：改前第一句 ALTER TABLE 就在空库上抛 CatalogException。"""
    mod = _load_curate_data()
    db = tmp_path / "fresh.duckdb"

    bars = tmp_path / "bars.parquet"
    sym = tmp_path / "symbols.parquet"
    adj = tmp_path / "adj.parquet"
    for p in (bars, sym, adj):
        p.write_bytes(b"x")
    spec = sources.SourceSpec(
        name="tushare", bars=bars, symbols=sym, calendar=None,
        default_volume_unit="lot", feeds_warehouse=True, extra=(adj,), actions=None)

    monkeypatch.setattr(mod, "WAREHOUSE", db)
    monkeypatch.setattr(mod.sources, "all_sources", lambda: (spec,))
    monkeypatch.setattr(mod.curate, "load_contract", lambda s: _contract())
    monkeypatch.setattr(mod.curate, "load_actions", lambda s: pd.DataFrame())
    monkeypatch.setattr(mod, "_symbols_for", lambda s: pd.DataFrame({
        "ticker": ["513100.SH", "518880.SH"],
        "exchange": ["XSHG", "XSHG"], "calendar": ["CN", "CN"],
        "currency": ["CNY", "CNY"], "name": ["纳指ETF", "黄金ETF"],
        "invest_type": ["被动指数型", "被动指数型"],
        "listed_on": pd.to_datetime(["2013-05-15", "2013-07-18"]),
        "delisted_on": [pd.NaT, pd.NaT], "lot_size": [100, 100],
        "volume_unit": ["lot", "lot"],
    }))
    monkeypatch.setattr(mod.snapshot, "write_warehouse_manifest",
                        lambda con: {"stub": True})

    mod.main()

    con = duckdb.connect(str(db), read_only=True)
    try:
        assert con.execute("SELECT count(*) FROM bars_daily").fetchone()[0] == 4
        assert con.execute("SELECT count(*) FROM close_adj").fetchone()[0] == 4
        assert con.execute("SELECT count(*) FROM symbols").fetchone()[0] == 2
        assert con.execute("SELECT count(*) FROM trading_calendar").fetchone()[0] == 2
        # name 真的写进去了（改前这里是 2861 行全 NULL）
        name = con.execute(
            "SELECT name FROM symbols WHERE ticker = '513100.SH'").fetchone()[0]
        assert name == "纳指ETF"
        # 后复权：513100.SH 基准因子 3.0，首日 close 1.05 → 1.05
        got = con.execute(
            "SELECT close_adj FROM close_adj c JOIN symbols s ON s.symbol_id = c.symbol_id "
            "WHERE s.ticker = '513100.SH' ORDER BY ts LIMIT 1").fetchone()[0]
        assert float(got) == pytest.approx(1.05)
    finally:
        con.close()
