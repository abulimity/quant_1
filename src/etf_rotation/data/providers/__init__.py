"""数据源 provider 包：契约常量、校验与注册表。

注册表是「加一个源只新增一个文件」的落点：provider 模块在底部调用
`register(<实例>)`，`load_builtin()` 集中导入内置源模块完成注册。
"""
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
    "available",
    "base",
    "get",
    "load_builtin",
    "register",
    "validate_bars",
]

from etf_rotation.data.providers import base  # noqa: E402  (包自引用，供 `providers.base` 访问)

# 模块级注册表：按注册顺序保留 provider 实例。
_REGISTRY: dict[str, Provider] = {}


def register(provider: Provider) -> Provider:
    """注册一个 provider，重名抛 ValueError。返回入参，便于链式使用。"""
    name = provider.name
    if name in _REGISTRY:
        raise ValueError(f"provider already registered: {name}")
    _REGISTRY[name] = provider
    return provider


def get(name: str) -> Provider:
    """按名字取 provider，未知名字抛 KeyError 并列出可用名字。"""
    try:
        return _REGISTRY[name]
    except KeyError:
        raise KeyError(f"unknown provider: {name!r}; available: {', '.join(_REGISTRY) or '<none>'}") from None


def available() -> tuple[str, ...]:
    """已注册的 provider 名字，按注册顺序。"""
    return tuple(_REGISTRY)


_BUILTIN_MODULES: tuple[str, ...] = ("tushare", "yahoo")


def load_builtin() -> tuple[str, ...]:
    """导入内置 provider 模块触发注册。幂等：重复调用只返回当前名字元组。

    某个源的依赖没装（例如只做 tushare 建库的环境没有 yfinance）时只告警跳过，
    不让整个数据层不可用：仓库里唯一写 warehouse 的入口是 curate_data.py，
    它不该因为一个补充源缺依赖就跑不起来。
    """
    import importlib
    import logging

    for name in _BUILTIN_MODULES:
        try:
            importlib.import_module(f"etf_rotation.data.providers.{name}")
        except ImportError as err:
            logging.getLogger(__name__).warning(
                "provider %s unavailable, skipped: %s", name, err)
    return available()
