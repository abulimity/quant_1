"""抓取 yahoo 港美 ETF 日线到 bronze。

只写 bronze，不调 curate、不写 warehouse：yahoo 目前是补充源
（`sources.all_sources()` 里 `feeds_warehouse=False`），进主表属独立一期。

用法：python scripts/fetch_yahoo.py [START] [END] [--tickers FILE] [--out DIR]
默认区间 2015-01-01 ~ 2026-07-31。不支持增量追加，每次全量覆盖写。
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from etf_rotation.data import paths  # noqa: E402
from etf_rotation.data.providers import base  # noqa: E402
from etf_rotation.data.providers.yahoo import YahooProvider  # noqa: E402

DEFAULT_TICKERS: tuple[str, ...] = (
    "SPY", "QQQ", "IWM", "TLT", "GLD", "2800.HK", "2828.HK", "3033.HK",
)


def _provider() -> YahooProvider:
    """构造 provider。测试 monkeypatch 这个模块级名字。"""
    return YahooProvider()


def _atomic_write(frame: pd.DataFrame, path: Path) -> None:
    """先写同目录临时文件，再 `os.replace` 原子替换，避免中断留半截文件。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    frame.to_parquet(tmp, index=False)
    os.replace(tmp, path)


def _read_tickers(path: Path) -> list[str]:
    """一行一个 ticker，忽略空行与 # 注释。"""
    out: list[str] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        token = line.split("#", 1)[0].strip()
        if token:
            out.append(token)
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="抓取 yahoo 港美 ETF 日线到 bronze")
    ap.add_argument("start", nargs="?", default="2015-01-01")
    ap.add_argument("end", nargs="?", default="2026-07-31")
    ap.add_argument("--tickers", default=None, help="ticker 清单文件，一行一个")
    ap.add_argument("--out", default=None, help="落盘目录，默认 data/bronze/yahoo")
    args = ap.parse_args(argv)

    tickers = list(DEFAULT_TICKERS)
    if args.tickers:
        tickers = _read_tickers(Path(args.tickers))
    if not tickers:
        print("no tickers given")
        return 1

    out_dir = Path(args.out) if args.out else None
    if out_dir is not None:
        bars_path = out_dir / "bars_daily.parquet"
        symbols_path = out_dir / "symbols.parquet"
    else:
        # 未给 --out 时完全听 paths：这样 ETF_YAHOO_* 覆盖才真正生效
        bars_path = paths.YAHOO_BARS
        symbols_path = paths.YAHOO_SYMBOLS
    out_dir = bars_path.parent

    provider = _provider()
    # 单次调用：provider 内部已逐标的降级（单只失败记日志后继续），
    # 这里再逐只调用会把同一帧拼多次，重复 (ticker, ts) 会被契约拒绝。
    bars = provider.fetch_bars(tickers, args.start, args.end)
    if bars is None or bars.empty:
        print(f"no bars returned for {tickers}")
        return 1

    try:
        base.validate_bars(bars)
    except ValueError as err:
        print(f"bars validation failed, nothing written: {err}")
        return 1

    got = set(bars["ticker"].unique())
    missing = [t for t in tickers if t not in got]
    symbols = provider.fetch_symbols(sorted(got))

    _atomic_write(bars, bars_path)
    _atomic_write(symbols, symbols_path)

    print(
        f"wrote {len(bars)} bars ({bars['ts'].min().date()}..{bars['ts'].max().date()}) "
        f"and {len(symbols)} symbols -> {out_dir}"
    )
    for ticker in missing:
        print(f"  missing {ticker}")
    return 0 if got else 1


if __name__ == "__main__":
    raise SystemExit(main())
