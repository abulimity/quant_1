import math
from typing import Any

import numpy as np
import pandas as pd


_REQUIRED_EQUITY = {"equity", "return", "cash", "fees"}


def evaluate_metrics(metrics: dict[str, Any], thresholds: dict[str, dict[str, float]]) -> dict[str, Any]:
    if metrics.get("schema_version") != 1 or not isinstance(metrics.get("metrics"), dict):
        raise ValueError("metrics schema must be version 1")
    criteria = []
    not_applicable = {}
    for name, bounds in thresholds.items():
        if not isinstance(bounds, dict) or not bounds or set(bounds) - {"min", "max"}:
            raise ValueError(f"threshold for {name} must define min or max")
        if any(not isinstance(value, (int, float)) or not math.isfinite(value) for value in bounds.values()):
            raise ValueError(f"threshold for {name} must be numeric")
        actual = metrics["metrics"].get(name)
        if actual is None:
            reason = metrics.get("not_applicable", {}).get(name, "metric is unavailable")
            not_applicable[name] = reason
            criteria.append({"metric": name, "actual": None, "min": bounds.get("min"), "max": bounds.get("max"), "satisfied": None, "not_applicable": reason})
            continue
        lower, upper = bounds.get("min"), bounds.get("max")
        criteria.append({
            "metric": name, "actual": actual, "min": lower, "max": upper,
            "satisfied": (lower is None or actual >= lower) and (upper is None or actual <= upper),
        })
    return {"schema_version": 1, "criteria": criteria, "not_applicable": not_applicable}


def calculate_metrics(
    equity: pd.DataFrame,
    holdings: pd.DataFrame,
    trades: pd.DataFrame,
    benchmark_returns: pd.Series | None = None,
) -> dict[str, Any]:
    if not isinstance(equity, pd.DataFrame) or equity.empty:
        raise ValueError("equity must be a non-empty DataFrame")
    missing = _REQUIRED_EQUITY - set(equity.columns)
    if missing:
        raise ValueError("equity missing columns: " + ", ".join(sorted(missing)))
    if not isinstance(holdings, pd.DataFrame) or not holdings.index.equals(equity.index):
        raise ValueError("holdings must align with equity dates")
    if not isinstance(trades, pd.DataFrame):
        raise ValueError("trades must be a DataFrame")
    values = equity[["equity", "return", "cash", "fees"]].to_numpy(dtype=float)
    if not np.isfinite(values).all() or (equity["equity"] <= 0).any():
        raise ValueError("equity values must be finite and positive")

    nav = equity["equity"].astype(float)
    returns = equity["return"].astype(float).iloc[1:]
    daily_vol = float(returns.std(ddof=1)) if len(returns) > 1 else math.nan
    annual_return = float((nav.iloc[-1] / nav.iloc[0]) ** (252 / (len(nav) - 1)) - 1) if len(nav) > 1 else math.nan
    annual_vol = daily_vol * math.sqrt(252) if math.isfinite(daily_vol) else math.nan
    sharpe = float(returns.mean() / daily_vol * math.sqrt(252)) if math.isfinite(daily_vol) and daily_vol > 0 else math.nan
    drawdown = nav / nav.cummax() - 1
    max_drawdown = float(drawdown.min())
    total_fees = float(equity["fees"].abs().sum())
    total_return = float(nav.iloc[-1] / nav.iloc[0] - 1)
    cash_ratio = float((equity["cash"] / nav).mean())
    prior_equity = nav.shift(1).fillna(nav.iloc[0])
    turnover = math.nan
    if {"Date", "price", "quantity"}.issubset(trades.columns):
        trade_dates = pd.to_datetime(trades["Date"]).dt.normalize()
        date_index = pd.DatetimeIndex(equity.index).normalize()
        amounts = (trades["price"].astype(float) * trades["quantity"].astype(float)).abs()
        daily_amounts = amounts.groupby(trade_dates).sum().reindex(date_index, fill_value=0)
        turnover = float((daily_amounts.to_numpy() / prior_equity.to_numpy()).mean())

    metrics: dict[str, float | None] = {
        "annual_return": annual_return,
        "annual_volatility": annual_vol,
        "sharpe": sharpe,
        "max_drawdown": max_drawdown,
        "calmar": annual_return / abs(max_drawdown) if math.isfinite(annual_return) and max_drawdown < 0 else math.nan,
        "turnover": turnover,
        "total_fees": total_fees,
        "fee_to_return": total_fees / total_return if total_return > 0 else math.nan,
        "cash_ratio": cash_ratio,
        "benchmark_return_difference": math.nan,
        "benchmark_volatility_difference": math.nan,
    }
    not_applicable: dict[str, str] = {}
    if not math.isfinite(metrics["sharpe"]):
        not_applicable["sharpe"] = "daily return standard deviation is zero or unavailable"
    if not math.isfinite(metrics["calmar"]):
        not_applicable["calmar"] = "maximum drawdown is zero or annual return is unavailable"
    if not math.isfinite(metrics["turnover"]):
        not_applicable["turnover"] = "trade date, price, or quantity is missing"
    if not math.isfinite(metrics["fee_to_return"]):
        not_applicable["fee_to_return"] = "cumulative strategy return is not positive"
    if benchmark_returns is not None:
        benchmark = benchmark_returns.reindex(equity.index).astype(float).iloc[1:]
        if len(benchmark) == len(returns) and np.isfinite(benchmark.to_numpy()).all():
            benchmark_return = float((1 + benchmark).prod() - 1)
            benchmark_volatility = float(benchmark.std(ddof=1) * math.sqrt(252)) if len(benchmark) > 1 else math.nan
            metrics["benchmark_return_difference"] = total_return - benchmark_return
            metrics["benchmark_volatility_difference"] = annual_vol - benchmark_volatility if math.isfinite(annual_vol) and math.isfinite(benchmark_volatility) else math.nan
            if not math.isfinite(metrics["benchmark_volatility_difference"]):
                not_applicable["benchmark_volatility_difference"] = "benchmark volatility is unavailable"
        else:
            not_applicable["benchmark_returns"] = "benchmark returns do not match the experiment dates"
    else:
        not_applicable["benchmark_returns"] = "benchmark returns were not supplied"

    clean_metrics = {key: float(value) if math.isfinite(value) else None for key, value in metrics.items()}
    return {
        "schema_version": 1,
        "formula_version": 1,
        "metadata": {
            "formula_version": 1,
            "annualization_days": 252,
            "sample_start": pd.Timestamp(nav.index[0]).isoformat(),
            "sample_end": pd.Timestamp(nav.index[-1]).isoformat(),
            "trading_days": len(nav),
        },
        "metrics": clean_metrics,
        "not_applicable": not_applicable,
    }
