from dataclasses import dataclass
from typing import Any

import pandas as pd

from investment_research.storage import RecordError


class InputError(ValueError):
    """Raised when strategy input does not meet its data contract."""


def load_registered_data(service, data_version_id: str) -> pd.DataFrame:
    try:
        version = service.get(data_version_id)
    except RecordError as exc:
        raise InputError(str(exc)) from exc
    if version["kind"] != "data_version":
        raise InputError("record is not a data version")
    files = version["content"].get("files")
    if not isinstance(files, list) or not files:
        raise InputError("data version must list files")
    frames = []
    for relative in files:
        path = (service.root / relative).resolve()
        if service.root not in path.parents or not path.is_file():
            raise InputError(f"data version file not found: {relative}")
        try:
            if path.suffix.lower() == ".parquet":
                frame = pd.read_parquet(path)
            elif path.suffix.lower() == ".csv":
                frame = pd.read_csv(path, index_col=0, parse_dates=True)
            else:
                raise InputError(f"unsupported data file type: {path.suffix}")
        except (OSError, ValueError) as exc:
            raise InputError(f"cannot read data version file: {relative}") from exc
        if not isinstance(frame.index, pd.DatetimeIndex):
            raise InputError(f"data version file needs a date index: {relative}")
        frames.append(frame)
    result = pd.concat(frames, axis=1)
    if result.columns.has_duplicates:
        raise InputError("registered data files contain duplicate columns")
    return result


@dataclass(frozen=True)
class StrategyInput:
    data: pd.DataFrame
    params: dict[str, Any]
    context: dict[str, Any]
    exploratory: bool


def build_strategy_input(
    data: pd.DataFrame,
    params: dict[str, Any],
    *,
    start: str,
    end: str,
    frequency: str,
    rules_version: str,
    data_version_id: str | None,
    assets: list[str],
    metadata: dict[str, Any] | None = None,
) -> StrategyInput:
    if not isinstance(data, pd.DataFrame) or data.empty:
        raise InputError("data must be a non-empty DataFrame")
    if not isinstance(data.index, pd.DatetimeIndex) or data.index.has_duplicates:
        raise InputError("data index must contain unique dates")
    if not isinstance(params, dict) or not isinstance(assets, list) or not assets:
        raise InputError("params and assets must be provided")
    missing = [asset for asset in assets if asset not in data.columns]
    if missing:
        raise InputError("missing asset columns: " + ", ".join(missing))
    start_date, end_date = pd.Timestamp(start), pd.Timestamp(end)
    if start_date > end_date:
        raise InputError("start must be on or before end")
    metadata = metadata or {}
    ordered = data.sort_index()
    frame = ordered.loc[(ordered.index >= start_date) & (ordered.index <= end_date)].copy(deep=True)
    if frame.empty:
        raise InputError("no rows in sample")
    available = metadata.get("available_at")
    if available is not None:
        if not isinstance(available, str):
            raise InputError("available_at must be an ISO timestamp")
        try:
            available_at = pd.Timestamp(available)
        except (TypeError, ValueError, OverflowError) as exc:
            raise InputError("available_at must be an ISO timestamp") from exc
        if pd.isna(available_at):
            raise InputError("available_at must be an ISO timestamp")
        index = frame.index
        if available_at.tzinfo is not None:
            index = index.tz_localize("UTC") if index.tz is None else index.tz_convert("UTC")
            available_at = available_at.tz_convert("UTC")
        elif frame.index.tz is not None:
            raise InputError("available_at timezone must match the data index")
        frame = frame.loc[index <= available_at]
        if frame.empty:
            raise InputError("no data was available by the requested time")
    for block in frame._mgr.blocks:
        block.values.setflags(write=False)
    metadata_missing = [name for name in ("available_at", "timezone") if not metadata.get(name)]
    context = {
        **metadata,
        "start": start_date.isoformat(),
        "end": end_date.isoformat(),
        "frequency": frequency,
        "rules_version": rules_version,
        "data_version_id": data_version_id,
        "assets": list(assets),
        "metadata_missing": metadata_missing,
    }
    return StrategyInput(frame, dict(params), context, exploratory=not bool(data_version_id) or bool(metadata_missing))
