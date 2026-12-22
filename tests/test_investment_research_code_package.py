import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from investment_research.contracts.validator import (
    CodePackageError,
    validate_code_package,
    validate_code_package_format,
)


def make_package(root: Path, strategy_body: str = "import pandas as pd\ndef build_targets(data, params, context):\n    return pd.DataFrame({'AAA': [0.5, 0.6]}, index=data.index)\n", manifest=None):
    root.mkdir(parents=True)
    if manifest is None:
        manifest = {
            "code_id": "code_123",
            "strategy_line_id": "strategy_123",
            "strategy_version_id": "version_123",
            "rules_version_id": "rules_123",
            "entry_point": "build_targets",
            "params": {},
            "interface_version": 1,
            "input_output_version": 1,
        }
    (root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    (root / "strategy.py").write_text(strategy_body, encoding="utf-8")
    (root / "requirements.txt").write_text("", encoding="utf-8")
    (root / "README.md").write_text("Run the strategy.", encoding="utf-8")


def sample_data():
    return pd.DataFrame({"AAA": [10.0, 11.0], "volume": [100, 120]}, index=pd.to_datetime(["2024-01-02", "2024-01-03"]))


def test_valid_package_imports_and_returns_aligned_target_weights(tmp_path):
    package = tmp_path / "valid"
    make_package(package)

    result = validate_code_package(package, data=sample_data(), params={}, context={"assets": ["AAA"]})

    assert result["code_id"] == "code_123"
    assert result["entry_point"] == "build_targets"


def test_package_requires_all_four_files_and_manifest_fields(tmp_path):
    package = tmp_path / "missing"
    make_package(package)
    (package / "README.md").unlink()

    with pytest.raises(CodePackageError, match="README.md"):
        validate_code_package(package, data=sample_data(), params={}, context={"assets": ["AAA"]})

    manifest = {"code_id": "code_123"}
    incomplete = tmp_path / "incomplete"
    make_package(incomplete, manifest=manifest)
    with pytest.raises(CodePackageError, match="manifest"):
        validate_code_package(incomplete, data=sample_data(), params={}, context={})


def test_package_rejects_missing_or_non_callable_entry(tmp_path):
    package = tmp_path / "bad-entry"
    make_package(package, strategy_body="value = 1\n")

    with pytest.raises(CodePackageError, match="entry point"):
        validate_code_package(package, data=sample_data(), params={}, context={"assets": ["AAA"]})


def test_package_rejects_invalid_target_weights(tmp_path):
    package = tmp_path / "bad-weights"
    make_package(package, "import pandas as pd\ndef build_targets(data, params, context):\n    return pd.DataFrame({'AAA': [0.7, 0.6], 'BBB': [0.6, 0.3]}, index=data.index)\n")

    with pytest.raises(CodePackageError, match="sum"):
        validate_code_package(package, data=sample_data(), params={}, context={"assets": ["AAA", "BBB"]})

    make_package_body = "import pandas as pd\ndef build_targets(data, params, context):\n    return pd.DataFrame({'AAA': [np.nan, 0.2]}, index=data.index)\n"
    (package / "strategy.py").write_text("import numpy as np\n" + make_package_body, encoding="utf-8")
    with pytest.raises(CodePackageError, match="finite"):
        validate_code_package(package, data=sample_data(), params={}, context={"assets": ["AAA"]})


def test_package_rejects_misaligned_dates_or_assets(tmp_path):
    package = tmp_path / "misaligned"
    make_package(package, "import pandas as pd\ndef build_targets(data, params, context):\n    return pd.DataFrame({'BBB': [0.4, 0.5]}, index=data.index)\n")

    with pytest.raises(CodePackageError, match="assets"):
        validate_code_package(package, data=sample_data(), params={}, context={"assets": ["AAA"]})

    (package / "strategy.py").write_text("import pandas as pd\ndef build_targets(data, params, context):\n    return pd.DataFrame({'AAA': [0.4]}, index=data.index[:1])\n", encoding="utf-8")
    with pytest.raises(CodePackageError, match="dates"):
        validate_code_package(package, data=sample_data(), params={}, context={"assets": ["AAA"]})
def test_package_requires_expected_asset_list(tmp_path):
    package = tmp_path / "missing-assets"
    make_package(package)

    with pytest.raises(CodePackageError, match="assets"):
        validate_code_package(package, data=sample_data(), params={}, context={})


def test_package_rejects_negative_weights(tmp_path):
    package = tmp_path / "negative-weights"
    make_package(package, "import pandas as pd\ndef build_targets(data, params, context):\n    return pd.DataFrame({'AAA': [-0.1, 0.2]}, index=data.index)\n")

    with pytest.raises(CodePackageError, match="non-negative"):
        validate_code_package(package, data=sample_data(), params={}, context={"assets": ["AAA"]})
def test_package_passes_read_only_strategy_data(tmp_path):
    package = tmp_path / "mutating"
    make_package(package, "import pandas as pd\ndef build_targets(data, params, context):\n    data.iloc[0, 0] = 99\n    return pd.DataFrame({'AAA': [0.5, 0.5]}, index=data.index)\n")

    with pytest.raises(CodePackageError, match="read-only"):
        validate_code_package(package, data=sample_data(), params={}, context={"assets": ["AAA"]})


def test_package_accepts_documented_entry_and_rejects_bad_requirements(tmp_path):
    package = tmp_path / "documented"
    make_package(package, manifest={
        "code_id": "code_123", "strategy_line_id": "strategy_123", "strategy_version_id": "version_123",
        "rules_version_id": "rules_123", "entry_point": "strategy:build_targets", "params": {},
        "interface_version": 1, "input_output_version": 1,
    })
    (package / "requirements.txt").write_text("pandas>=2.0,<3\n", encoding="utf-8")
    manifest = validate_code_package_format(package)
    assert manifest["code_id"] == "code_123"
    assert validate_code_package(package, data=sample_data(), params={}, context={"assets": ["AAA"]})["entry_point"] == "strategy:build_targets"

    (package / "requirements.txt").write_text("pandas\nthis is not a requirement!\n", encoding="utf-8")
    with pytest.raises(CodePackageError, match="requirements.txt"):
        validate_code_package_format(package)
from pathlib import Path

import pandas as pd

from investment_research.contracts.validator import run_code_package


def test_run_code_package_returns_validated_targets(tmp_path: Path):
    package = tmp_path / "run"
    package.mkdir()
    manifest = {"code_id": "code_1", "strategy_line_id": "strategy_1", "strategy_version_id": "version_1", "rules_version_id": "rules_1", "entry_point": "build_targets", "params": {}, "interface_version": 1, "input_output_version": 1}
    (package / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    (package / "strategy.py").write_text("import pandas as pd\ndef build_targets(data, params, context): return pd.DataFrame({'AAA': 0.5}, index=data.index)", encoding="utf-8")
    (package / "requirements.txt").write_text("", encoding="utf-8")
    (package / "README.md").write_text("test", encoding="utf-8")
    data = pd.DataFrame({"AAA": [1.0]}, index=pd.date_range("2024-01-01", periods=1))

    metadata, output = run_code_package(package, data=data, params={}, context={"assets": ["AAA"]})

    assert metadata["code_id"] == "code_1"
    assert output.weights.iloc[0, 0] == 0.5
