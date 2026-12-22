import pytest

from investment_research.evaluation.metrics import evaluate_metrics


def test_evaluation_records_actual_threshold_and_missing_metric_without_decision():
    metrics = {"schema_version": 1, "metrics": {"sharpe": 0.8, "max_drawdown": -0.2, "calmar": None}, "not_applicable": {"calmar": "zero drawdown"}}

    result = evaluate_metrics(metrics, {"sharpe": {"min": 1.0}, "max_drawdown": {"min": -0.25}, "calmar": {"min": 1.0}})

    assert result["schema_version"] == 1
    assert result["criteria"][0] == {"metric": "sharpe", "actual": 0.8, "min": 1.0, "max": None, "satisfied": False}
    assert result["criteria"][1]["satisfied"] is True
    assert result["not_applicable"]["calmar"] == "zero drawdown"
    assert "decision" not in result


def test_evaluation_rejects_bad_thresholds():
    with pytest.raises(ValueError, match="numeric"):
        evaluate_metrics({"schema_version": 1, "metrics": {"sharpe": 1.0}, "not_applicable": {}}, {"sharpe": {"min": "high"}})
