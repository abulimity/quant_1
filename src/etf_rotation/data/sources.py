"""各数据源的 bronze 落盘位置与「是否进 warehouse」声明。

一个源在这里占一行 `SourceSpec`。加源只改这一处加上 provider 模块，
`snapshot` 与 `paths` 都从这里派生，不再各自写死文件清单。

`feeds_warehouse` 决定三件事：
- 是否进 `data_snapshot_id`（只枚举进主表的源，补源不进，抓一次补源不换历史 run 身份）；
- `curate` 是否把它并进 warehouse；
- `scripts/curate_data.py` 是否处理它。

`actions` 是「只落 warehouse、不进快照」的旁路表。判据是**它是否影响任何回测数字**：
`corporate_actions` 当前只做留存记账，策略与回测都不读它，所以写进库但不进
`data_snapshot_id`。把它算进快照会平白换掉全部历史 run 的身份，与设计决策 5
「只枚举进主表的源」同一道理。将来若真的用它重算复权，就要同时改这里与
`_files()`，让它进快照。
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

    `actions` 只被 curate 读来写 `corporate_actions` 表，不进快照（理由见模块 docstring）。
    """

    name: str
    bars: Path
    symbols: Path
    calendar: Path | None
    default_volume_unit: str
    feeds_warehouse: bool
    extra: tuple[Path, ...] = field(default=())
    actions: Path | None = None


def all_sources() -> tuple[SourceSpec, ...]:
    """本期两个源。每次调用重建，`extra` 里的 glob 因此总是当前磁盘状态。"""
    fetched = sorted(paths.FETCHED.glob("*.parquet")) if paths.FETCHED.exists() else []
    return (
        SourceSpec(
            name="tushare", bars=paths.BARS, symbols=paths.SYMBOLS, calendar=None,
            default_volume_unit="lot", feeds_warehouse=True,
            extra=(paths.ADJ, paths.IDX, *fetched),
            actions=paths.CORPORATE_ACTIONS,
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


def _files(
    specs: tuple[SourceSpec, ...] | list[SourceSpec], *, only_existing: bool,
    include_actions: bool,
) -> list[Path]:
    """收集给定源声明的文件，按路径去重并按 as_posix() 排序。

    `only_existing=True` 用于「有哪些 bronze 可用」（bronze_files）；
    `False` 用于「快照必须覆盖什么」（warehouse_inputs）：声明了就要进快照，
    缺失的文件留给 hash 阶段抛 FileNotFoundError，不能在这里被悄悄剔掉，
    否则换错数据目录也会得到一个格式合法、可复现性为零的快照 id。

    `include_actions=False` 时不收 `spec.actions`：那张表只做留存，不进身份。
    """
    seen: dict[str, Path] = {}
    for spec in specs:
        candidates: list[Path] = [spec.bars, spec.symbols]
        if spec.calendar is not None:
            candidates.append(spec.calendar)
        candidates.extend(spec.extra)
        if include_actions and spec.actions is not None:
            candidates.append(spec.actions)
        for path in candidates:
            if path is None:
                continue
            if only_existing and not Path(path).exists():
                continue
            seen.setdefault(Path(path).as_posix(), Path(path))
    return [seen[k] for k in sorted(seen)]


def bronze_files() -> list[Path]:
    """所有源的 bronze 文件（只含实际存在的，含只做留存的 corporate_actions）。"""
    return _files(all_sources(), only_existing=True, include_actions=True)


def warehouse_inputs() -> list[Path]:
    """进 warehouse 的源声明的全部文件，`data_snapshot_id` 只枚举这些。

    缺失的文件也留在这里：快照要对「数据不在」硬失败，而不是算出一个新 id。
    `corporate_actions` 不进快照：策略与回测都不读它，把它算进去会平白换掉
    全部历史 run 的身份（见模块 docstring）。
    """
    return _files(
        [s for s in all_sources() if s.feeds_warehouse],
        only_existing=False, include_actions=False)
