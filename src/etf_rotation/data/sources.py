"""各数据源的 bronze 落盘位置与「是否进 warehouse」声明。

一个源在这里占一行 `SourceSpec`。加源只改这一处加上 provider 模块，
`snapshot` 与 `paths` 都从这里派生，不再各自写死文件清单。

`feeds_warehouse` 决定三件事：
- 是否进 `data_snapshot_id`（只枚举进主表的源，补源不进，抓一次补源不换历史 run 身份）；
- `curate` 是否把它并进 warehouse；
- `scripts/curate_data.py` 是否处理它。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from etf_rotation.data import paths


@dataclass(frozen=True)
class SourceSpec:
    """一个源在 bronze 的落盘位置与身份声明。

    `default_volume_unit` 是给旧 bronze 文件兜底的：老文件没有 `volume_unit` 列，
    用这里的值补齐才能算出与既有 warehouse 一致的 `amount`。
    """

    name: str
    bars: Path
    symbols: Path
    calendar: Path | None
    default_volume_unit: str
    feeds_warehouse: bool
    extra: tuple[Path, ...] = field(default=())


def all_sources() -> tuple[SourceSpec, ...]:
    """本期两个源。每次调用重建，`extra` 里的 glob 因此总是当前磁盘状态。"""
    fetched = sorted(paths.FETCHED.glob("*.parquet")) if paths.FETCHED.exists() else []
    return (
        SourceSpec(
            name="tushare", bars=paths.BARS, symbols=paths.SYMBOLS, calendar=None,
            default_volume_unit="lot", feeds_warehouse=True,
            extra=(paths.ADJ, paths.IDX, *fetched),
        ),
        SourceSpec(
            name="yahoo", bars=paths.YAHOO_BARS, symbols=paths.YAHOO_SYMBOLS,
            calendar=paths.YAHOO_CALENDAR,
            default_volume_unit="share", feeds_warehouse=False,
        ),
    )


def source(name: str) -> SourceSpec:
    """按名字取源声明，未知名字抛 KeyError。"""
    for spec in all_sources():
        if spec.name == name:
            return spec
    raise KeyError(f"unknown source: {name!r}")


def _files(specs: tuple[SourceSpec, ...] | list[SourceSpec]) -> list[Path]:
    """收集给定源里实际存在的文件，按路径去重并按 as_posix() 排序。"""
    seen: dict[str, Path] = {}
    for spec in specs:
        candidates: list[Path] = [spec.bars, spec.symbols]
        if spec.calendar is not None:
            candidates.append(spec.calendar)
        candidates.extend(spec.extra)
        for path in candidates:
            if path is not None and Path(path).exists():
                seen.setdefault(Path(path).as_posix(), Path(path))
    return [seen[k] for k in sorted(seen)]


def bronze_files() -> list[Path]:
    """所有源的 bronze 文件（只含实际存在的）。"""
    return _files(all_sources())


def warehouse_inputs() -> list[Path]:
    """进 warehouse 的源的文件，`data_snapshot_id` 只枚举这些。"""
    return _files([s for s in all_sources() if s.feeds_warehouse])
