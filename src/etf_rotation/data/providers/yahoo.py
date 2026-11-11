"""yahoo 数据源（港美 ETF 补充源）：只落 bronze，不进 warehouse。

抓数走 `Ticker.history`，不走 `yf.download`：后者用 `except Exception` 兜住一切
并返回空表，`YFRateLimitError` 永远传不出来。`history` 会显式重抛该异常，
但默认 `raise_errors=False` 时限速与「确实没数据」都表现为空表，所以空表同样当
可重试探子。
"""
from __future__ import annotations

import logging
import time

import numpy as np
import pandas as pd
import yfinance as yf

from etf_rotation.data.providers import register
from etf_rotation.data.providers.base import (
    BAR_COLUMNS,
    CALENDAR_COLUMNS,
    SYMBOL_COLUMNS,
    validate_bars,
)
from yfinance.exceptions import YFRateLimitError

__all__ = [
    "MAX_ATTEMPTS",
    "PREFIX_TO_CALENDAR",
    "PREFIX_TO_CURRENCY",
    "PREFIX_TO_EXCHANGE",
    "YFRateLimitError",
    "YahooProvider",
    "bars_from_raw",
    "classify_ticker",
]

log = logging.getLogger(__name__)

# 重试节奏：1.5 * 2**i + 抖动。抖动是常量，测试才能确定地断言调用次数。
MAX_ATTEMPTS = 4
_JITTER = 0.25

PREFIX_TO_EXCHANGE: dict[str, str] = {
    "": "XNYS", ".HK": "XHKG", ".SS": "XSHG", ".SZ": "XSHE", ".L": "XLON", ".T": "XTKS",
}
PREFIX_TO_CALENDAR: dict[str, str] = {
    "": "US", ".HK": "HK", ".SS": "CN", ".SZ": "CN", ".L": "UK", ".T": "JP",
}
PREFIX_TO_CURRENCY: dict[str, str] = {
    "": "USD", ".HK": "HKD", ".SS": "CNY", ".SZ": "CNY", ".L": "GBP", ".T": "JPY",
}

# 可重试的异常类名。curl_cffi 的 RequestException 继承 OSError，实测它的 MRO 是
# RequestException → CurlError → OSError，所以不要写 requests.exceptions.RequestException。
_TRANSIENT_NAMES = {
    "Timeout", "TimeoutError", "ConnectionError", "ConnectTimeout", "ReadTimeout",
    "ChunkedEncodingError", "RemoteDisconnected", "RequestsError",
}


def _suffix(ticker: str) -> str:
    """取 ticker 的市场后缀，无后缀返回空串。"""
    if "." not in ticker:
        return ""
    return "." + ticker.rsplit(".", 1)[1].upper()


def classify_ticker(ticker: str) -> tuple[str, str, str]:
    """按后缀判定 `(exchange, calendar, currency)`，未知后缀抛 ValueError。"""
    suffix = _suffix(ticker)
    try:
        return (
            PREFIX_TO_EXCHANGE[suffix],
            PREFIX_TO_CALENDAR[suffix],
            PREFIX_TO_CURRENCY[suffix],
        )
    except KeyError:
        raise ValueError(f"unsupported ticker suffix {suffix!r} in {ticker!r}") from None


def _fetch_raw(ticker: str, start: str, end: str) -> pd.DataFrame:
    """调一次 yfinance。`auto_adjust=False` 才能同时拿到 Close 与 Adj Close。"""
    return yf.Ticker(ticker).history(
        start=start, end=end, auto_adjust=False, actions=False, interval="1d",
    )


def _get_info(ticker: str) -> dict:
    """取标的静态信息。失败时返回空字典，调用方让名字退回 ticker。"""
    try:
        return yf.Ticker(ticker).get_info() or {}
    except Exception:  # noqa: BLE001 - 静态信息缺失不该中断抓数
        return {}


def _is_transient(err: BaseException) -> bool:
    """限速、超时、连接类异常可重试。"""
    if isinstance(err, YFRateLimitError):
        return True
    if isinstance(err, OSError):
        return True
    return type(err).__name__ in _TRANSIENT_NAMES


def _empty_bars() -> pd.DataFrame:
    """空结果也保留契约列与类型，落盘时才不会写出全 object 列。"""
    return pd.DataFrame({
        "ticker": pd.Series(dtype="object"),
        "ts": pd.Series(dtype="datetime64[ns]"),
        **{c: pd.Series(dtype="float64")
           for c in ("open", "high", "low", "close", "volume", "amount", "adj_factor")},
        "currency": pd.Series(dtype="object"),
        "exchange": pd.Series(dtype="object"),
        "calendar": pd.Series(dtype="object"),
    })


def bars_from_raw(ticker: str, raw: pd.DataFrame, volume_unit: str) -> pd.DataFrame:
    """把 `Ticker.history` 的平铺帧转成 bar 长表契约，纯函数。"""
    exchange, calendar, currency = classify_ticker(ticker)

    frame = raw.copy()
    if isinstance(frame.columns, pd.MultiIndex) or frame.columns.nlevels > 1:
        frame.columns = frame.columns.droplevel(0)

    if isinstance(frame.index, pd.DatetimeIndex) and frame.index.tz is not None:
        frame.index = frame.index.tz_localize(None)

    if frame.empty:
        return _empty_bars()

    frame = frame.reset_index().rename(columns={
        "Date": "ts", "index": "ts",
        "Open": "open", "High": "high", "Low": "low",
        "Close": "close", "Adj Close": "adj_close", "Volume": "volume",
    })
    if "ts" not in frame.columns:
        frame["ts"] = pd.NaT
    frame["ts"] = pd.to_datetime(frame["ts"]).dt.tz_localize(None)

    close = pd.to_numeric(frame["close"], errors="coerce")
    adj_close = pd.to_numeric(frame.get("adj_close"), errors="coerce")
    ratio = adj_close / close
    # Close 为 0 时比值是 inf，Adj Close 全 NaN 时是 NaN：两种情况都落回 1.0
    good = np.isfinite(ratio) & (ratio > 0)
    frame["adj_factor"] = ratio.where(good, 1.0)

    mult = 100.0 if volume_unit == "lot" else 1.0
    volume = pd.to_numeric(frame["volume"], errors="coerce").fillna(0.0)
    frame["volume"] = volume
    frame["amount"] = close * volume * mult

    frame["ticker"] = ticker
    frame["currency"] = currency
    frame["exchange"] = exchange
    frame["calendar"] = calendar

    out = frame.loc[:, list(BAR_COLUMNS)].sort_values("ts").reset_index(drop=True)
    return validate_bars(out)


class YahooProvider:
    """yahoo 补充源。成交量单位是股，输出比例复权因子。"""

    name = "yahoo"
    volume_unit = "share"

    def fetch_bars(self, tickers: list[str], start: str, end: str) -> pd.DataFrame:
        if not tickers:
            return _empty_bars()

        frames: list[pd.DataFrame] = []
        errors: dict[str, str] = {}
        empty: list[str] = []

        for ticker in tickers:
            raw = None
            last_err: Exception | None = None
            for attempt in range(MAX_ATTEMPTS):
                try:
                    raw = _fetch_raw(ticker, start, end)
                    last_err = None
                except Exception as err:  # noqa: BLE001 - 逐标的降级，不吞 Ctrl-C
                    last_err = err
                    raw = None
                    if not _is_transient(err):
                        break
                if raw is not None and len(raw) > 0:
                    break
                if attempt + 1 < MAX_ATTEMPTS:
                    time.sleep(1.5 * 2 ** attempt + _JITTER)

            if raw is None or len(raw) == 0:
                if last_err is not None:
                    errors[ticker] = f"{type(last_err).__name__}: {last_err}"
                    log.warning("yahoo fetch failed for %s: %s", ticker, errors[ticker])
                else:
                    empty.append(ticker)
                    log.warning("yahoo returned no rows for %s (retries exhausted)", ticker)
                continue

            # 单只转契约失败只降级这一只，不能让一批抓数为它整体作废
            try:
                frames.append(bars_from_raw(ticker, raw, self.volume_unit))
            except ValueError as err:
                errors[ticker] = f"contract: {err}"
                log.warning("yahoo contract rejected %s: %s", ticker, err)

        if not frames:
            if tickers and len(errors) == len(tickers):
                raise RuntimeError(f"yahoo fetch failed for all tickers: {errors}")
            return _empty_bars()

        out = pd.concat(frames, ignore_index=True)
        return validate_bars(out)

    def fetch_symbols(self, tickers: list[str] | None = None) -> pd.DataFrame:
        names = list(tickers or [])
        rows = []
        for ticker in names:
            exchange, calendar, currency = classify_ticker(ticker)
            info = _get_info(ticker)
            listed_on = pd.NaT
            ms = info.get("firstTradeDateMilliseconds")
            if ms is not None:
                try:
                    listed_on = pd.to_datetime(int(ms), unit="ms")
                except (TypeError, ValueError):
                    listed_on = pd.NaT
            rows.append({
                "ticker": ticker,
                "name": info.get("shortName") or ticker,
                "currency": currency,
                "exchange": exchange,
                "calendar": calendar,
                "listed_on": listed_on,
                "volume_unit": self.volume_unit,
            })
        return pd.DataFrame(rows, columns=list(SYMBOL_COLUMNS))

    def fetch_calendar(self, start: str, end: str) -> pd.DataFrame:
        """跨市场日历留到后续计划：本期返回空表，只保证列齐。"""
        return pd.DataFrame({c: pd.Series(dtype="object") for c in CALENDAR_COLUMNS})


register(YahooProvider())
