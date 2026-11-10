"""数据源 provider 包：契约常量与校验（注册表在后续 Task 加入）。"""
from __future__ import annotations

from etf_rotation.data.providers.base import (
    BAR_COLUMNS,
    CALENDAR_COLUMNS,
    SYMBOL_COLUMNS,
    VOLUME_UNITS,
    Provider,
    validate_bars,
)

__all__ = [
    "BAR_COLUMNS",
    "CALENDAR_COLUMNS",
    "SYMBOL_COLUMNS",
    "VOLUME_UNITS",
    "Provider",
    "validate_bars",
    "base",
]

from etf_rotation.data.providers import base  # noqa: E402  (包自引用，供 `providers.base` 访问)
