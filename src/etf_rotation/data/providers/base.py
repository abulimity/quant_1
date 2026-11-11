"""数据源 provider 契约：统一的 bar 长表、标的表与日历表列定义。

各 provider 只负责把自家原始数据转成这里定义的列与单位，主键（symbol_id）
由 `data/curate.py` 统一分配，provider 不碰。
"""
from __future__ import annotations

import re
from typing import Protocol

import numpy as np
import pandas as pd

# bar 长表固定 12 列。价格是原币未复权价，复权靠 adj_factor 表达。
BAR_COLUMNS: tuple[str, ...] = (
    "ticker", "ts", "open", "high", "low", "close", "volume", "amount",
    "adj_factor", "currency", "exchange", "calendar",
)

# 成交量单位：lot 为手（1 手 = 100 股），share 为股。
VOLUME_UNITS: tuple[str, ...] = ("lot", "share")

# 标的表列。
SYMBOL_COLUMNS: tuple[str, ...] = (
    "ticker", "name", "currency", "exchange", "calendar", "listed_on", "volume_unit",
)

# 交易日历表列。
CALENDAR_COLUMNS: tuple[str, ...] = (
    "exchange", "ts", "is_open", "session_close_utc", "source",
)

_CURRENCY_RE = re.compile(r"^[A-Z]{3}$")


class Provider(Protocol):
    """数据源协议：输出契约长表，不输出 symbol_id。"""

    name: str
    volume_unit: str

    def fetch_bars(self, tickers: list[str], start: str, end: str) -> pd.DataFrame:
        """抓取区间内的日线，返回 BAR_COLUMNS 长表。"""
        ...

    def fetch_symbols(self, tickers: list[str] | None = None) -> pd.DataFrame:
        """抓取标的静态信息，返回 SYMBOL_COLUMNS 表。"""
        ...

    def fetch_calendar(self, start: str, end: str) -> pd.DataFrame:
        """抓取交易日历，返回 CALENDAR_COLUMNS 表。"""
        ...


def validate_bars(df: pd.DataFrame) -> pd.DataFrame:
    """校验 bar 长表契约，通过时返回入参同一对象，失败抛 ValueError 列出全部问题。"""
    problems: list[str] = []

    unexpected = sorted(set(df.columns) - set(BAR_COLUMNS))
    if unexpected:
        problems.append(f"unexpected columns: {', '.join(unexpected)}")

    missing = [c for c in BAR_COLUMNS if c not in df.columns]
    if missing:
        problems.append(f"missing columns: {', '.join(missing)}")

    # 缺列时后续逐列检查会 KeyError，先把能查的都查完再抛
    if not missing:
        ts = df["ts"]
        if isinstance(ts.dtype, pd.DatetimeTZDtype):
            problems.append("ts must be tz-naive")
        elif not pd.api.types.is_datetime64_any_dtype(ts):
            problems.append(f"ts is not datetime64 (dtype={ts.dtype})")
        else:
            bad_ts = int(ts.isna().sum())
            if bad_ts:
                problems.append(f"ts must not be NaT: {bad_ts} rows")
            intraday = int((ts != ts.dt.normalize()).sum())
            if intraday:
                problems.append(f"ts must be a date without intraday time: {intraday} rows")

        dup = int(df.duplicated(["ticker", "ts"]).sum())
        if dup:
            problems.append(f"duplicate (ticker, ts) rows: {dup}")

        adj = pd.to_numeric(df["adj_factor"], errors="coerce")
        bad_adj = int((~np.isfinite(adj) | (adj <= 0)).sum())
        if bad_adj:
            problems.append(f"adj_factor must be finite and > 0: {bad_adj} bad rows")

        vol = pd.to_numeric(df["volume"], errors="coerce")
        bad_vol = int((~np.isfinite(vol) | (vol < 0)).sum())
        if bad_vol:
            problems.append(f"volume must be finite and >= 0: {bad_vol} bad rows")

        cur = df["currency"]
        bad_cur = int(
            cur.isna().sum()
            + (~cur.fillna("").astype(str).str.match(_CURRENCY_RE)).sum()
        )
        if bad_cur:
            problems.append(f"currency must match ^[A-Z]{{3}}$: {bad_cur} bad rows")

        for col in ("exchange", "calendar"):
            vals = df[col]
            bad = int(vals.isna().sum() + (vals.fillna("").astype(str).str.strip() == "").sum())
            if bad:
                problems.append(f"{col} must not be empty: {bad} bad rows")

    if problems:
        raise ValueError("bars validation failed: " + "; ".join(problems))
    return df
