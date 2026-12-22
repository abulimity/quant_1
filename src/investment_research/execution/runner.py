"""Coordinate a reproducible, append-only strategy experiment."""

import hashlib
import json
import platform
import random
from pathlib import Path
from typing import Any

import bt
import numpy as np

from investment_research.contracts.validator import run_code_package
from investment_research.data_sources.input import build_strategy_input, load_registered_data
from investment_research.execution.adapter import run_backtest
from investment_research.execution.reproducibility import compare_results, compare_saved_results, input_fingerprint


_COST_FIELDS = ("commission_bps", "slippage_bps", "cash_rate", "gap_delay_pct")


def run_experiment(
    service, code_id: str, data_version_id: str, *, start, end, params,
    cost_model, frequency, timezone, thresholds=None, benchmark=None, random_seed=None,
):
    """Run and persist one experiment. Every call creates a new record."""
    if not isinstance(cost_model, dict):
        raise ValueError("cost_model must be an object")
    missing_costs = [name for name in _COST_FIELDS if name not in cost_model]
    if missing_costs:
        raise ValueError("cost_model missing required fields: " + ", ".join(missing_costs))
    if not isinstance(params, dict):
        raise ValueError("params must be an object")
    if thresholds is None:
        thresholds = {}
    if not isinstance(thresholds, dict):
        raise ValueError("thresholds must be an object")
    if benchmark is not None and (not isinstance(benchmark, str) or not benchmark):
        raise ValueError("benchmark must name a registered data column")
    if random_seed is not None and (isinstance(random_seed, bool) or not isinstance(random_seed, int)):
        raise ValueError("random_seed must be an integer or null")

    code_record = service.get(code_id)
    if code_record["kind"] != "code_package":
        raise ValueError("code_id must refer to a code_package")
    data_record = service.get(data_version_id)
    if data_record["kind"] != "data_version":
        raise ValueError("data_version_id must refer to a data_version")
    package_dir = (service.root / code_record["content"].get("package_path", "")).resolve()
    if service.root not in package_dir.parents:
        raise ValueError("code package package_path must be inside the project root")
    try:
        strategy_version_id = _manifest_value(package_dir, "strategy_version_id")
    except Exception:
        strategy_version_id = None
    data_content = data_record["content"]
    record_id = service.new_id("experiment")
    rel_root = Path("experiments") / record_id
    inputs_rel = (rel_root / "inputs.json").as_posix()
    outputs_rel = (rel_root / "outputs").as_posix()
    errors_rel = (rel_root / "errors").as_posix()
    (service.root / rel_root).mkdir(parents=True, exist_ok=False)
    input_doc = {
        "python_version": platform.python_version(),
        "dependency_lock_hash": _dependency_hash(service.root, package_dir),
        "code_package_fingerprint": None,
        "data_fingerprint": None,
        "params": params,
        "engine_version": getattr(bt, "__version__", "unknown"),
        "sample_start": str(start), "sample_end": str(end),
        "cost_model": cost_model,
        "thresholds": thresholds,
        "random_seed_applicable": random_seed is not None, "random_seed": random_seed,
        "timezone": timezone,
        "frequency": frequency,
        "benchmark": benchmark,
        "data_frequency": data_content.get("frequency"),
        "data_timezone": data_content.get("timezone"),
        "code_id": code_id, "data_version_id": data_version_id,
        "strategy_version_id": strategy_version_id,
    }
    content = {
        "state": "failed",
        "inputs": input_doc,
        "paths": {"inputs": inputs_rel, "outputs": outputs_rel, "errors": errors_rel},
    }
    try:
        for name in ("assets", "open_columns", "frequency", "timezone", "available_at", "fields", "files"):
            if name not in data_content:
                raise ValueError(f"data version content missing required field: {name}")
        if not isinstance(data_content["assets"], list) or not data_content["assets"]:
            raise ValueError("data version assets must be a non-empty list")
        if not isinstance(data_content["open_columns"], dict):
            raise ValueError("data version open_columns must be an object")
        missing_opens = [asset for asset in data_content["assets"] if asset not in data_content["open_columns"]]
        if missing_opens:
            raise ValueError("data version open_columns missing assets: " + ", ".join(missing_opens))
        if not package_dir.is_dir():
            raise ValueError("code package directory not found: " + str(package_dir))
        input_doc["code_package_fingerprint"] = _folder_hash(package_dir)
        input_doc["data_fingerprint"] = _data_hash(data_content, service.root)
        data = load_registered_data(service, data_version_id)
        open_names = [data_content["open_columns"][asset] for asset in data_content["assets"]]
        missing_columns = [column for column in [*data_content["assets"], *open_names] if column not in data.columns]
        if benchmark is not None and benchmark not in data.columns:
            missing_columns.append(benchmark)
        if missing_columns:
            raise ValueError("registered data missing required price columns: " + ", ".join(missing_columns))
        strategy_version_id = strategy_version_id or _manifest_value(package_dir, "strategy_version_id")
        rules_version_id = _manifest_value(package_dir, "rules_version_id")
        input_doc["strategy_version_id"] = strategy_version_id
        strategy_input = build_strategy_input(
            data, params, start=str(start), end=str(end), frequency=frequency,
            rules_version=rules_version_id, data_version_id=data_version_id,
            assets=data_content["assets"],
            metadata={"available_at": data_content["available_at"], "timezone": data_content["timezone"], "fields": data_content["fields"]},
        )
        fingerprint = input_fingerprint(input_doc)
        content["input_fingerprint"] = fingerprint
        if random_seed is not None:
            random.seed(random_seed)
            np.random.seed(random_seed)
        manifest, targets = run_code_package(package_dir, data=strategy_input.data, params=params, context=strategy_input.context)
        output_dir = service.root / outputs_rel
        benchmark_returns = strategy_input.data[benchmark].pct_change(fill_method=None) if benchmark else None
        result = run_backtest(
            targets, strategy_input.data[open_names].rename(columns=dict(zip(open_names, data_content["assets"]))),
            strategy_input.data[data_content["assets"]], output_dir,
            cost_model["commission_bps"], cost_model["slippage_bps"], cost_model["cash_rate"], cost_model["gap_delay_pct"],
            thresholds=thresholds, benchmark_returns=benchmark_returns,
        )
        output_summary = _output_summary(output_dir)
        content["outputs_summary"] = output_summary
        content["output_fingerprint"] = hashlib.sha256(
            json.dumps(output_summary["files"], sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        state = "formal" if not strategy_input.exploratory and code_record["status"] == "正式" and data_record["status"] == "正式" else "exploratory"
        content["state"] = state
    except Exception as exc:
        (service.root / outputs_rel).mkdir(parents=True, exist_ok=True)
        error_dir = service.root / errors_rel
        error_dir.mkdir(parents=True, exist_ok=True)
        (error_dir / "error.json").write_text(json.dumps({"type": type(exc).__name__, "message": str(exc)}, ensure_ascii=False, indent=2), encoding="utf-8")
        content["error"] = {"type": type(exc).__name__, "message": str(exc)}

    (service.root / inputs_rel).write_text(json.dumps(input_doc, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")

    prior = [item for item in service.list("experiment") if content.get("input_fingerprint") and item["content"].get("input_fingerprint") == content.get("input_fingerprint") and item["content"].get("outputs_summary") is not None]
    if prior and content.get("outputs_summary") is not None:
        previous = prior[-1]
        previous_summary = previous["content"]["outputs_summary"]
        previous_fingerprint = previous["content"].get("output_fingerprint")
        if previous_fingerprint and previous_summary.get("files"):
            comparison = compare_saved_results(
                {"input_fingerprint": content["input_fingerprint"], "outputs": previous_summary},
                {"input_fingerprint": content["input_fingerprint"], "outputs": content["outputs_summary"]},
            )
            # The previous record stores the original file digests; files on disk may have changed since then.
            comparison["same_outputs"] = previous_fingerprint == content["output_fingerprint"]
            comparison["differences"] = [] if comparison["same_outputs"] else sorted(
                name for name in set(previous_summary["files"]) | set(content["outputs_summary"]["files"])
                if previous_summary["files"].get(name) != content["outputs_summary"]["files"].get(name)
            )
        else:
            comparison = compare_results(
                {"input_fingerprint": content["input_fingerprint"], "outputs": previous_summary},
                {"input_fingerprint": content["input_fingerprint"], "outputs": content["outputs_summary"]},
            )
        if previous_fingerprint and not previous_summary.get("files"):
            comparison["differences"] = sorted(set(previous_summary) | set(content["outputs_summary"]))
            comparison["same_outputs"] = False
        content["comparison"] = comparison
        content["comparison"]["compared_with"] = previous["id"]
    record_status = {"formal": "正式", "exploratory": "草稿", "failed": "作废"}[content["state"]]
    links = {"code_id": code_id, "data_version_id": data_version_id}
    if code_record["links"].get("strategy_line_id"):
        links["strategy_line_id"] = code_record["links"]["strategy_line_id"]
    if strategy_version_id:
        links["strategy_version_id"] = strategy_version_id
    return service.create("experiment", content, record_id=record_id, links=links, status=record_status)


def _manifest_value(package_dir: Path, key: str) -> str:
    try:
        manifest = json.loads((package_dir / "manifest.json").read_text(encoding="utf-8"))
        value = manifest[key]
    except (OSError, KeyError, json.JSONDecodeError) as exc:
        raise ValueError(f"code package manifest missing required field: {key}") from exc
    if not isinstance(value, str) or not value:
        raise ValueError(f"code package manifest field must be a non-empty string: {key}")
    return value


def _folder_hash(folder: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(item for item in folder.rglob("*") if item.is_file() and "__pycache__" not in item.parts and item.suffix != ".pyc"):
        digest.update(path.relative_to(folder).as_posix().encode("utf-8"))
        digest.update(path.read_bytes())
    return digest.hexdigest()


def _dependency_hash(root: Path, package_dir: Path) -> str:
    project_root = Path(__file__).resolve().parents[3]
    for name in ("uv.lock", "poetry.lock", "requirements.txt", "pyproject.toml"):
        path = next(
            (candidate for candidate in (project_root / name, root.parent / name, package_dir.parents[4] / name, root / name) if candidate.is_file()),
            None,
        )
        if path is not None:
            return hashlib.sha256(path.read_bytes()).hexdigest()
    return hashlib.sha256(b"").hexdigest()


def _output_summary(output_dir: Path) -> dict[str, Any]:
    files = {
        path.relative_to(output_dir).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(output_dir.rglob("*"))
        if path.is_file()
    }
    return {
        "metrics": json.loads((output_dir / "metrics.json").read_text(encoding="utf-8")),
        "files": files,
    }


def _data_hash(content: dict[str, Any], root: Path) -> str:
    digest = hashlib.sha256(json.dumps({key: value for key, value in content.items() if key != "files"}, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8"))
    for relative in content["files"]:
        path = (root / relative).resolve()
        if root not in path.parents or not path.is_file():
            raise ValueError(f"data version file not found: {relative}")
        digest.update(relative.encode("utf-8"))
        digest.update(path.read_bytes())
    return digest.hexdigest()
