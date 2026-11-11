"""双源口径对照：同一标的在 tushare 与 yahoo 的日收益差异。

只比日收益，不比价格水平：两源的复权锚点不同，价格绝对值天然不等，
只有「每日涨跌」在同一口径上可比。产物写 `reports/source_crosscheck.json`，
不回写 warehouse，不参与回测。

用法：python scripts/crosscheck_sources.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from etf_rotation.data import paths  # noqa: E402

# tushare ticker → yahoo ticker。同一只 ETF 在不同源的后缀不同。
TICKER_PAIRS: dict[str, str] = {
    "513100.SH": "513100.SS",
    "518880.SH": "518880.SS",
}

OUT_PATH = ROOT / "reports/source_crosscheck.json"

_TRADING_DAYS = 244


def _ann_ret(returns: pd.Series) -> float:
    """年化收益：按 244 个交易日复利。"""
    if returns.empty:
        return float("nan")
    return float((1.0 + returns).prod() ** (_TRADING_DAYS / len(returns)) - 1.0)


def compare(ts_close: pd.Series, yh_close: pd.Series) -> dict:
    """比对两条收盘价序列的日收益。

    `ann_ret_diff` 固定为 `ann_ret(ts) - ann_ret(yh)`，正值表示 tushare 那边更高。
    缺日直接丢，不做前向填充：填充会伪造零收益，把差异压低。
    """
    ts = pd.Series(ts_close).dropna()
    yh = pd.Series(yh_close).dropna()
    idx = ts.index.intersection(yh.index)
    ts, yh = ts.reindex(idx).sort_index(), yh.reindex(idx).sort_index()

    ts_ret = ts.pct_change().dropna()
    yh_ret = yh.pct_change().dropna()
    common = ts_ret.index.intersection(yh_ret.index)
    diff = (ts_ret.reindex(common) - yh_ret.reindex(common)).dropna()

    if diff.empty:
        return {
            "rows": int(len(idx)), "overlap_days": int(len(idx)),
            "corr_daily_ret": None, "ann_ret_diff": None,
            "max_abs_ret_diff": None, "max_abs_ret_diff_date": None,
        }

    corr = None
    if len(common) >= 2:
        value = ts_ret.reindex(common).corr(yh_ret.reindex(common))
        corr = None if pd.isna(value) else float(value)
    worst_day = diff.abs().idxmax()
    return {
        "rows": int(len(idx)),
        "overlap_days": int(len(idx)),
        "corr_daily_ret": corr,
        "ann_ret_diff": _ann_ret(ts_ret.reindex(common)) - _ann_ret(yh_ret.reindex(common)),
        "max_abs_ret_diff": float(diff.abs().max()),
        "max_abs_ret_diff_date": pd.Timestamp(worst_day).date().isoformat(),
    }


def load_yahoo_close(ticker: str, bars_path: Path) -> pd.Series:
    """从 yahoo bronze 取后复权收盘价，索引是交易日。

    两处必须与 tushare 那边对齐：
    - tushare 用的是后复权价，所以这里要乘 `adj_factor` 再除以自身末日因子，
      直接用原始价会在除息日假报差异（2800.HK 实测最大 3.36%）。
    - 成交量 0 且四价相等的行是停牌占位，不是行情，参与日收益会把相关性压低。
    """
    bars = pd.read_parquet(bars_path)
    sel = bars[bars["ticker"] == ticker].copy()
    if sel.empty:
        return pd.Series(dtype="float64")

    ohlc = ("open", "high", "low", "close")
    if all(c in sel.columns for c in ohlc):
        live = ~(
            (pd.to_numeric(sel["volume"], errors="coerce").fillna(0.0) == 0)
            & (sel["open"] == sel["high"])
            & (sel["high"] == sel["low"])
            & (sel["low"] == sel["close"])
        )
        sel = sel[live]

    close = pd.to_numeric(sel["close"], errors="coerce")
    if "adj_factor" in sel.columns:
        factor = pd.to_numeric(sel["adj_factor"], errors="coerce").fillna(1.0)
        last = float(factor.iloc[-1]) if len(factor) else 1.0
        if last > 0:
            close = close * factor / last

    return pd.Series(
        close.to_numpy(),
        index=pd.DatetimeIndex(pd.to_datetime(sel["ts"])),
        name=ticker,
    ).sort_index()


def _load_tushare_close() -> pd.DataFrame:
    """取 pipeline 用的后复权收盘价面板（交易日 × ticker）。"""
    from etf_rotation import pipeline

    close, _, _ = pipeline.load_prices()
    return close


def main() -> int:
    if not paths.YAHOO_BARS.exists():
        print(f"yahoo bronze missing at {paths.YAHOO_BARS}; run scripts/fetch_yahoo.py first")
        return 0

    try:
        close = _load_tushare_close()
    except Exception as err:  # noqa: BLE001 - warehouse 不可用时只提示，不报错退出
        print(f"cannot load tushare prices: {type(err).__name__}: {err}")
        return 0

    results: dict[str, dict] = {}
    skipped: dict[str, str] = {}
    for ts_ticker, yh_ticker in TICKER_PAIRS.items():
        if ts_ticker not in close.columns:
            skipped[ts_ticker] = "tushare 缺该标的"
            continue
        yh = load_yahoo_close(yh_ticker, paths.YAHOO_BARS)
        if yh.empty:
            skipped[ts_ticker] = f"yahoo 缺 {yh_ticker}"
            continue
        ts = close[ts_ticker].dropna()
        if ts.empty:
            skipped[ts_ticker] = "tushare 该标的无收盘价"
            continue
        results[ts_ticker] = compare(ts, yh)

    payload = {
        "note": "只比日收益，不比价格水平，价格水平差异来自复权锚点不同",
        "pairs": results,
        "skipped": skipped,
    }
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False,
                      default=lambda o: None)
    OUT_PATH.write_text(text, encoding="utf-8")

    for ticker, row in results.items():
        print(f"{ticker}: {row}")
    for ticker, why in skipped.items():
        print(f"skipped {ticker}: {why}")
    print(f"wrote {OUT_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
