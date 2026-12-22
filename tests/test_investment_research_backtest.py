import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from investment_research.execution.adapter import run_backtest
from investment_research.strategy.interface import TargetWeights


def panel(values, index, columns=("AAA",)):
    return pd.DataFrame(values, index=index, columns=list(columns), dtype=float)


def test_run_backtest_executes_targets_next_open_and_saves_outputs(tmp_path: Path):
    dates = pd.date_range("2024-01-02", periods=3)
    targets = TargetWeights(panel([[1.0], [0.0], [0.0]], dates))
    opens = panel([[100.0], [100.0], [100.0]], dates)
    closes = panel([[100.0], [110.0], [120.0]], dates)

    result = run_backtest(targets, opens, closes, tmp_path / "run", 0, 0, 0, 0.5)

    assert result["holdings"].iloc[0, 0] == pytest.approx(0)
    assert result["holdings"].iloc[1, 0] > 0.99
    assert result["equity"].iloc[1]["equity"] == pytest.approx(1.1)
    for filename in ("target_weights.parquet", "holdings.parquet", "trades.parquet", "equity.parquet", "metrics.json", "evaluation.json", "equity.png", "drawdown.png", "log.txt"):
        assert (tmp_path / "run" / filename).is_file()
    assert json.loads((tmp_path / "run" / "metrics.json").read_text(encoding="utf-8"))["metrics"]["total_fees"] == pytest.approx(0)
    assert (tmp_path / "run" / "log.txt").read_text(encoding="utf-8") == "Backtest completed.\n"


def test_run_backtest_delays_gap_and_halted_buys(tmp_path: Path):
    dates = pd.date_range("2024-01-02", periods=5)
    targets = TargetWeights(panel([[1.0], [0.0], [0.0], [0.0], [0.0]], dates))
    opens = panel([[100.0], [102.0], [np.nan], [100.0], [100.0]], dates)
    closes = panel([[100.0], [102.0], [102.0], [100.0], [100.0]], dates)

    result = run_backtest(targets, opens, closes, tmp_path / "run", 0, 0, 0, 0.01)

    assert result["holdings"].iloc[1, 0] == pytest.approx(0)
    assert result["holdings"].iloc[2, 0] == pytest.approx(0)
    assert result["holdings"].iloc[3, 0] > 0.99


def test_run_backtest_records_failure_without_partial_formal_outputs(tmp_path: Path):
    dates = pd.date_range("2024-01-02", periods=2)
    targets = TargetWeights(panel([[1.2], [0.0]], dates))
    prices = panel([[100.0], [100.0]], dates)

    with pytest.raises(ValueError, match="weights"):
        run_backtest(targets, prices, prices, tmp_path / "run", 0, 0, 0, 0.01)

    error = json.loads((tmp_path / "run" / "error.json").read_text(encoding="utf-8"))
    assert "weights" in error["error"]
    assert (tmp_path / "run" / "log.txt").is_file()
    assert not (tmp_path / "run" / "equity.parquet").exists()

def test_run_backtest_applies_cost_and_slippage_to_fills(tmp_path: Path):
    dates = pd.date_range("2024-01-02", periods=3)
    targets = TargetWeights(panel([[1.0], [1.0], [1.0]], dates))
    opens = panel([[100.0], [100.0], [100.0]], dates)
    closes = panel([[100.0], [100.0], [100.0]], dates)

    free = run_backtest(targets, opens, closes, tmp_path / "free", 0, 0, 0, 0.5)
    charged = run_backtest(targets, opens, closes, tmp_path / "charged", 100, 100, 0, 0.5)

    assert not free["trades"].empty
    assert charged["equity"].iloc[1]["equity"] < free["equity"].iloc[1]["equity"]
def test_cash_rate_applies_only_to_idle_cash(tmp_path: Path):
    dates = pd.date_range("2024-01-02", periods=4)
    targets = TargetWeights(panel([[1.0], [1.0], [1.0], [1.0]], dates))
    opens = panel([[100.0], [100.0], [100.0], [100.0]], dates)
    closes = panel([[100.0], [100.0], [100.0], [100.0]], dates)

    no_interest = run_backtest(targets, opens, closes, tmp_path / "zero", 0, 0, 0, 0.5)
    interest = run_backtest(targets, opens, closes, tmp_path / "cash-interest", 0, 0, 0.1, 0.5)

    assert interest["equity"].iloc[1]["equity"] > no_interest["equity"].iloc[1]["equity"]
    assert interest["equity"].iloc[2]["return"] == pytest.approx(no_interest["equity"].iloc[2]["return"])


def test_run_backtest_keeps_partial_outputs_when_chart_generation_fails(tmp_path: Path, monkeypatch):
    dates = pd.date_range("2024-01-02", periods=3)
    prices = panel([[100.0], [100.0], [100.0]], dates)
    targets = TargetWeights(panel([[1.0], [1.0], [1.0]], dates))
    monkeypatch.setattr(
        "investment_research.execution.adapter.write_equity_charts",
        lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("chart failure")),
    )
    output = tmp_path / "failed"

    with pytest.raises(RuntimeError, match="chart failure"):
        run_backtest(targets, prices, prices, output, 0, 0, 0, 0.5)

    assert (output / "equity.parquet").is_file()
    assert (output / "metrics.json").is_file()
    assert (output / "error.json").is_file()
from pathlib import Path

import pandas as pd

from investment_research.execution.adapter import run_backtest
from investment_research.strategy.interface import TargetWeights


def test_backtest_saves_evaluation_thresholds_without_auto_decision(tmp_path: Path):
    dates = pd.date_range("2024-01-02", periods=3)
    data = pd.DataFrame({"AAA": [100.0, 100.0, 100.0]}, index=dates)
    weights = TargetWeights(pd.DataFrame({"AAA": [1.0, 1.0, 1.0]}, index=dates))
    run_backtest(weights, data, data, tmp_path / "run", 0, 0, 0, 0.5, thresholds={"sharpe": {"min": 0.5}})

    evaluation = json.loads((tmp_path / "run" / "evaluation.json").read_text(encoding="utf-8"))
    assert evaluation["criteria"][0]["metric"] == "sharpe"
    assert "decision" not in evaluation
