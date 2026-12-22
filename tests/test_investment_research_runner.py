import json
from pathlib import Path

import pandas as pd
import pytest

from investment_research.execution.runner import run_experiment
from investment_research.records import RecordService


def setup_project(root: Path, *, available_at=True):
    service = RecordService(root)
    line = service.create("strategy_line", {"name": "test"})
    version = service.create("strategy_version", {"rules": "test"}, links={"line_id": line["id"]}, version=1, reason="initial", status="正式")
    code_dir = root / "packages" / "code_test"
    code_dir.mkdir(parents=True)
    manifest = {
        "code_id": "code_test", "strategy_line_id": line["id"], "strategy_version_id": version["id"],
        "rules_version_id": "rules_test", "entry_point": "build_targets", "params": {},
        "interface_version": 1, "input_output_version": 1,
    }
    (code_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    (code_dir / "strategy.py").write_text("import pandas as pd\ndef build_targets(data, params, context): return pd.DataFrame({'AAA': 0.5}, index=data.index)\n", encoding="utf-8")
    (code_dir / "requirements.txt").write_text("", encoding="utf-8")
    (code_dir / "README.md").write_text("test", encoding="utf-8")
    code = service.create(
        "code_package", {"package_path": "packages/code_test", "manifest_hash": "test-hash"},
        links={"strategy_line_id": line["id"]}, record_id="code_test", status="正式",
    )
    data_dir = root / "datasets"
    data_dir.mkdir()
    frame = pd.DataFrame({"AAA": [10.0, 11.0, 12.0], "AAA_open": [10.0, 10.5, 11.5]}, index=pd.date_range("2024-01-01", periods=3, freq="D"))
    frame.to_csv(data_dir / "prices.csv")
    metadata = {"assets": ["AAA"], "open_columns": {"AAA": "AAA_open"}, "frequency": "daily", "timezone": "UTC", "fields": ["AAA", "AAA_open"], "files": ["datasets/prices.csv"]}
    metadata["available_at"] = "2024-01-03T23:59:59+00:00" if available_at else None
    source = service.create("data_source", {"name": "test"})
    data = service.create(
        "data_version", metadata, links={"source_id": source["id"]}, version=1, reason="initial",
        status="正式" if available_at else "草稿",
    )
    return service, code, data


def run(service, code, data):
    return run_experiment(service, code["id"], data["id"], start="2024-01-01", end="2024-01-03", params={}, cost_model={"commission_bps": 1, "slippage_bps": 2, "cash_rate": 0, "gap_delay_pct": 0.05}, frequency="daily", timezone="UTC")


def test_run_experiment_saves_formal_record_and_artifacts(tmp_path):
    service, code, data = setup_project(tmp_path)

    result = run(service, code, data)

    assert result["kind"] == "experiment"
    assert result["content"]["state"] == "formal"
    assert result["links"]["strategy_version_id"] == service.list("strategy_version")[0]["id"]
    assert result["links"]["strategy_line_id"] == code["links"]["strategy_line_id"]
    assert result["content"]["inputs"]["random_seed_applicable"] is False
    assert result["content"]["inputs"]["random_seed"] is None
    assert (tmp_path / result["content"]["paths"]["inputs"]).is_file()
    assert (tmp_path / result["content"]["paths"]["outputs"] / "metrics.json").is_file()
    assert service.get(result["id"]) == result
    assert service.list("experiment") == [result]


def test_run_experiment_keeps_identical_runs_and_compares_outputs(tmp_path):
    service, code, data = setup_project(tmp_path)

    first = run(service, code, data)
    second = run(service, code, data)

    assert first["id"] != second["id"]
    assert len(service.list("experiment")) == 2
    assert second["content"]["comparison"]["same_inputs"] is True
    assert second["content"]["comparison"]["same_outputs"] is True
    assert second["content"]["comparison"]["differences"] == []


def test_run_experiment_detects_changed_saved_output_with_same_metrics(tmp_path, monkeypatch):
    service, code, data = setup_project(tmp_path)
    import investment_research.execution.runner as runner

    original = runner._output_summary
    calls = 0

    def changed_output(output_dir):
        nonlocal calls
        calls += 1
        summary = original(output_dir)
        if calls == 2:
            summary["files"]["equity.parquet"] = "changed-output-hash"
        return summary

    monkeypatch.setattr(runner, "_output_summary", changed_output)
    first = run(service, code, data)
    second = run(service, code, data)

    assert first["content"]["outputs_summary"]["metrics"] == second["content"]["outputs_summary"]["metrics"]
    assert {"equity.parquet", "equity.png", "drawdown.png", "log.txt"} <= first["content"]["outputs_summary"]["files"].keys()
    assert second["content"]["comparison"]["same_inputs"] is True
    assert second["content"]["comparison"]["same_outputs"] is False
    assert "equity.parquet" in second["content"]["comparison"]["differences"]


def test_run_experiment_records_runtime_seed_dependency_and_benchmark(tmp_path):
    service, code, data = setup_project(tmp_path)
    benchmark_dir = tmp_path / "benchmarks"
    benchmark_dir.mkdir(exist_ok=True)
    pd.DataFrame(
        {"BENCH": [100.0, 101.0, 102.0]},
        index=pd.date_range("2024-01-01", periods=3),
    ).to_csv(benchmark_dir / "bench.csv")
    data_path = tmp_path / "data_sources" / data["links"]["source_id"] / "versions" / f"{data['id']}.json"
    saved_data = json.loads(data_path.read_text(encoding="utf-8"))
    saved_data["content"]["files"].append("benchmarks/bench.csv")
    saved_data["content"]["fields"].append("BENCH")
    data_path.write_text(json.dumps(saved_data, ensure_ascii=False), encoding="utf-8")
    result = run_experiment(
        service, code["id"], data["id"], start="2024-01-01", end="2024-01-03", params={},
        cost_model={"commission_bps": 1, "slippage_bps": 2, "cash_rate": 0, "gap_delay_pct": 0.05},
        frequency="daily", timezone="UTC", benchmark="BENCH", random_seed=42,
    )

    inputs = result["content"]["inputs"]
    assert inputs["random_seed_applicable"] is True
    assert inputs["random_seed"] == 42
    assert inputs["dependency_lock_hash"] != __import__("hashlib").sha256(b"").hexdigest()
    metrics = json.loads((tmp_path / result["content"]["paths"]["outputs"] / "metrics.json").read_text(encoding="utf-8"))
    assert metrics["metrics"]["benchmark_return_difference"] is not None
    assert inputs["benchmark"] == "BENCH"


def test_run_experiment_marks_missing_metadata_exploratory(tmp_path):
    service, code, data = setup_project(tmp_path, available_at=False)

    result = run(service, code, data)

    assert result["content"]["state"] == "exploratory"


def test_run_experiment_sets_random_seed_before_running_strategy(tmp_path, monkeypatch):
    service, code, data = setup_project(tmp_path)
    import investment_research.execution.runner as runner

    seen = {}
    original = runner.run_code_package

    def run_package(*args, **kwargs):
        seen["seed"] = runner.random.random()
        return original(*args, **kwargs)

    monkeypatch.setattr(runner, "run_code_package", run_package)
    result = run_experiment(
        service, code["id"], data["id"], start="2024-01-01", end="2024-01-03", params={},
        cost_model={"commission_bps": 1, "slippage_bps": 2, "cash_rate": 0, "gap_delay_pct": 0.05},
        frequency="daily", timezone="UTC", random_seed=7,
    )

    assert seen["seed"] == pytest.approx(__import__("random").Random(7).random())
    assert result["content"]["inputs"]["random_seed"] == 7


def test_run_experiment_rejects_missing_cost_fields(tmp_path):
    service, code, data = setup_project(tmp_path)

    with pytest.raises(ValueError, match="cost_model.*slippage_bps"):
        run_experiment(service, code["id"], data["id"], start="2024-01-01", end="2024-01-03", params={}, cost_model={"commission_bps": 1, "cash_rate": 0, "gap_delay_pct": 0.05}, frequency="daily", timezone="UTC")

    assert service.list("experiment") == []


def test_run_experiment_persists_strategy_failure_and_links(tmp_path):
    service, code, data = setup_project(tmp_path)
    (tmp_path / "packages" / "code_test" / "strategy.py").write_text(
        "def build_targets(data, params, context): raise RuntimeError('broken strategy')\n", encoding="utf-8"
    )

    result = run(service, code, data)

    assert result["content"]["state"] == "failed"
    assert result["links"]["strategy_version_id"] == service.list("strategy_version")[0]["id"]
    assert (tmp_path / result["content"]["paths"]["errors"] / "error.json").is_file()
