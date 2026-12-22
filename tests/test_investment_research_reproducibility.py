import copy

import pytest

from investment_research.execution.reproducibility import compare_results, compare_saved_results, input_fingerprint


def metadata():
    return {
        "python_version": "3.10.11",
        "dependency_lock_hash": "lock-hash",
        "code_package_fingerprint": "code-hash",
        "data_fingerprint": "data-hash",
        "params": {"lookback": 12, "assets": ["AAA", "BBB"]},
        "engine_version": "bt-1.2.2",
        "sample_start": "2024-01-01",
        "sample_end": "2024-12-31",
        "cost_model": {"commission_bps": 8, "slippage_bps": 2, "cash_rate": 0.01},
        "random_seed_applicable": False,
        "random_seed": None,
        "timezone": "Asia/Shanghai",
    }


def test_input_fingerprint_is_stable_when_mapping_order_changes():
    first = metadata()
    second = dict(reversed(list(first.items())))
    second["params"] = dict(reversed(list(first["params"].items())))
    assert input_fingerprint(first) == input_fingerprint(second)


def test_input_fingerprint_changes_when_input_changes():
    changed = metadata()
    changed["params"]["lookback"] = 13
    assert input_fingerprint(metadata()) != input_fingerprint(changed)


def test_compare_results_reports_different_outputs_for_same_input_without_mutation():
    common = input_fingerprint(metadata())
    first = {"input_fingerprint": common, "outputs": {"sharpe": 0.8, "equity_hash": "a"}}
    second = {"input_fingerprint": common, "outputs": {"sharpe": 0.7, "equity_hash": "a"}}
    before = copy.deepcopy((first, second))

    report = compare_results(first, second)

    assert report["same_inputs"] is True
    assert report["same_outputs"] is False
    assert report["differences"] == ["sharpe"]
    assert (first, second) == before


def test_fingerprint_rejects_missing_runtime_fields_and_nan():
    incomplete = metadata()
    del incomplete["timezone"]
    with pytest.raises(ValueError, match="timezone"):
        input_fingerprint(incomplete)

    invalid = metadata()
    invalid["params"]["bad"] = float("nan")
    with pytest.raises(ValueError, match="JSON"):
        input_fingerprint(invalid)


def test_compare_saved_results_reports_changed_output_files_even_when_metrics_match():
    fingerprint = input_fingerprint(metadata())
    first = {"input_fingerprint": fingerprint, "outputs": {"metrics": {"sharpe": 0.8}, "files": {"equity.parquet": "a"}}}
    second = {"input_fingerprint": fingerprint, "outputs": {"metrics": {"sharpe": 0.8}, "files": {"equity.parquet": "b"}}}

    report = compare_saved_results(first, second)

    assert report["same_inputs"] is True
    assert report["same_outputs"] is False
    assert "equity.parquet" in report["differences"]
