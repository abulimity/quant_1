import hashlib
import json
from collections.abc import Mapping
from typing import Any


_REQUIRED_INPUTS = {
    "python_version", "dependency_lock_hash", "code_package_fingerprint", "data_fingerprint",
    "params", "engine_version", "sample_start", "sample_end", "cost_model",
    "random_seed_applicable", "random_seed", "timezone",
}


def input_fingerprint(inputs: Mapping[str, Any]) -> str:
    """Return a stable SHA-256 fingerprint for all recorded run inputs."""
    if not isinstance(inputs, Mapping):
        raise ValueError("inputs must be a mapping")
    missing = _REQUIRED_INPUTS - inputs.keys()
    if missing:
        raise ValueError("missing fingerprint fields: " + ", ".join(sorted(missing)))
    if not isinstance(inputs["random_seed_applicable"], bool):
        raise ValueError("random_seed_applicable must be a boolean")
    if not inputs["random_seed_applicable"] and inputs["random_seed"] is not None:
        raise ValueError("random_seed must be null when not applicable")
    if inputs["random_seed_applicable"] and inputs["random_seed"] is None:
        raise ValueError("random_seed is required when applicable")
    return _digest(inputs)


def compare_results(first: Mapping[str, Any], second: Mapping[str, Any]) -> dict[str, Any]:
    """Compare two saved result summaries without changing either result."""
    for name, result in (("first", first), ("second", second)):
        if not isinstance(result, Mapping) or not isinstance(result.get("input_fingerprint"), str):
            raise ValueError(f"{name} result needs an input_fingerprint")
        if not isinstance(result.get("outputs"), Mapping):
            raise ValueError(f"{name} result needs an outputs mapping")
    first_outputs, second_outputs = first["outputs"], second["outputs"]
    keys = sorted(set(first_outputs) | set(second_outputs))
    differences = [key for key in keys if _canonical(first_outputs.get(key)) != _canonical(second_outputs.get(key))]
    return {
        "same_inputs": first["input_fingerprint"] == second["input_fingerprint"],
        "same_outputs": not differences,
        "first_output_fingerprint": _digest(first_outputs),
        "second_output_fingerprint": _digest(second_outputs),
        "differences": differences,
    }


def compare_saved_results(first: Mapping[str, Any], second: Mapping[str, Any]) -> dict[str, Any]:
    """Compare the result summaries and every saved output file fingerprint."""
    report = compare_results(first, second)
    first_files = first["outputs"].get("files", {})
    second_files = second["outputs"].get("files", {})
    differences = sorted(set(first_files) | set(second_files))
    differences = [name for name in differences if first_files.get(name) != second_files.get(name)]
    report["differences"] = differences + [name for name in report["differences"] if name != "files"]
    report["same_outputs"] = not report["differences"]
    return report


def _canonical(value: Any) -> str:
    try:
        return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"value must be canonical JSON: {exc}") from exc


def _digest(value: Any) -> str:
    return hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()
