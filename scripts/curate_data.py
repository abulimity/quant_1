"""把 bronze parquet curation 进 warehouse（bars_daily / close_adj / trading_calendar / symbols）。

多源口径：只处理 `SourceSpec.feeds_warehouse=True` 的源（本期只有 tushare）。
每个源由 `curate.load_contract` 读 bronze 并转成统一 bar 长表，`curate.merge_sources`
合表，`curate.assign_symbol_ids` 分配主键（已有映射就地保留，不重排）。
"""
from __future__ import annotations

import duckdb
import pandas as pd

from etf_rotation.data import curate, providers, snapshot, sources
from etf_rotation.data.paths import WAREHOUSE

SNAPSHOT_ID = "curated-1"


def _read_parquet(path) -> pd.DataFrame:
    """用 duckdb 读单个 parquet（比 pandas 更快、省内存）。"""
    con = duckdb.connect()
    try:
        return con.execute(
            "SELECT * FROM read_parquet('{}')".format(path.as_posix())).fetchdf()
    finally:
        con.close()


def _symbols_for(spec) -> pd.DataFrame:
    """从源声明的 symbols 文件取 ticker 维度信息，补齐真值字段。

    tushare bronze 的 symbols 表带 `name` 与 `listed_on`，取过来；`exchange` 与
    `calendar` 一律按 ticker 后缀与交易所映射重推，不用 bronze 的脏列（实测
    exchange 列 2861 行全是 XSHG，calendar 列也是）。
    """
    if spec.name != "tushare":
        raise ValueError(f"unsupported source for symbols: {spec.name!r}")
    from etf_rotation.data.providers import tushare as tushare_provider

    raw = _read_parquet(spec.symbols)
    tickers = raw["ticker"].astype(str)
    exchange = [tushare_provider.exchange_for_ticker(t) for t in tickers]
    return pd.DataFrame({
        "ticker": tickers.values,
        "exchange": exchange,
        "calendar": [curate.calendar_for_exchange(e) for e in exchange],
        "currency": "CNY",
        "name": raw["name"].values if "name" in raw.columns else None,
        "listed_on": raw["listed_on"].values if "listed_on" in raw.columns else pd.NaT,
        "volume_unit": spec.default_volume_unit,
    })


def _existing_symbols(con) -> pd.DataFrame | None:
    """读 warehouse 已有的 symbol_id → ticker 映射；没有表时返回 None。"""
    try:
        df = con.execute("SELECT symbol_id, ticker FROM symbols").fetchdf()
    except duckdb.CatalogException:
        return None
    return df if len(df) else None


def _adjusted_close_from_contract(bars: pd.DataFrame) -> pd.DataFrame:
    """后复权收盘价：close × adj_factor / adj_factor_first。

    口径：复权因子按标的分块、按时间升序 `bfill`（停牌日取时间上下一有效因子），
    基准取该标的**最早一期**的因子。分块 + 升序是本实现的正确性来源，不依赖
    bronze 的落盘顺序。

    注意：现有 bronze 恰好是倒序落盘，旧实现的「全表 ffill + 末值基准」在这份数据上
    与这里逐值相等（实测 2724037 行零差异）。但那是写入顺序的巧合，重新抓数（升序
    落盘）后两者会分叉，所以不要把「零差异」当成跨数据集的保证。
    """
    work = bars.sort_values(["ticker", "ts"]).copy()
    work["adj_factor"] = (
        work.groupby("ticker", sort=False)["adj_factor"].bfill().fillna(1.0))
    basis = work.groupby("ticker", sort=False)["adj_factor"].transform("first")
    work["close_adj"] = work["close"] * work["adj_factor"] / basis
    return work


def main(snapshot_id: str = SNAPSHOT_ID) -> None:
    """按源读 bronze、合表、分配主键，写入 warehouse 的四个表。

    snapshot_id 用于标记数据版本；同一 snapshot 重复写入会先删旧行再插入，保证可重复运行。
    """
    providers.load_builtin()
    feeding = [spec for spec in sources.all_sources() if spec.feeds_warehouse]
    if not feeding:
        raise SystemExit("no warehouse-feeding source declared in data/sources.py")

    contract_frames: list[pd.DataFrame] = []
    symbol_frames: list[pd.DataFrame] = []
    source_by_ticker: dict[str, str] = {}
    for spec in feeding:
        # 主源不能半套：bars / symbols / 复权表任一缺失都直接报错
        required = [spec.bars, spec.symbols, *spec.extra]
        missing = [p for p in required if p is None or not p.exists()]
        if missing:
            raise SystemExit(
                f"{spec.name}: bronze missing -> " + ", ".join(str(p) for p in missing))
        contract = curate.load_contract(spec)
        contract_frames.append(contract)
        symbol_frames.append(_symbols_for(spec))
        for ticker in contract["ticker"].unique():
            source_by_ticker[str(ticker)] = spec.name

    merged = curate.merge_sources(contract_frames)
    symbols = pd.concat(symbol_frames, ignore_index=True).drop_duplicates("ticker")

    issues = curate.validate_ohlcv(
        merged.assign(symbol_id=pd.factorize(merged["ticker"])[0]))
    if any(issues.values()):
        print("WARNING data issues:", issues)

    con = duckdb.connect(str(WAREHOUSE))
    try:
        existing = _existing_symbols(con)
        bars, sym_out = curate.assign_symbol_ids(merged, symbols, existing)

        # 成交额按每个标的自己的成交量单位现算，覆盖契约里的值
        unit_by_ticker = dict(zip(sym_out["ticker"], sym_out["volume_unit"]))
        unit = bars["ticker"].map(unit_by_ticker).fillna(feeding[0].default_volume_unit)
        bars["amount"] = curate.amount_by_unit(bars["volume"], bars["close"], unit)

        adjusted = _adjusted_close_from_contract(bars)
        currency_by_id = dict(zip(sym_out["symbol_id"], sym_out["currency"]))
        source_by_id = bars["ticker"].map(source_by_ticker)

        now = pd.Timestamp.now()
        bars_out = bars[[
            "symbol_id", "ts", "open", "high", "low", "close", "volume",
        ]].copy()
        bars_out = bars_out.assign(
            currency=bars_out["symbol_id"].map(currency_by_id),
            close_utc=pd.NaT, available_utc=now,
            source=source_by_id.values, downloaded_at=now,
            snapshot_id=snapshot_id, amount=bars["amount"].values,
        )
        bars_out = bars_out[[
            "symbol_id", "ts", "open", "high", "low", "close", "volume", "currency",
            "close_utc", "available_utc", "source", "downloaded_at", "snapshot_id", "amount",
        ]]

        close_out = adjusted[["symbol_id", "ts", "close_adj", "adj_factor"]].copy()
        close_out = close_out.assign(
            method="fund_adj_forward", available_utc=now,
            source=adjusted["ticker"].map(source_by_ticker).values,
            snapshot_id=snapshot_id,
        )
        close_out = close_out[[
            "symbol_id", "ts", "close_adj", "adj_factor", "method",
            "available_utc", "source", "snapshot_id",
        ]]

        # 本期只写 A 股一份日历，跨市场日历会让 trading_days 返回重复日期
        cal = curate.build_calendar_from_bars(bars, "CN", feeding[0].name)

        con.execute("BEGIN TRANSACTION")
        try:
            con.execute("ALTER TABLE symbols ADD COLUMN IF NOT EXISTS volume_unit VARCHAR")
            con.register("sym_out", sym_out)
            con.register("bars_out", bars_out)
            con.register("close_out", close_out)
            con.register("cal", cal)
            # 先删后插必须整体成事或整体不成事：中途撞主键不能让旧行已经删掉
            con.execute(
                "INSERT OR REPLACE INTO symbols "
                "(symbol_id, ticker, exchange, calendar, currency, name, listed_on, volume_unit) "
                "SELECT symbol_id, ticker, exchange, calendar, currency, name, listed_on, volume_unit "
                "FROM sym_out"
            )
            con.execute("DELETE FROM bars_daily WHERE snapshot_id = ?", [snapshot_id])
            con.execute("DELETE FROM close_adj WHERE snapshot_id = ?", [snapshot_id])
            con.execute(
                "INSERT INTO bars_daily "
                "(symbol_id, ts, open, high, low, close, volume, currency, close_utc, "
                "available_utc, source, downloaded_at, snapshot_id, amount) "
                "SELECT symbol_id, ts, open, high, low, close, volume, currency, close_utc, "
                "available_utc, source, downloaded_at, snapshot_id, amount FROM bars_out"
            )
            con.execute(
                "INSERT INTO close_adj "
                "(symbol_id, ts, close_adj, adj_factor, method, available_utc, source, snapshot_id) "
                "SELECT symbol_id, ts, close_adj, adj_factor, method, available_utc, source, "
                "snapshot_id FROM close_out"
            )
            con.execute(
                "INSERT OR REPLACE INTO trading_calendar "
                "(exchange, ts, is_open, session_close_utc, source) "
                "SELECT exchange, ts, is_open, session_close_utc, source FROM cal"
            )
        except Exception:
            con.execute("ROLLBACK")
            raise
        con.execute("COMMIT")
        # 写库结束后固化指纹清单：之后 verify_warehouse 用它判断库有没有被换过
        manifest = snapshot.write_warehouse_manifest(con)
    finally:
        con.close()

    print(
        f"curated {len(bars_out)} bars; {len(close_out)} close_adj; "
        f"{len(cal)} calendar days; {len(sym_out)} symbols"
    )
    print(f"warehouse fingerprint: {manifest}")


if __name__ == "__main__":
    main()
