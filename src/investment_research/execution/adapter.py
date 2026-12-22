import json
import os
import shutil
import tempfile
from pathlib import Path
from typing import Any

import bt
import numpy as np
import pandas as pd

from investment_research.strategy.interface import TargetWeights, validate_target_weights
from investment_research.evaluation import calculate_metrics, evaluate_metrics, write_equity_charts


class OpenRebalance(bt.algos.Algo):
    def __init__(self, gap_delay_pct: float, slippage_bps: float):
        super().__init__()
        self.gap_delay_pct = gap_delay_pct
        self.slippage = slippage_bps / 10000
        self.pending: dict[str, float] = {}

    def __call__(self, target):
        weights = target.temp.get("weights")
        if weights is None:
            return True
        opens = target.get_data("open_price")
        closes = target.get_data("close_price")
        now = target.now
        pending = set(self.pending)
        total_pending = sum(self.pending.values())
        if total_pending > 1:
            self.pending = {name: weight / total_pending for name, weight in self.pending.items()}
            total_pending = 1.0
        desired = dict(weights)
        desired.update(self.pending)
        new_names = [name for name in desired if name not in pending]
        total_new = sum(desired[name] for name in new_names)
        if total_new:
            scale = min(1.0, max(0.0, 1.0 - total_pending) / total_new)
            for name in new_names:
                desired[name] *= scale
        for name in list(target.children):
            if name not in desired and target.children[name].value:
                target.close(name, update=False)
        base = target.value
        for name, weight in desired.items():
            open_price = opens.loc[now, name]
            was_pending = name in pending
            child = target.children.get(name)
            current_weight = child.weight if child is not None else 0.0
            if pd.isna(open_price):
                if weight > current_weight:
                    self.pending[name] = weight
                continue
            target._create_child_if_needed(name)
            child = target.children[name]
            delta = weight - current_weight
            if delta > 0 and not was_pending:
                previous_close = closes.shift(1).loc[now, name]
                if pd.notna(previous_close) and open_price / previous_close - 1 >= self.gap_delay_pct:
                    self.pending[name] = weight
                    continue
            fill = open_price * (1 + self.slippage if delta > 0 else 1 - self.slippage)
            self._transact(target, child, delta * base, fill)
            if was_pending:
                self.pending.pop(name, None)
        target.root.update(now)
        return True

    @staticmethod
    def _transact(target, child, amount, price):
        if bt.core.is_zero(amount):
            return
        if child._needupdate or child.now != target.now:
            child.update(target.now)
        if bt.core.is_zero(price) or np.isnan(price):
            raise ValueError(f"invalid fill price for {child.name}: {price}")
        quantity = -child._position if bt.core.is_zero(amount + child._value) else amount / (price * child.multiplier)
        if bt.core.is_zero(quantity) or np.isnan(quantity):
            return
        if quantity != -child._position:
            full_outlay, _, _, _ = child.outlay(quantity, p=price)
            last_quantity = quantity
            last_gap = full_outlay - amount
            for _ in range(10000):
                if np.isclose(full_outlay, amount, rtol=bt.core.TOL):
                    break
                quantity -= (full_outlay - amount) / (price * child.multiplier)
                full_outlay, _, _, _ = child.outlay(quantity, p=price)
                if last_quantity == quantity or abs(full_outlay - amount) > abs(last_gap):
                    raise RuntimeError("commission adjustment did not converge")
                last_quantity, last_gap = quantity, full_outlay - amount
            else:
                raise RuntimeError("commission adjustment exceeded iteration limit")
        child.transact(quantity, update=False, update_self=False, price=price)


class CashInterest(bt.algos.Algo):
    def __init__(self, annual_rate: float):
        super().__init__()
        self.daily_rate = (1 + annual_rate) ** (1 / 252) - 1

    def __call__(self, target):
        if self.daily_rate and not target.bankrupt:
            target.adjust(target.capital * self.daily_rate, flow=False)
        return True


def run_backtest(
    target_weights: TargetWeights | pd.DataFrame,
    open_prices: pd.DataFrame,
    close_prices: pd.DataFrame,
    output_dir: Path,
    cost_bps: float,
    slippage_bps: float,
    cash_rate: float,
    gap_delay_pct: float,
    *,
    benchmark_returns: pd.Series | None = None,
    thresholds: dict[str, dict[str, float]] | None = None,
) -> dict[str, Any]:
    output_dir = Path(output_dir).resolve()
    if output_dir.exists():
        raise ValueError(f"experiment output already exists: {output_dir}")
    output_dir.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{output_dir.name}.", dir=output_dir.parent))
    try:
        weights_obj = target_weights if isinstance(target_weights, TargetWeights) else TargetWeights(target_weights)
        if not isinstance(close_prices, pd.DataFrame) or close_prices.empty:
            raise ValueError("close_prices must be a non-empty DataFrame")
        if not isinstance(open_prices, pd.DataFrame):
            raise ValueError("open_prices must be a DataFrame")
        dates = pd.DatetimeIndex(close_prices.index)
        if dates.has_duplicates or not close_prices.columns.is_unique:
            raise ValueError("prices must have unique dates and assets")
        if not close_prices.index.equals(weights_obj.weights.index) or list(close_prices.columns) != list(weights_obj.weights.columns):
            raise ValueError("weights must align with close prices")
        if not open_prices.index.equals(close_prices.index) or list(open_prices.columns) != list(close_prices.columns):
            raise ValueError("open prices must align with close prices")
        validate_target_weights(weights_obj, close_prices, list(close_prices.columns))
        for name, value in (("cost_bps", cost_bps), ("slippage_bps", slippage_bps), ("cash_rate", cash_rate), ("gap_delay_pct", gap_delay_pct)):
            if not np.isfinite(value):
                raise ValueError(f"{name} must be finite")
        if min(cost_bps, slippage_bps, gap_delay_pct) < 0 or cash_rate <= -1:
            raise ValueError("cost, slippage, and gap delay must be nonnegative; cash_rate must exceed -1")
        if close_prices.isna().all().all() or close_prices.ffill().isna().any(axis=None):
            raise ValueError("close prices must have a usable value for each asset")
        closes = close_prices.astype(float).ffill()
        opens = open_prices.astype(float).reindex(index=closes.index, columns=closes.columns)
        if (closes <= 0).any().any() or (opens.dropna() <= 0).any().any():
            raise ValueError("prices must be positive when present")

        # Shift once so a signal made after close T first trades at open T+1.
        executable = weights_obj.weights.astype(float).shift(1).fillna(0.0)
        strategy = bt.Strategy(
            "investment_research",
            [bt.algos.RunDaily(), CashInterest(cash_rate), bt.algos.WeighTarget("target_weights"), OpenRebalance(gap_delay_pct, slippage_bps)],
        )
        backtest = bt.Backtest(
            strategy, closes, initial_capital=1.0, commissions=lambda q, p: abs(q) * p * cost_bps / 10000,
            integer_positions=False, progress_bar=False,
            additional_data={
                "target_weights": executable,
                "open_price": opens,
                "close_price": closes,
                "bidoffer": pd.DataFrame(0.0, index=closes.index, columns=closes.columns),
            },
        )
        result = bt.run(backtest)
        name = backtest.name
        equity = result.prices[name].reindex(closes.index).ffill().bfill() / result.prices[name].reindex(closes.index).ffill().bfill().iloc[0]
        positions = backtest.security_weights.reindex(closes.index).fillna(0.0)
        transactions = result.get_transactions()
        trades = transactions.reset_index() if transactions is not None and not transactions.empty else pd.DataFrame(columns=["Date", "Security", "price", "quantity"])
        cash = backtest.strategy.cash.reindex(closes.index)
        fees = backtest.strategy.fees.reindex(closes.index)
        equity_frame = pd.DataFrame({"equity": equity, "return": equity.pct_change(fill_method=None).fillna(0), "cash": cash, "fees": fees})
        holdings = positions.copy()
        holdings["cash"] = cash
        for filename, frame in (("target_weights.parquet", weights_obj.weights), ("holdings.parquet", holdings), ("trades.parquet", trades), ("equity.parquet", equity_frame)):
            frame.to_parquet(staging / filename)
        metrics = calculate_metrics(equity_frame, holdings, trades, benchmark_returns)
        (staging / "metrics.json").write_text(json.dumps(metrics, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
        evaluation = evaluate_metrics(metrics, thresholds or {})
        if not thresholds:
            evaluation["status"] = "not_evaluated"
        (staging / "evaluation.json").write_text(json.dumps(evaluation, ensure_ascii=False, indent=2), encoding="utf-8")
        write_equity_charts(equity_frame, staging)
        (staging / "log.txt").write_text("Backtest completed.\n", encoding="utf-8")
        os.replace(staging, output_dir)
        return {"target_weights": weights_obj.weights, "holdings": holdings, "trades": trades, "equity": equity_frame}
    except Exception as exc:
        if not output_dir.exists():
            try:
                os.replace(staging, output_dir)
            except OSError:
                shutil.copytree(staging, output_dir, dirs_exist_ok=True)
                shutil.rmtree(staging, ignore_errors=True)
        else:
            shutil.rmtree(staging, ignore_errors=True)
        (output_dir / "error.json").write_text(json.dumps({"schema_version": 1, "error": str(exc)}, ensure_ascii=False, indent=2), encoding="utf-8")
        (output_dir / "log.txt").write_text("Backtest failed. See error.json for details.\n", encoding="utf-8")
        weights = target_weights.weights if isinstance(target_weights, TargetWeights) else target_weights
        if isinstance(weights, pd.DataFrame):
            try:
                weights.to_parquet(output_dir / "input_target_weights.parquet")
            except Exception:
                pass
        raise

