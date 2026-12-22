import importlib.util
import json
import re
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import numpy as np
import pandas as pd

from investment_research.strategy.interface import TargetWeights


class CodePackageError(ValueError):
    """Raised when a strategy code package fails its interface checks."""


_REQUIRED_FILES = ("manifest.json", "strategy.py", "requirements.txt", "README.md")
_REQUIRED_FIELDS = (
    "code_id", "strategy_line_id", "strategy_version_id", "rules_version_id",
    "entry_point", "params", "interface_version", "input_output_version",
)
_ID = re.compile(r"^[a-z][a-z0-9]*_[A-Za-z0-9-]+$")
_REQUIREMENT = re.compile(
    r"^[A-Za-z0-9][A-Za-z0-9._-]*(?:\[[A-Za-z0-9._,\s-]+\])?"
    r"\s*(?:(?:===|==|!=|<=|>=|~=|<|>)\s*[A-Za-z0-9.*+!_-]+"
    r"(?:\s*,\s*(?:===|==|!=|<=|>=|~=|<|>)\s*[A-Za-z0-9.*+!_-]+)*)?"
    r"\s*(?:;\s*[A-Za-z0-9_.\s!=<>()'\"]+)?$"
)


def _check_package_format(root: Path) -> dict[str, Any]:
    if not root.is_dir():
        raise CodePackageError(f"package directory not found: {root}")
    for filename in _REQUIRED_FILES:
        if not (root / filename).is_file():
            raise CodePackageError(f"required file missing: {filename}")
    try:
        manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise CodePackageError(f"invalid manifest.json: {exc}") from exc
    if not isinstance(manifest, dict) or any(field not in manifest for field in _REQUIRED_FIELDS):
        raise CodePackageError("manifest is missing required fields")
    for field in ("code_id", "strategy_line_id", "strategy_version_id", "rules_version_id"):
        if not isinstance(manifest[field], str) or not _ID.fullmatch(manifest[field]):
            raise CodePackageError(f"invalid manifest ID: {field}")
    if not isinstance(manifest["params"], dict):
        raise CodePackageError("manifest params must be an object")
    if manifest["interface_version"] != 1 or manifest["input_output_version"] != 1:
        raise CodePackageError("unsupported interface or input/output version")
    entry = manifest["entry_point"]
    if isinstance(entry, str) and entry.startswith("strategy:"):
        entry = entry.removeprefix("strategy:")
    if not isinstance(entry, str) or not entry.isidentifier():
        raise CodePackageError("entry point must be a function name or strategy:<function>")
    if not (root / "README.md").read_text(encoding="utf-8").strip():
        raise CodePackageError("README.md must not be empty")
    for line in (root / "requirements.txt").read_text(encoding="utf-8").splitlines():
        requirement = line.split("#", 1)[0].strip()
        if requirement and not _REQUIREMENT.fullmatch(requirement):
            raise CodePackageError(f"invalid requirements.txt entry: {line.strip()}")
    return manifest


def validate_code_package_format(package_dir: Path) -> dict[str, Any]:
    """Check declarations only; do not execute submitted code."""
    return _check_package_format(Path(package_dir).resolve())


def run_code_package(
    package_dir: Path,
    *,
    data: pd.DataFrame,
    params: dict[str, Any],
    context: dict[str, Any],
) -> tuple[dict[str, Any], TargetWeights]:
    """Load a submitted strategy, check its contract, and return its targets."""
    root = Path(package_dir).resolve()
    manifest = _check_package_format(root)
    entry_name = manifest["entry_point"]
    if entry_name.startswith("strategy:"):
        entry_name = entry_name.removeprefix("strategy:")
    if not isinstance(data, pd.DataFrame) or not isinstance(params, dict) or not isinstance(context, dict):
        raise CodePackageError("data, params, and context must be DataFrame or objects")
    expected_assets = context.get("assets")
    if not isinstance(expected_assets, list) or not expected_assets:
        raise CodePackageError("context assets must be a non-empty list")
    module = _load_strategy(root)
    entry = getattr(module, entry_name, None)
    if not callable(entry):
        raise CodePackageError(f"entry point is missing or not callable: {entry_name}")
    strategy_data = data.copy(deep=True)
    for block in strategy_data._mgr.blocks:
        block.values.setflags(write=False)
    try:
        result = entry(strategy_data, params, context)
    except Exception as exc:
        raise CodePackageError(f"strategy entry failed: {exc}") from exc
    weights = getattr(result, "weights", result)
    if not isinstance(weights, pd.DataFrame):
        raise CodePackageError("strategy output must be a TargetWeights object or DataFrame")
    if not weights.index.equals(data.index):
        raise CodePackageError("target dates must match input dates")
    if list(weights.columns) != expected_assets:
        raise CodePackageError("target assets must match context assets")
    if weights.empty or weights.columns.has_duplicates or weights.index.has_duplicates:
        raise CodePackageError("target weights must have unique, non-empty dates and assets")
    try:
        values = weights.to_numpy(dtype=float)
    except (TypeError, ValueError) as exc:
        raise CodePackageError("target weights must be numeric") from exc
    if not np.isfinite(values).all():
        raise CodePackageError("target weights must be finite")
    if (values < 0).any():
        raise CodePackageError("target weights must be non-negative")
    if (values.sum(axis=1) > 1).any():
        raise CodePackageError("target weights row sum must not exceed 1")
    return manifest, TargetWeights(weights, getattr(result, "diagnostics", {}))


def validate_code_package(
    package_dir: Path,
    *,
    data: pd.DataFrame,
    params: dict[str, Any],
    context: dict[str, Any],
) -> dict[str, Any]:
    return run_code_package(package_dir, data=data, params=params, context=context)[0]


def _load_strategy(root: Path) -> ModuleType:
    module_name = f"investment_strategy_{abs(hash(root))}"
    spec = importlib.util.spec_from_file_location(module_name, root / "strategy.py")
    if spec is None or spec.loader is None:
        raise CodePackageError("cannot load strategy.py")
    module = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(root))
    try:
        spec.loader.exec_module(module)
    except Exception as exc:
        raise CodePackageError(f"strategy.py import failed: {exc}") from exc
    finally:
        sys.path.remove(str(root))
    return module
