import numpy as np
import pandas as pd
import pytest

from investment_research.data_sources.input import InputError, build_strategy_input
from investment_research.strategy.interface import TargetWeights, WeightError, validate_target_weights


def test_input_excludes_dates_after_end_and_keeps_metadata():
    frame = pd.DataFrame({"ETF": [100.0, 101.0, 102.0]}, index=pd.date_range("2020-01-01", periods=3))
    strategy_input = build_strategy_input(
        frame, {"window": 20}, start="2020-01-01", end="2020-01-02", frequency="daily",
        rules_version="rules-1", data_version_id="data_1", assets=["ETF"],
        metadata={"fields": ["close"], "timezone": "Asia/Shanghai", "available_at": "2020-01-02T23:59:59"},
    )

    assert list(strategy_input.data.index) == list(pd.date_range("2020-01-01", periods=2))
    assert strategy_input.context["timezone"] == "Asia/Shanghai"
    assert strategy_input.context["fields"] == ["close"]
    assert strategy_input.exploratory is False


def test_input_excludes_rows_not_yet_available_and_rejects_unparseable_time():
    frame = pd.DataFrame({"ETF": [100.0, 101.0, 102.0]}, index=pd.date_range("2020-01-01", periods=3))
    result = build_strategy_input(
        frame, {}, start="2020-01-01", end="2020-01-03", frequency="daily",
        rules_version="r1", data_version_id="d1", assets=["ETF"],
        metadata={"fields": ["close"], "timezone": "UTC", "available_at": "2020-01-02T23:59:59"},
    )

    assert list(result.data.index) == list(pd.date_range("2020-01-01", periods=2))
    assert result.context["available_at"] == "2020-01-02T23:59:59"
    with pytest.raises(InputError, match="ISO timestamp"):
        build_strategy_input(
            frame, {}, start="2020-01-01", end="2020-01-03", frequency="daily",
            rules_version="r1", data_version_id="d1", assets=["ETF"],
            metadata={"fields": ["close"], "timezone": "UTC", "available_at": "after_close"},
        )


def test_missing_data_version_marks_input_exploratory():
    frame = pd.DataFrame({"ETF": [100.0]}, index=pd.date_range("2020-01-01", periods=1))
    result = build_strategy_input(frame, {}, start="2020-01-01", end="2020-01-01", frequency="daily", rules_version="r1", data_version_id=None, assets=["ETF"])
    assert result.exploratory is True
    assert result.context["data_version_id"] is None


def test_missing_required_assets_raise_input_error():
    frame = pd.DataFrame({"OTHER": [100.0]}, index=pd.date_range("2020-01-01", periods=1))
    with pytest.raises(InputError, match="missing asset columns"):
        build_strategy_input(frame, {}, start="2020-01-01", end="2020-01-01", frequency="daily", rules_version="r1", data_version_id="d1", assets=["ETF"])


def test_target_weights_must_align_and_obey_weight_bounds():
    dates = pd.date_range("2020-01-01", periods=2)
    data = pd.DataFrame({"ETF": [100.0, 101.0]}, index=dates)
    good = TargetWeights(pd.DataFrame({"ETF": [0.5, 1.0]}, index=dates))
    assert validate_target_weights(good, data, ["ETF"]) is good

    invalid = TargetWeights(pd.DataFrame({"ETF": [1.1, 0.0]}, index=dates))
    with pytest.raises(WeightError, match="row sum"):
        validate_target_weights(invalid, data, ["ETF"])


def test_target_weights_reject_nonfinite_and_misaligned_dates():
    dates = pd.date_range("2020-01-01", periods=1)
    data = pd.DataFrame({"ETF": [100.0]}, index=dates)
    with pytest.raises(WeightError, match="finite"):
        validate_target_weights(TargetWeights(pd.DataFrame({"ETF": [np.nan]}, index=dates)), data, ["ETF"])
    with pytest.raises(WeightError, match="index"):
        validate_target_weights(TargetWeights(pd.DataFrame({"ETF": [0.5]}, index=pd.date_range("2020-01-02", periods=1))), data, ["ETF"])
import pandas as pd
import pytest

from investment_research.data_sources.input import InputError, build_strategy_input


def test_strategy_input_data_copy_is_read_only():
    source = pd.DataFrame({"ETF": [100.0]}, index=pd.date_range("2020-01-01", periods=1))
    result = build_strategy_input(source, {}, start="2020-01-01", end="2020-01-01", frequency="daily", rules_version="r1", data_version_id="d1", assets=["ETF"])

    with pytest.raises(ValueError, match="read-only"):
        result.data.iloc[0, 0] = 999.0
    assert source.iloc[0, 0] == 100.0


def test_strategy_input_rejects_an_empty_requested_sample():
    source = pd.DataFrame({"ETF": [100.0]}, index=pd.date_range("2020-01-01", periods=1))
    with pytest.raises(InputError, match="no rows in sample"):
        build_strategy_input(source, {}, start="2021-01-01", end="2021-01-02", frequency="daily", rules_version="r1", data_version_id="d1", assets=["ETF"])
import pandas as pd

from investment_research.data_sources.input import build_strategy_input


def test_incomplete_data_metadata_marks_input_exploratory():
    frame = pd.DataFrame({"ETF": [100.0]}, index=pd.date_range("2020-01-01", periods=1))
    result = build_strategy_input(frame, {}, start="2020-01-01", end="2020-01-01", frequency="daily", rules_version="r1", data_version_id="d1", assets=["ETF"], metadata={"fields": ["ETF"]})

    assert result.exploratory is True
    assert result.context["metadata_missing"] == ["available_at", "timezone"]
from pathlib import Path

import pandas as pd
import pytest

from investment_research.data_sources.input import InputError, load_registered_data
from investment_research.records import RecordService


def test_loads_files_from_a_registered_data_version(tmp_path: Path):
    service = RecordService(tmp_path / "research")
    source = service.create("data_source", {"name": "Local CSV"})
    data_file = service.root / "data_sources" / source["id"] / "files" / "prices.csv"
    data_file.parent.mkdir(parents=True)
    data_file.write_text("date,ETF\n2024-01-02,100\n", encoding="utf-8")
    version = service.create("data_version", {"files": [data_file.relative_to(service.root).as_posix()]}, links={"source_id": source["id"]}, version=1, reason="Initial")

    result = load_registered_data(service, version["id"])

    assert result.loc[pd.Timestamp("2024-01-02"), "ETF"] == 100


def test_registered_data_loader_rejects_missing_files(tmp_path: Path):
    service = RecordService(tmp_path / "research")
    source = service.create("data_source", {"name": "Local CSV"})
    version = service.create("data_version", {"files": ["missing.csv"]}, links={"source_id": source["id"]}, version=1, reason="Initial")

    with pytest.raises(InputError, match="data version file not found"):
        load_registered_data(service, version["id"])
