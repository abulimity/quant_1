"""tushare 数据源：A 股 ETF 主源，成交量单位是手，复权因子是累计因子。

抓数路径逐交易日调 `fund_daily` / `fund_adj`，与 `scripts/fetch_etf_bars.py` 一致。
`to_contract` 同时服务两条路径：抓数时的 API 帧与 curate 时读出的 bronze 帧。
两条路径共用同一份转换代码，避免口径分叉。
"""
from __future__ import annotations

import logging
import time

import pandas as pd
import tushare as ts

from etf_rotation import config
from etf_rotation.data.providers import register
from etf_rotation.data.providers.base import (
    BAR_COLUMNS,
    CALENDAR_COLUMNS,
    SYMBOL_COLUMNS,
    validate_bars,
)

__all__ = [
    "EXCHANGE_BY_SUFFIX",
    "TushareProvider",
    "exchange_for_ticker",
    "symbols_from_fund_basic",
    "to_contract",
]

log = logging.getLogger(__name__)

# 交易所后缀到 ISO 市场代码。未知后缀抛 ValueError，不猜。
EXCHANGE_BY_SUFFIX: dict[str, str] = {"SH": "XSHG", "SZ": "XSHE", "BJ": "XBSE"}

# A 股 ETF 计价与日历：本期只覆盖中国大陆。
_CURRENCY = "CNY"
_CALENDAR = "CN"
_CALENDAR_EXCHANGE = "SSE"

_THROTTLE_SECONDS = 0.12
_PAGE_FIELDS = "ts_code,trade_date,open,high,low,close,vol,amount"
_FUND_BASIC_FIELDS = "ts_code,name,fund_type,invest_type,list_date,delist_date"


def request_index_daily(pro, ts_code: str, start: str, end: str) -> pd.DataFrame:
    """单次请求指数日线，统一输出 `ts_code/ts/close`。

    只发一次请求，重试策略留在调用方（`data/ingest.py` 保持原有 3 次 / 1.5 秒节奏）。
    """
    df = pro.index_daily(
        ts_code=ts_code,
        start_date=start.replace("-", ""),
        end_date=end.replace("-", ""),
    )
    if df is None or df.empty:
        return pd.DataFrame(columns=["ts_code", "ts", "close"])
    df = df.sort_values("trade_date")
    df["ts"] = pd.to_datetime(df["trade_date"], format="%Y%m%d")
    return df[["ts_code", "ts", "close"]]


def request_fund_basic(pro, fields: str = _FUND_BASIC_FIELDS) -> pd.DataFrame:
    """单次请求 ETF 基础信息（场内），`list_date` 转 datetime，脏日期置 NaT。"""
    df = pro.fund_basic(market="E", fields=fields)
    if df is None or df.empty:
        return pd.DataFrame(columns=fields.split(","))
    df = df.copy()
    df["list_date"] = pd.to_datetime(df["list_date"], format="%Y%m%d", errors="coerce")
    return df


def exchange_for_ticker(ticker: str) -> str:
    """由 ticker 后缀推交易所，未知后缀抛 ValueError。"""
    suffix = ticker.rsplit(".", 1)[-1].upper() if "." in ticker else ""
    try:
        return EXCHANGE_BY_SUFFIX[suffix]
    except KeyError:
        raise ValueError(f"unsupported ticker suffix {suffix!r} in {ticker!r}") from None


def _retry(fn, tries: int = 4, wait: float = 1.5):
    """指数退避重试：失败后等 wait * 2**i 秒。"""
    last: BaseException | None = None
    for i in range(tries):
        try:
            return fn()
        except Exception as err:  # noqa: BLE001 - tushare 只抛通用异常
            last = err
            if i == tries - 1:
                break
            time.sleep(wait * (2 ** i))
    raise RuntimeError(f"tushare call failed after {tries} tries: {last}")


def _normalize(frame: pd.DataFrame) -> pd.DataFrame:
    """把 API 形态与 bronze 形态统一成 ticker/ts/volume 列名。

    按列名探测，不按调用方区分：抓数来的是 ts_code/trade_date/vol，
    bronze 读出来的是 ticker/ts/volume。
    """
    m = frame.copy()
    if "ts_code" in m.columns and "ticker" not in m.columns:
        m = m.rename(columns={"ts_code": "ticker"})
    if "trade_date" in m.columns and "ts" not in m.columns:
        m["ts"] = pd.to_datetime(m["trade_date"], format="%Y%m%d", errors="coerce")
    if "vol" in m.columns and "volume" not in m.columns:
        m = m.rename(columns={"vol": "volume"})
    if "ts" in m.columns:
        m["ts"] = pd.to_datetime(m["ts"]).dt.tz_localize(None)
    return m


def _unit_multiplier(volume_unit: str) -> float:
    if volume_unit == "lot":
        return 100.0
    if volume_unit == "share":
        return 1.0
    raise ValueError(f"unknown volume unit: {volume_unit!r}")


def to_contract(
    rows: list[pd.DataFrame],
    symbols: pd.DataFrame,
    adj_rows: list[pd.DataFrame] | None = None,
    volume_unit: str = "lot",
) -> pd.DataFrame:
    """把多块日帧合成 bar 长表契约。

    `symbols` 至少含 `ticker` 与 `volume_unit`，缺 `volume_unit` 时用入参兜底。
    `adj_rows` 缺失时 `adj_factor` 全为 1.0。成交额按 `close × volume × 单位倍数`
    现算，丢弃源里的 `amount` 列：tushare 的 amount 单位是千元，与契约的元不同。
    """
    if not rows:
        return pd.DataFrame(columns=list(BAR_COLUMNS))

    frames = [_normalize(f) for f in rows if f is not None and not f.empty]
    if not frames:
        return pd.DataFrame(columns=list(BAR_COLUMNS))
    bars = pd.concat(frames, ignore_index=True)

    sym = symbols.copy()
    if "volume_unit" not in sym.columns:
        sym["volume_unit"] = volume_unit
    unit_by_ticker = dict(zip(sym["ticker"], sym["volume_unit"]))
    unit = bars["ticker"].map(unit_by_ticker).fillna(volume_unit)

    bars["volume"] = pd.to_numeric(bars["volume"], errors="coerce").fillna(0.0)
    close = pd.to_numeric(bars["close"], errors="coerce")
    mult = unit.map(lambda u: _unit_multiplier(str(u)))
    bars["amount"] = close * bars["volume"] * mult

    if adj_rows:
        adj_frames = [_normalize(f) for f in adj_rows if f is not None and not f.empty]
        if adj_frames:
            adj = pd.concat(adj_frames, ignore_index=True)
            adj = adj[["ticker", "ts", "adj_factor"]].drop_duplicates(["ticker", "ts"])
            bars = bars.merge(adj, on=["ticker", "ts"], how="left")
    if "adj_factor" not in bars.columns:
        bars["adj_factor"] = 1.0
    bars["adj_factor"] = pd.to_numeric(bars["adj_factor"], errors="coerce")

    # 停牌日（源里没有当日因子）沿用时间上更早交易日的因子：按标的、按 ts 升序 bfill。
    # 标的上市首日仍缺时兜底 1.0（视为未复权）。契约不允许 NaN，补齐必须在这里完成，
    # 上游 curate 才能拿到完整的比例因子。
    ordered = bars.sort_values(["ticker", "ts"])
    bars = ordered.assign(
        adj_factor=ordered.groupby("ticker", sort=False)["adj_factor"]
        .bfill()
        .fillna(1.0)
        .astype(float)
    )

    if "currency" in sym.columns:
        bars["currency"] = bars["ticker"].map(dict(zip(sym["ticker"], sym["currency"])))
    if "exchange" in sym.columns:
        bars["exchange"] = bars["ticker"].map(dict(zip(sym["ticker"], sym["exchange"])))
    if "calendar" in sym.columns:
        bars["calendar"] = bars["ticker"].map(dict(zip(sym["ticker"], sym["calendar"])))
    bars["currency"] = bars.get("currency", pd.Series(index=bars.index, dtype="object")).fillna(_CURRENCY)
    bars["exchange"] = bars.get("exchange", pd.Series(index=bars.index, dtype="object")).fillna(
        bars["ticker"].map(exchange_for_ticker))
    bars["calendar"] = bars.get("calendar", pd.Series(index=bars.index, dtype="object")).fillna(_CALENDAR)

    out = bars.loc[:, list(BAR_COLUMNS)].sort_values(["ticker", "ts"]).reset_index(drop=True)
    return validate_bars(out)


def symbols_from_fund_basic(fund_basic: pd.DataFrame) -> pd.DataFrame:
    """`fund_basic` 转标的表契约，币种与日历取真值，成交量单位是手。"""
    fb = fund_basic.copy()
    tickers = fb["ts_code"].astype(str)
    exchange = [exchange_for_ticker(t) for t in tickers]
    if "list_date" in fb.columns:
        listed_on = pd.to_datetime(fb["list_date"], format="%Y%m%d", errors="coerce")
    else:
        listed_on = pd.Series([pd.NaT] * len(fb), index=fb.index)
    out = pd.DataFrame({
        "ticker": tickers.values,
        "name": fb["name"].values if "name" in fb.columns else tickers.values,
        "currency": _CURRENCY,
        "exchange": exchange,
        "calendar": _CALENDAR,
        "listed_on": listed_on.values,
        "volume_unit": "lot",
    })
    return out.loc[:, list(SYMBOL_COLUMNS)]


class TushareProvider:
    """A 股 ETF 主源。缺 token 时取数方法抛 RuntimeError，导入期不炸。"""

    name = "tushare"
    volume_unit = "lot"

    def __init__(self, token: str | None = None) -> None:
        self._token = token

    def _pro(self):
        token = self._token or config.load_token()
        if not token:
            raise RuntimeError("TUSHARE_TOKEN missing")
        return ts.pro_api(token)

    def fetch_bars(self, tickers: list[str], start: str, end: str) -> pd.DataFrame:
        """逐交易日抓日线与复权因子，输出契约长表。"""
        pro = self._pro()
        want = set(tickers)
        cal = _retry(lambda: pro.trade_cal(
            exchange=_CALENDAR_EXCHANGE,
            start_date=start.replace("-", ""),
            end_date=end.replace("-", ""),
            is_open="1",
        ))
        days = list(cal["cal_date"]) if cal is not None and not cal.empty else []

        bar_parts: list[pd.DataFrame] = []
        adj_parts: list[pd.DataFrame] = []
        for day in days:
            day_df = _retry(lambda: pro.fund_daily(trade_date=day, fields=_PAGE_FIELDS))
            if day_df is not None and not day_df.empty:
                day_df = day_df.dropna(subset=["close"])
                if want:
                    day_df = day_df[day_df["ts_code"].isin(want)]
                if not day_df.empty:
                    bar_parts.append(day_df)
            adj_df = _retry(lambda: pro.fund_adj(trade_date=day))
            if adj_df is not None and not adj_df.empty:
                if want:
                    adj_df = adj_df[adj_df["ts_code"].isin(want)]
                if not adj_df.empty:
                    adj_parts.append(adj_df)
            time.sleep(_THROTTLE_SECONDS)

        if not bar_parts:
            return pd.DataFrame(columns=list(BAR_COLUMNS))

        found = sorted({t for part in bar_parts for t in part["ts_code"].unique()})
        symbols = pd.DataFrame({
            "ticker": found,
            "currency": _CURRENCY,
            "exchange": [exchange_for_ticker(t) for t in found],
            "calendar": _CALENDAR,
            "volume_unit": self.volume_unit,
        })
        return to_contract(bar_parts, symbols, adj_parts, self.volume_unit)

    def fetch_symbols(self, tickers: list[str] | None = None) -> pd.DataFrame:
        """抓 `fund_basic` 并转标的表；给了 tickers 就只留这些。"""
        pro = self._pro()
        fb = _retry(lambda: request_fund_basic(pro))
        if fb is None or fb.empty:
            return pd.DataFrame(columns=list(SYMBOL_COLUMNS))
        fb = fb.dropna(subset=["ts_code"]).drop_duplicates("ts_code")
        if tickers:
            fb = fb[fb["ts_code"].isin(set(tickers))]
        return symbols_from_fund_basic(fb)

    def fetch_calendar(self, start: str, end: str) -> pd.DataFrame:
        """SSE 开市日历。本期只写这一份，跨市场日历留到后续计划。"""
        pro = self._pro()
        cal = _retry(lambda: pro.trade_cal(
            exchange=_CALENDAR_EXCHANGE,
            start_date=start.replace("-", ""),
            end_date=end.replace("-", ""),
            is_open="1",
        ))
        if cal is None or cal.empty:
            return pd.DataFrame({c: pd.Series(dtype="object") for c in CALENDAR_COLUMNS})
        return pd.DataFrame({
            "exchange": _CALENDAR_EXCHANGE,
            "ts": pd.to_datetime(cal["cal_date"], format="%Y%m%d"),
            "is_open": True,
            "session_close_utc": pd.NaT,
            "source": self.name,
        }).sort_values("ts").reset_index(drop=True)


register(TushareProvider())
