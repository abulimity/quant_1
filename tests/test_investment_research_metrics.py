import math

import pandas as pd
import pytest

from investment_research.evaluation.metrics import calculate_metrics


def make_inputs():
    dates = pd.date_range("2024-01-02", periods=3)
    equity = pd.DataFrame(
        {"equity": [1.0, 1.1, 1.21], "return": [0.0, 0.1, 0.1], "cash": [0.2, 0.1, 0.05], "fees": [0.0, 1.0, 2.0]},
        index=dates,
    )
    holdings = pd.DataFrame({"AAA": [0.8, 0.9, 0.95], "cash": [0.2, 0.1, 0.05]}, index=dates)
    trades = pd.DataFrame({"Date": [dates[0], dates[1]], "Security": ["AAA", "AAA"], "price": [100.0, 100.0], "quantity": [0.1, -0.1]})
    return equity, holdings, trades


def test_calculates_metrics_from_saved_outputs():
    equity, holdings, trades = make_inputs()
    metrics = calculate_metrics(equity, holdings, trades, benchmark_returns=pd.Series([0.0, 0.05, 0.0], index=equity.index))

    assert metrics["schema_version"] == 1
    assert metrics["metrics"]["annual_return"] == pytest.approx(1.21 ** (252 / 2) - 1)
    assert metrics["metrics"]["annual_volatility"] == pytest.approx(0.0)
    assert metrics["metrics"]["max_drawdown"] == pytest.approx(0)
    assert metrics["metrics"]["total_fees"] == pytest.approx(3.0)
    assert metrics["metrics"]["cash_ratio"] == pytest.approx((0.2 / 1.0 + 0.1 / 1.1 + 0.05 / 1.21) / 3)
    assert metrics["metrics"]["turnover"] > 0
    assert metrics["metrics"]["benchmark_return_difference"] is not None
    assert metrics["metrics"]["benchmark_volatility_difference"] is not None
    assert metrics["metadata"] == {
        "formula_version": 1,
        "annualization_days": 252,
        "sample_start": "2024-01-02T00:00:00",
        "sample_end": "2024-01-04T00:00:00",
        "trading_days": 3,
    }


def test_marks_undefined_metrics_and_missing_benchmark():
    equity, holdings, trades = make_inputs()
    equity["equity"] = [1.0, 0.9, 0.8]
    metrics = calculate_metrics(equity, holdings, trades)

    assert metrics["metrics"]["fee_to_return"] is None
    assert "fee_to_return" in metrics["not_applicable"]
    assert "benchmark_returns" in metrics["not_applicable"]
    assert metrics["metrics"]["max_drawdown"] == pytest.approx(-0.2)


def test_rejects_missing_required_columns():
    equity, holdings, trades = make_inputs()
    with pytest.raises(ValueError, match="equity"):
        calculate_metrics(equity.drop(columns="equity"), holdings, trades)


