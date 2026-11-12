"""warehouse 建表 DDL 与幂等初始化。

`scripts/curate_data.py` 是唯一写 warehouse 的入口。改前它假设表已经存在
（第一句是 `ALTER TABLE symbols ADD COLUMN ...`，空库上直接抛 CatalogException），
而仓库里没有任何建表代码。换机器或删掉 `data/warehouse.duckdb` 后就无法重建。
本模块把 DDL 放进版本库，`ensure_schema()` 用 `CREATE TABLE IF NOT EXISTS`
把库补到可写状态。

只覆盖 curate 真正会写的五张表。warehouse 里另有 `fundamentals`、`fx_rates`、
`macro_series`、`ingest_runs`、`schema_migrations` 五张表，它们有 DDL 但没有
任何代码写入，属于历史遗留，不在此维护，也不要拿它们当证据源。

DDL 与既有 `data/warehouse.duckdb` 逐字一致（含外键、主键与 CHECK），
因此在已有库上执行是空操作，不会改变任何数据。
"""
from __future__ import annotations

import duckdb

# 建表顺序即依赖顺序：bars_daily / close_adj / corporate_actions 都有外键指向 symbols。
TABLES: dict[str, str] = {
    "symbols": """
        CREATE TABLE IF NOT EXISTS symbols (
            symbol_id   BIGINT PRIMARY KEY,
            ticker      VARCHAR NOT NULL,
            exchange    VARCHAR NOT NULL,
            calendar    VARCHAR NOT NULL,
            currency    VARCHAR NOT NULL,
            isin        VARCHAR,
            lot_size    INTEGER,
            listed_on   DATE,
            delisted_on DATE,
            "name"      VARCHAR,
            invest_type VARCHAR,
            volume_unit VARCHAR,
            CHECK (delisted_on IS NULL OR listed_on IS NULL OR delisted_on >= listed_on)
        )
    """,
    "bars_daily": """
        CREATE TABLE IF NOT EXISTS bars_daily (
            symbol_id     BIGINT,
            ts            DATE,
            open          DOUBLE,
            high          DOUBLE,
            low           DOUBLE,
            "close"       DOUBLE,
            volume        DOUBLE,
            currency      VARCHAR,
            close_utc     TIMESTAMP,
            available_utc TIMESTAMP NOT NULL,
            "source"      VARCHAR NOT NULL,
            downloaded_at TIMESTAMP NOT NULL,
            snapshot_id   VARCHAR,
            amount        DOUBLE,
            FOREIGN KEY (symbol_id) REFERENCES symbols(symbol_id),
            PRIMARY KEY (symbol_id, ts, snapshot_id)
        )
    """,
    "close_adj": """
        CREATE TABLE IF NOT EXISTS close_adj (
            symbol_id     BIGINT,
            ts            DATE,
            close_adj     DOUBLE,
            adj_factor    DOUBLE,
            "method"      VARCHAR NOT NULL,
            available_utc TIMESTAMP NOT NULL,
            "source"      VARCHAR NOT NULL,
            snapshot_id   VARCHAR,
            FOREIGN KEY (symbol_id) REFERENCES symbols(symbol_id),
            PRIMARY KEY (symbol_id, ts, snapshot_id),
            CHECK ("method" IN ('fund_adj_forward', 'split_forward', 'none'))
        )
    """,
    "trading_calendar": """
        CREATE TABLE IF NOT EXISTS trading_calendar (
            exchange          VARCHAR,
            ts                DATE,
            is_open           BOOLEAN NOT NULL,
            session_close_utc TIMESTAMP,
            "source"          VARCHAR NOT NULL,
            PRIMARY KEY (exchange, ts),
            CHECK (is_open OR session_close_utc IS NULL)
        )
    """,
    "corporate_actions": """
        CREATE TABLE IF NOT EXISTS corporate_actions (
            symbol_id     BIGINT,
            ex_date       DATE,
            kind          VARCHAR,
            ratio         DOUBLE,
            cash          DOUBLE,
            pay_date      DATE,
            available_utc TIMESTAMP NOT NULL,
            "source"      VARCHAR NOT NULL,
            snapshot_id   VARCHAR,
            FOREIGN KEY (symbol_id) REFERENCES symbols(symbol_id),
            PRIMARY KEY (symbol_id, ex_date, kind, snapshot_id),
            CHECK (kind IN ('dividend', 'split')),
            CHECK (kind != 'split' OR ratio IS NOT NULL),
            CHECK (kind != 'dividend' OR cash IS NOT NULL)
        )
    """,
}


def _existing_tables(con) -> set[str]:
    """当前库里已有的表名。"""
    rows = con.execute("SELECT table_name FROM duckdb_tables()").fetchall()
    return {r[0] for r in rows}


def ensure_schema(con=None) -> list[str]:
    """幂等建表，返回本次实际新建的表名（已有表跳过）。

    `con` 为 None 时按 `paths.WAREHOUSE` 建连接并在用完后关闭；传入连接则由
    调用方负责关闭。已有库上调用是空操作：DDL 全部带 IF NOT EXISTS，
    不会 DROP、不会 ALTER、不会写数据。
    """
    from etf_rotation.data.paths import WAREHOUSE

    own = con is None
    if own:
        con = duckdb.connect(str(WAREHOUSE))
    try:
        before = _existing_tables(con)
        for ddl in TABLES.values():
            con.execute(ddl)
        after = _existing_tables(con)
        return sorted(after - before)
    finally:
        if own:
            con.close()
