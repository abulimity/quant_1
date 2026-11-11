"""数据校验与复权价重建（ml4t-validate-data 思路）。

数据层的三个职责：
  ① 校验：OHLC 一致性、缺失值、重复行——在进入策略之前把脏数据挡住
  ② 复权：把「原始价」转成「后复权价」，消除除权/拆分造成的虚假跳空
  ③ 多源落库：按源读 contract 长表、合表、分配主键
"""
from __future__ import annotations

import duckdb
import pandas as pd

from etf_rotation.data import sources
from etf_rotation.data.providers.base import BAR_COLUMNS

# 交易所到交易日历代码。本期只写 A 股一份日历，港美留到后续计划。
_CALENDAR_BY_EXCHANGE: dict[str, str] = {
    "XSHG": "CN", "XSHE": "CN", "XBSE": "CN",
    "XHKG": "HK",
    "XNYS": "US", "XNAS": "US", "ARCX": "US",
}

# 交易日历表的 exchange 取值：本期的日历都写成 SSE 一份。
_CALENDAR_EXCHANGE = "SSE"


def volume_unit_multiplier(volume_unit: str) -> float:
    """成交量单位到股的倍数：`lot` 100，`share` 1，未知单位抛 ValueError。"""
    if volume_unit == "lot":
        return 100.0
    if volume_unit == "share":
        return 1.0
    raise ValueError(f"unknown volume_unit: {volume_unit!r}")


def amount_from_volume(volume: pd.Series, close: pd.Series, volume_unit: str) -> pd.Series:
    """按成交量单位算成交额：`lot` 乘 100，`share` 乘 1，未知单位抛 ValueError。"""
    return (
        pd.to_numeric(volume, errors="coerce")
        * pd.to_numeric(close, errors="coerce")
        * volume_unit_multiplier(volume_unit)
    )


def amount_by_unit(
    volume: pd.Series, close: pd.Series, units: pd.Series,
) -> pd.Series:
    """逐行按各自标的的成交量单位算成交额（多源合表时用）。"""
    mult = units.map(volume_unit_multiplier).astype(float)
    return pd.to_numeric(volume, errors="coerce") * pd.to_numeric(close, errors="coerce") * mult


def merge_sources(frames: list[pd.DataFrame]) -> pd.DataFrame:
    """按 ticker + ts 纵向合并各源，同键冲突抛 ValueError 并给出冲突行数。"""
    usable = [f for f in frames if f is not None and not f.empty]
    if not usable:
        return pd.DataFrame(columns=list(BAR_COLUMNS))
    merged = pd.concat(usable, ignore_index=True)
    dup = int(merged.duplicated(["ticker", "ts"]).sum())
    if dup:
        raise ValueError(
            f"merge conflict: {dup} duplicated (ticker, ts) rows across sources")
    return merged


def assign_symbol_ids(
    bars: pd.DataFrame,
    symbols: pd.DataFrame,
    existing: pd.DataFrame | None = None,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """给 bars 与 symbols 分配 symbol_id。

    `existing` 为 None 时按 ticker 字典序从 1 连续编号（首次建库）。
    否则沿用 `existing` 的 ticker → symbol_id，新 ticker 从 `max + 1` 起按字典序追加。
    就地保留已有映射是本层最硬的约束：换号会让 `symbols` 指纹变，历史 run 的
    `data_snapshot_id` 全部失效。
    """
    tickers = sorted(set(symbols["ticker"].astype(str)))

    mapping: dict[str, int] = {}
    if existing is not None and len(existing) > 0:
        known = existing[["symbol_id", "ticker"]].dropna()
        mapping = {str(t): int(i) for t, i in zip(known["ticker"], known["symbol_id"])}
        next_id = int(known["symbol_id"].max()) + 1 if len(known) else 1
    else:
        next_id = 1

    for ticker in tickers:
        if ticker not in mapping:
            mapping[ticker] = next_id
            next_id += 1

    out_bars = bars.copy()
    out_bars["symbol_id"] = out_bars["ticker"].astype(str).map(mapping).astype("int64")

    out_symbols = symbols.copy()
    out_symbols["symbol_id"] = out_symbols["ticker"].astype(str).map(mapping).astype("int64")
    cols = ["symbol_id"] + [c for c in out_symbols.columns if c != "symbol_id"]
    out_symbols = out_symbols.loc[:, cols].sort_values("symbol_id").reset_index(drop=True)
    return out_bars, out_symbols


def calendar_for_exchange(exchange: str) -> str:
    """交易所代码推出交易日历代码，未知交易所抛 ValueError。"""
    try:
        return _CALENDAR_BY_EXCHANGE[exchange]
    except KeyError:
        raise ValueError(f"unsupported exchange: {exchange!r}") from None


def build_calendar_from_bars(
    bars: pd.DataFrame, calendar_code: str, source: str,
) -> pd.DataFrame:
    """从行情 ts 去重得到交易日历。

    本期 `exchange` 一律写 `SSE` 一份：同一交易日出现多市场行会让
    `calendar.trading_days` 返回重复日期（它的 SQL 没有 exchange 过滤条件），
    `shift_by_trading_days` 的交易日序号随之错位。跨市场日历属独立一期。
    """
    ts = pd.Series(pd.to_datetime(bars["ts"]).dt.date.unique())
    return pd.DataFrame({
        "exchange": _CALENDAR_EXCHANGE,
        "ts": pd.to_datetime(ts.sort_values()),
        "is_open": True,
        "session_close_utc": pd.NaT,
        "source": source,
    }).reset_index(drop=True)


def _read_parquet(path) -> pd.DataFrame:
    con = duckdb.connect()
    try:
        return con.execute(
            "SELECT * FROM read_parquet('{}')".format(path.as_posix())).fetchdf()
    finally:
        con.close()


def _load_tushare_contract(spec) -> pd.DataFrame:
    """读 tushare bronze 三件套并转 contract 长表。

    旧 bronze 的三处口径要在这里纠正：
    - 主键是 `symbol_id`，contract 用 ticker，需要还原（provider 不碰主键）；
    - `symbols.exchange` 列是脏的（实测 2861 行全是 XSHG），按 ticker 后缀重推；
    - `calendar` 列同样是脏的，用 `calendar_for_exchange` 现推。
    """
    from etf_rotation.data.providers import tushare as tushare_provider

    bars = _read_parquet(spec.bars)
    sym = _read_parquet(spec.symbols)
    adj = _read_parquet(spec.extra[0]) if spec.extra else pd.DataFrame()

    ticker_by_id = dict(zip(sym["symbol_id"], sym["ticker"]))
    bars = bars.assign(ticker=bars["symbol_id"].map(ticker_by_id))
    bars = bars.dropna(subset=["ticker"])

    tickers = sorted(bars["ticker"].unique())
    exchange = {t: tushare_provider.exchange_for_ticker(t) for t in tickers}
    symbols = pd.DataFrame({
        "ticker": tickers,
        "currency": "CNY",
        "exchange": [exchange[t] for t in tickers],
        "calendar": [calendar_for_exchange(exchange[t]) for t in tickers],
        "volume_unit": spec.default_volume_unit,
    })

    adj_frames: list[pd.DataFrame] = []
    if not adj.empty:
        adj = adj.assign(ticker=adj["symbol_id"].map(ticker_by_id)).dropna(subset=["ticker"])
        adj_frames.append(adj[["ticker", "ts", "adj_factor"]])

    return tushare_provider.to_contract(
        [bars], symbols, adj_frames, volume_unit=spec.default_volume_unit)


_CONTRACT_LOADERS = {"tushare": _load_tushare_contract}


def load_contract(spec, volume_unit: str | None = None) -> pd.DataFrame:
    """按源名读 bronze 并转成 bar 长表契约，未知源抛 ValueError。"""
    loader = _CONTRACT_LOADERS.get(spec.name)
    if loader is None:
        raise ValueError(
            f"unsupported source: {spec.name!r}; known: {', '.join(sorted(_CONTRACT_LOADERS))}")
    frame = loader(spec)
    if volume_unit is not None and volume_unit != spec.default_volume_unit:
        frame = frame.assign(amount=amount_from_volume(
            frame["volume"], frame["close"], volume_unit))
    return frame


def validate_ohlcv(bars: pd.DataFrame) -> dict:
    """OHLC 一致性、缺失收盘价、重复（symbol_id, ts）检查，返回各类问题计数。

    检查项与判据：
      high_lt_low     —— high < low：区间倒挂，说明行情源有脏数据
      close_outside_hl—— close 越出 [low, high]：收盘价不在当日区间内
      null_close      —— close 为空：无法估值，策略会跳过该点
      duplicates      —— (symbol_id, ts) 重复：join 后会放大行数，必须先去重
    """
    issues = {}
    issues["high_lt_low"] = int((bars["high"] < bars["low"]).sum())
    issues["close_outside_hl"] = int(
        ((bars["close"] > bars["high"]) | (bars["close"] < bars["low"])).sum()
    )
    issues["null_close"] = int(bars["close"].isna().sum())
    issues["duplicates"] = int(bars.duplicated(["symbol_id", "ts"]).sum())
    return issues


def adjusted_close(bars: pd.DataFrame, adj: pd.DataFrame) -> pd.DataFrame:
    """后复权收盘价 = close × adj_factor / 末日 adj_factor（以各标的最近一期为基准）。

    公式：close_adj = close × adj_factor / adj_factor_last
      —— adj_factor 为 tushare 的累计复权因子（分红送股后跳变）；
         除以该标的「最后一期」的因子，等价于把整条序列以最新一期为基准向前回溯调整，
         得到后复权序列（与研报 Wind 后复权口径的差异见 H9 假设）。
    停牌日的复权因子沿用上一有效值（ffill），再兜底为 1.0（视为未复权）。
    """
    m = bars.merge(adj, on=["symbol_id", "ts"], how="left")
    # 停牌日沿用上一有效复权因子：必须按标的分组，否则一只标的的因子会串到另一只
    m["adj_factor"] = m.groupby("symbol_id", sort=False)["adj_factor"].ffill().fillna(1.0)
    # 每个标的最后一期的复权因子（后复权基准）
    last = m.groupby("symbol_id")["adj_factor"].transform("last")
    # close_adj = close × adj_factor / adj_factor_last
    m["close_adj"] = m["close"] * m["adj_factor"] / last
    return m[["symbol_id", "ts", "close_adj"]]


def build_trading_calendar(bars: pd.DataFrame) -> pd.DataFrame:
    """从行情 ts 去重得到 A 股交易日（exchange=SSE）。

    回退方案：warehouse.trading_calendar 为空时，用行情表出现过的日期近似交易日。
    该近似的局限是「有行情的日期」不一定等于「开市日」（例如某标的当日全无成交），
    故仅作为回退，正常路径应使用真实交易日历。
    """
    return build_calendar_from_bars(bars, "CN", "tushare")
