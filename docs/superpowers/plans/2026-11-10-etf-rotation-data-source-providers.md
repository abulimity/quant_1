# 数据源 Provider 抽象层 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 把数据摄取从「tushare 硬编码」改成「provider 注册表 + 统一行式契约」，首期接入 yfinance 港股与美股 ETF，让以后加第三个数据源只新增一个文件。

**Architecture:** 新增 `data/providers/` 包，定义 `Provider` 协议与统一 bar 长表契约。tushare 与 yahoo 各实现一个 provider，输出同名列同单位的数据。`data/sources.py` 声明各源的 bronze 落盘位置与「是否进 warehouse」，`snapshot` 与 `paths` 都从它派生。`curate` 按源读 bronze、转契约、合表、分配主键，并把 `currency` / `exchange` / `calendar` 改成取真值。策略层与回测引擎不改。

**Tech Stack:** Python 3.10、pandas 2.3.3、pyarrow、duckdb 1.5.6、yfinance 1.7.0（已安装）、tushare 1.4.29、pytest。

**Spec:** `docs/superpowers/specs/2026-10-10-etf-rotation-design.md`（数据层职责与「不依赖商业 SDK」约束）加本文件的「设计决策」一节。本项目没有独立的数据源 spec，决策来源是 2026-11-10 的澄清结论与 `AGENTS.md` 的技术约束。

## 本版修订（相对 2026-11-10 初稿）

初稿审阅发现五处会卡住实现或让数值静默变化的问题。本版逐条修正，改动的口径以本节为准。

1. **yahoo 数据只进 bronze，不进 warehouse 主表。** 理由见「设计决策 7」。初稿让多源合表，实测会让 `avg20` 的 NaN 率从 63.25% 升到 84.54%，流动性门槛大面积失效。
2. **`symbol_id` 改成就地保留已有映射。** 初稿按 ticker 重排，实测加入 8 个 yahoo ticker 会让 1259 个存量标的换号，`symbols` 指纹变，历史 run 的 `data_snapshot_id` 全部失效。
3. **`data_snapshot_id` 只枚举进 warehouse 的源。** 否则抓一次 yahoo 就会换掉所有历史 run 的身份。
4. **yahoo provider 改用 `Ticker.history`。** 实测 `yf.download` 会吞掉 `YFRateLimitError` 并返回空表，初稿的重试是死代码。
5. **补上 tushare 旧 bronze 到 12 列契约的适配层。** 现有 bronze 的列与契约完全不同，初稿没有任何一处负责转换。

## 设计决策

这九条是本次已定的口径。实现时不要重新讨论，改动它们必须先改本文件。

1. **Provider 输出 ticker 键，不输出 symbol_id。** `symbol_id` 是 warehouse 内部主键，由 `curate` 统一分配。这样加源不需要重编号，也不需要各源对齐主键。
2. **bar 长表契约固定 12 列**，见 `BAR_COLUMNS`。价格是原币未复权价，复权靠 `adj_factor` 表达。
3. **复权口径统一为比例因子。** 契约只要求 `close × adj_factor / adj_factor_last` 等于复权收盘价。tushare 直接给累计因子，yahoo 用 `Adj Close / Close` 算出比例。这个式子与 `scripts/curate_data.py` 现有的内联复权实现一致，复权口径不改。
4. **成交量保留源单位，单位记在 `volume_unit`。** 取值为 `lot` 或 `share`。`curate` 按 `volume_unit` 算 `amount`，`lot` 乘 100，`share` 乘 1。这样 tushare 的 `amount` 数值与现在完全一致。
5. **`data_snapshot_id` 只枚举「进 warehouse」的源。** `SourceSpec.feeds_warehouse` 为 `True` 的源，其 bronze 文件才进快照。加一个进主表的源时快照自动变，加一个只做补充的源时快照不动。
6. **不改策略、不改回测引擎、不改 `config/params.yaml`。** 首期新增的标的不进策略池，也不进 warehouse。
7. **yahoo 数据只落 bronze，不进 warehouse。** `SourceSpec.feeds_warehouse = False`。仓库实测（2026-11-12 复现，见 `docs/数据源接入.md`）：混入一个港股标的会让价格面板从 1838 行变 2905 行，`rolling(20).mean()` 的有效窗口被稀释，`avg20` 的 NaN 率从 63.25% 升到 84.54%，`min_avg_amount20`（5,000,000）门槛在 A 股列上少通过 323,859 个格子。要进主表必须先改 `pipeline.load_prices` 的取数范围与 `data/calendar.py` 的 `trading_days` 过滤条件，属于独立一期。
8. **`symbol_id` 就地保留。** 分配规则：已有 ticker 沿用 warehouse `symbols` 表里的 `symbol_id`，新 ticker 从 `max(symbol_id) + 1` 起按 ticker 字典序依次追加。首次建库（无已有映射）时按 ticker 字典序从 1 连续编号，与现有仓库一致。
9. **yfinance 抓数走 `Ticker.history`，不走 `yf.download`。** 实测 `yf.download` 在 `multi._download_one` 里用 `except Exception` 兜住一切并返回空表，`YFRateLimitError` 永远传不出来。`Ticker.history` 在 `scrapers/history.py:297` 显式重抛该异常。默认 `raise_errors=False` 时它返回带列名的空表，不抛异常。

已否决的方案。

- **把成交量统一换算成股再落库。** 这会让 `bars_daily.volume` 数值全变，warehouse 指纹变，所有历史 run 身份失效，需要重建整套证据链。收益与代价不成比例。
- **让 yahoo 数据进 `bars_daily` 与 `close_adj`。** 见决策 7 的实测数字。而且与验收条件「回测指标逐值一致」不能同时成立。
- **跨市场交易日历。** `data/calendar.py::trading_days` 的 SQL 没有 exchange 过滤条件。同一交易日出现 CN / HK / US 三行时，返回的 `DatetimeIndex` 带重复日期，`shift_by_trading_days` 的 `pos` 字典会被后一行覆盖。本期 `trading_calendar` 仍只写 `exchange = "SSE"` 一份，跨市场日历留到后续计划。

## Global Constraints

- 环境：`.venv\Scripts\python.exe`。跑任何 Python 前 `$env:PYTHONIOENCODING="utf-8"`。
- 中文文档按 `.opencode/skills/zh-plain`：先结论、一句一事、主动语态、不用破折号和分号。
- 不改 `src/etf_rotation/pipeline.py`、`signals/`、`portfolio/`、`execution/`、`backtest/`、`config/params.yaml`。
- 不回写 `reports/**`。本计划不产生新的证据型 run，基线数字不动。
- `.env` 的 token 不得打印、提交、写日志。新增的 `HTTP_PROXY` 等环境变量同理。
- `data/` 与 `reports/runs/` 已被 `.gitignore` 忽略，只有源码、测试、`docs/**`、`CHANGELOG.md` 可提交。
- 读 `data/warehouse.duckdb` 一律 `read_only=True`。
- 一个 Task 一个 commit。每个 Task 结束跑自己的测试文件，Task 9 跑全量。
- 加依赖只改 `pyproject.toml`。`requirements.txt` 是 `uv pip freeze` 产物，由维护者在验收时统一刷新，实现者不手改。
- 测试必须能离线跑。任何触网的用例都打桩，`yf.Ticker` 与 `ts.pro_api` 一律 monkeypatch。
- 改前基线：`pytest tests -q` 为 **297 passed**，耗时约 104 秒。验收时用例数应大于这个数。

## 现有数据流（改前）

回测主路径读 warehouse，不读 bronze。改动前必须知道这条链路，否则会误判影响面。

| 数据 | 函数 | 来源 |
|---|---|---|
| 收盘/开盘/成交额面板 | `pipeline.load_prices` | warehouse `close_adj` + `bars_daily` JOIN `symbols` |
| 交易日历 | `calendar.trading_days` | warehouse `trading_calendar` |
| 五个指数 | `pipeline.load_indices` | bronze `index_daily.parquet` 与 `etf_rotation/*.parquet` |
| ETF 基础信息 | `pipeline.load_fund_basic` | bronze `etf_rotation/fund_basic.parquet` |
| 信号缓存 | `signals.cache.cache_root` | `warehouse.duckdb` 同级的 `cache/signals/` |

关键约束：`load_prices` 用 `pivot` 把 `close_adj` 里**全部** ticker 透成列，日期取并集。所以「标的不进策略池」不等于「数据不进面板」。

`warehouse` 不存在时没有兜底，`load_prices` 与 `trading_days` 都直接抛 `IOException`。唯一写 warehouse 的入口是 `scripts/curate_data.py`。

## Review Focus

这五类是规格没写、但实现时最容易出错的输入。每条都已在对应 Task 里配了测试。

1. **同一 ticker 在源里重复出现。** yahoo 对停牌日可能返回重复索引，tushare 在退市边界可能重复。下游 `merge` 会放大行数。`validate_bars` 必须对 `(ticker, ts)` 硬失败，不能静默去重。
2. **港股索引带时区。** `Ticker("2800.HK").history(...)` 返回 `datetime64[ns, Asia/Hong_Kong]`，`Ticker("513100.SS")` 返回 `Asia/Shanghai`。直接入库会让 `ts` 变成带时区的比较，`trading_days` 的对齐失效。provider 必须把索引转成 naive 日期。
3. **`Adj Close` 全 NaN 或 `Close` 为 0。** 新上市标的早期可能没有 `Adj Close`。`Close` 为 0 时 `Adj Close / Close` 产出 `inf`。两种情况都必须落到 1.0，且 `validate_bars` 要拒绝非有限值。
4. **交易日历混入多市场。** `trading_calendar` 的主键是 `(exchange, ts)`，但 `trading_days` 不按 exchange 过滤。同一交易日存在两行时返回重复日期，`shift_by_trading_days` 的交易日序号错位。本期只写 `SSE`，并加回归测试。
5. **非主表源误进快照。** yahoo 文件进了 `data_snapshot_id`，抓一次数据就会换掉所有历史 run 的身份。`feeds_warehouse` 必须显式声明，测试要覆盖「不进主表的源不影响快照」。

## 任务与依赖

| 阶段 | Task | 预估 | 依赖 |
|---|---|---|---|
| 契约 | 1 Provider 协议与 bar 校验 | 2.5 h | 无 |
| 契约 | 2 源注册表与 bronze 位置声明 | 2.0 h | 1 |
| 接入 | 3 yahoo provider | 3.0 h | 1、2 |
| 迁回 | 4 tushare 迁成 provider | 2.5 h | 1、2 |
| 身份 | 5 快照按 feeds_warehouse 枚举 | 1.5 h | 2 |
| 落库 | 6 curate 多源适配与真值字段 | 3.5 h | 3、4、5 |
| 抓数 | 7 yahoo 抓数脚本 | 1.5 h | 3 |
| 对照 | 8 双源口径对照脚本 | 2.0 h | 6、7 |
| 收口 | 9 文档回填与全量验收 | 2.0 h | 全部 |

合计约 20.5 h，串行 2 到 3 个工作日。Task 5 与前四个 Task 无强依赖，可以并行。Task 7 只依赖 Task 3，不必等 Task 6。

---

## Task 1: Provider 协议与 bar 校验

**Files:**
- Create: `src/etf_rotation/data/providers/__init__.py`
- Create: `src/etf_rotation/data/providers/base.py`
- Create: `tests/test_providers_base.py`

**Interfaces:**
- Produces: `BAR_COLUMNS: tuple[str, ...]`，固定为 `("ticker", "ts", "open", "high", "low", "close", "volume", "amount", "adj_factor", "currency", "exchange", "calendar")`。
- Produces: `VOLUME_UNITS: tuple[str, ...] == ("lot", "share")`。
- Produces: `validate_bars(df: pd.DataFrame) -> pd.DataFrame`。校验通过返回入参同一个对象，失败抛 `ValueError`，消息以 `bars validation failed:` 开头并列出全部问题。
- Produces: `Provider` 协议类，属性 `name: str`、`volume_unit: str`，方法 `fetch_bars(tickers: list[str], start: str, end: str) -> pd.DataFrame`、`fetch_symbols(tickers: list[str] | None = None) -> pd.DataFrame`、`fetch_calendar(start: str, end: str) -> pd.DataFrame`。
- Produces: `SYMBOL_COLUMNS: tuple[str, ...] == ("ticker", "name", "currency", "exchange", "calendar", "listed_on", "volume_unit")`。
- Produces: `CALENDAR_COLUMNS: tuple[str, ...] == ("exchange", "ts", "is_open", "session_close_utc", "source")`。

- [x] **Step 1: 写失败测试**

```python
# tests/test_providers_base.py
"""bar 长表契约：列、类型、去重、因子非负、量纲单位。"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from etf_rotation.data.providers import base


def _ok() -> pd.DataFrame:
    return pd.DataFrame({
        "ticker": ["2800.HK", "2800.HK"],
        "ts": pd.to_datetime(["2024-01-02", "2024-01-03"]),
        "open": [17.28, 16.72], "high": [17.40, 16.90],
        "low": [16.90, 16.70], "close": [16.94, 16.79],
        "volume": [211687554.0, 455797370.0], "amount": [3.6e9, 7.6e9],
        "adj_factor": [0.9531, 0.9530],
        "currency": ["HKD", "HKD"], "exchange": ["XHKG", "XHKG"],
        "calendar": ["HK", "HK"],
    })


def test_accepts_conforming_frame():
    df = _ok()
    assert base.validate_bars(df) is df


def test_bars_columns_are_fixed():
    assert base.BAR_COLUMNS == (
        "ticker", "ts", "open", "high", "low", "close", "volume", "amount",
        "adj_factor", "currency", "exchange", "calendar")


def test_rejects_missing_column():
    df = _ok().drop(columns=["adj_factor"])
    with pytest.raises(ValueError, match="bars validation failed"):
        base.validate_bars(df)


def test_rejects_extra_column():
    """各源不得偷偷塞列：多余列会让不同源的契约悄悄分叉。"""
    df = _ok().assign(downloaded_at=pd.Timestamp("2024-01-02"))
    with pytest.raises(ValueError, match="unexpected"):
        base.validate_bars(df)


def test_rejects_duplicate_ticker_ts():
    df = pd.concat([_ok(), _ok().iloc[[0]]], ignore_index=True)
    with pytest.raises(ValueError, match="duplicate"):
        base.validate_bars(df)


def test_rejects_tz_aware_ts():
    df = _ok()
    df["ts"] = df["ts"].dt.tz_localize("Asia/Hong_Kong")
    with pytest.raises(ValueError, match="tz"):
        base.validate_bars(df)


def test_rejects_nonpositive_adj_factor():
    df = _ok()
    df.loc[0, "adj_factor"] = 0.0
    with pytest.raises(ValueError, match="adj_factor"):
        base.validate_bars(df)


def test_rejects_nonfinite_adj_factor():
    """Close 为 0 时 Adj Close / Close 产出 inf，必须在契约层挡住。"""
    df = _ok()
    df.loc[0, "adj_factor"] = np.inf
    with pytest.raises(ValueError, match="adj_factor"):
        base.validate_bars(df)


def test_rejects_negative_volume():
    df = _ok()
    df.loc[0, "volume"] = -1.0
    with pytest.raises(ValueError, match="volume"):
        base.validate_bars(df)


def test_rejects_unknown_currency():
    df = _ok()
    df["currency"] = ["HKD", "hkd"]
    with pytest.raises(ValueError, match="currency"):
        base.validate_bars(df)


def test_volume_unit_must_be_known():
    assert base.VOLUME_UNITS == ("lot", "share")
```

- [x] **Step 2: 跑测试确认失败**

Run: `.venv\Scripts\python.exe -m pytest tests/test_providers_base.py -q`
Expected: FAIL，`ModuleNotFoundError: No module named 'etf_rotation.data.providers'`

- [x] **Step 3: 实现 `base.py` 与包初始化**

`base.py` 写常量、`Provider` 协议（用 `typing.Protocol`，不加 `@runtime_checkable`，本计划不做 `isinstance` 检查）、`validate_bars`。

`validate_bars` 的检查顺序固定，全部问题收集完再抛一次，消息格式 `bars validation failed: <问题1>; <问题2>`。检查项：
1. 多余列：`set(df.columns) - set(BAR_COLUMNS)` 非空即报，消息含 `unexpected`。
2. 缺列：`set(BAR_COLUMNS) - set(df.columns)`，消息含 `missing`。
3. `ts` 必须是 `datetime64` 且 `df["ts"].dt.tz is not None` 为假，消息含 `tz`。
4. `(ticker, ts)` 重复，消息含 `duplicate`。
5. `adj_factor` 必须 `np.isfinite` 且 `> 0`，消息含 `adj_factor`。
6. `volume` 必须 `np.isfinite` 且 `>= 0`，消息含 `volume`。
7. `currency` 必须匹配 `^[A-Z]{3}$`，消息含 `currency`。
8. `exchange` 与 `calendar` 不能为空串或 NaN。

`providers/__init__.py` 只导出 `base` 里的常量与类，本 Task 不写注册表。

- [x] **Step 4: 跑测试确认通过**

Run: `.venv\Scripts\python.exe -m pytest tests/test_providers_base.py -q`
Expected: 11 passed

- [x] **Step 5: Commit**

```bash
git add src/etf_rotation/data/providers/__init__.py src/etf_rotation/data/providers/base.py tests/test_providers_base.py
git commit -m "feat(data): add provider contract and bars validation"
```

---

## Task 2: 源注册表与 bronze 位置声明

**Files:**
- Create: `src/etf_rotation/data/sources.py`
- Modify: `src/etf_rotation/data/providers/__init__.py`
- Modify: `src/etf_rotation/data/paths.py:20-42`
- Create: `tests/test_sources.py`

**Interfaces:**
- Consumes: Task 1 的 `Provider` 协议。
- Produces: `providers.register(provider)` 写入模块级 `_REGISTRY`，重复注册同名 provider 抛 `ValueError`（消息含 `already registered`）。
- Produces: `providers.get(name: str) -> Provider`，未知名字抛 `KeyError`，消息含可用名字。
- Produces: `providers.available() -> tuple[str, ...]`，返回注册顺序的名字元组。
- Produces: `sources.SourceSpec`，frozen dataclass，字段 `name: str`、`bars: Path`、`symbols: Path`、`calendar: Path | None`、`default_volume_unit: str`、`feeds_warehouse: bool`、`extra: tuple[Path, ...] = ()`。
- Produces: `sources.all_sources() -> tuple[SourceSpec, ...]`，本期返回 tushare 与 yahoo 两项。tushare 的 `feeds_warehouse=True`，yahoo 的 `feeds_warehouse=False`。
- Produces: `sources.bronze_files() -> list[Path]`，返回所有源里**实际存在**的文件，按路径去重后按 `as_posix()` 排序。
- Produces: `sources.warehouse_inputs() -> list[Path]`，只返回 `feeds_warehouse=True` 的源的文件，`data_snapshot_id` 用它。
- Produces: `sources.source(name: str) -> SourceSpec`。
- Produces（`paths.py`）: `paths.YAHOO_BARS`、`paths.YAHOO_SYMBOLS`、`paths.YAHOO_CALENDAR`，环境变量覆盖名分别是 `ETF_YAHOO_BARS_PARQUET`、`ETF_YAHOO_SYMBOLS_PARQUET`、`ETF_YAHOO_CALENDAR_PARQUET`，默认落在 `data/bronze/yahoo/`。
- 说明（重要）：`default_volume_unit` 是给**旧 bronze 文件**兜底的。现有的 `data/bronze/tushare/.../symbols.parquet` 没有 `volume_unit` 列，用 `"lot"` 补齐后才能算出与现在一致的 `amount`。新抓的文件由 provider 直接写该列。
- 说明（重要）：`all_sources()` 是**函数**，每次调用重新构造 `SourceSpec`。tushare 的 `extra` 里那个 `FETCHED.glob("*.parquet")` 因此每次求值，同进程内新落盘的文件也能进快照，不存在导入时求值的陈旧问题。
- 说明：`load_builtin()` 幂等，重复调用不抛错。内置的两个 provider 由 Task 3 与 Task 4 各自在模块底部调用 `register`，并在 `providers/__init__.py` 的 `load_builtin()` 里集中导入。

- [x] **Step 1: 写失败测试**

```python
# tests/test_sources.py
"""源注册表与 bronze 位置：加源只改一处，快照按 feeds_warehouse 分流。"""
from __future__ import annotations

import pytest

from etf_rotation.data import providers, sources


class _Fake:
    def __init__(self, name: str = "fake") -> None:
        self.name = name
    volume_unit = "share"

    def fetch_bars(self, tickers, start, end):
        return None

    def fetch_symbols(self, tickers=None):
        return None

    def fetch_calendar(self, start, end):
        return None


def test_register_and_get():
    providers.register(_Fake())
    assert "fake" in providers.available()
    assert providers.get("fake").name == "fake"


def test_register_duplicate_name_raises():
    providers.register(_Fake(name="dup"))
    with pytest.raises(ValueError, match="already registered"):
        providers.register(_Fake(name="dup"))


def test_get_unknown_name_lists_available():
    with pytest.raises(KeyError):
        providers.get("nope")


def test_all_sources_cover_tushare_and_yahoo():
    names = {s.name for s in sources.all_sources()}
    assert names == {"tushare", "yahoo"}


def test_only_tushare_feeds_warehouse():
    """yahoo 只做 bronze 补充，不进 warehouse，也不进数据快照。"""
    feeds = {s.name: s.feeds_warehouse for s in sources.all_sources()}
    assert feeds == {"tushare": True, "yahoo": False}


def test_source_lookup():
    assert sources.source("tushare").name == "tushare"


def test_bronze_files_only_existing_and_sorted(tmp_path, monkeypatch):
    a = tmp_path / "a.parquet"
    b = tmp_path / "b.parquet"
    a.write_bytes(b"x")
    b.write_bytes(b"y")
    spec = sources.SourceSpec(
        name="t", bars=a, symbols=b, calendar=None,
        default_volume_unit="lot", feeds_warehouse=True)
    missing = tmp_path / "missing.parquet"
    spec2 = sources.SourceSpec(
        name="u", bars=missing, symbols=missing, calendar=None,
        default_volume_unit="share", feeds_warehouse=False)
    monkeypatch.setattr(sources, "all_sources", lambda: (spec, spec2))
    assert [p.name for p in sources.bronze_files()] == ["a.parquet", "b.parquet"]


def test_warehouse_inputs_skip_non_feeding_source(tmp_path, monkeypatch):
    """非主表源的文件存在也不进快照输入，否则抓一次 yahoo 就换掉全部历史 run。"""
    ts = tmp_path / "ts.parquet"
    yh = tmp_path / "yh.parquet"
    ts.write_bytes(b"a")
    yh.write_bytes(b"b")
    spec_ts = sources.SourceSpec(
        name="tushare", bars=ts, symbols=ts, calendar=None,
        default_volume_unit="lot", feeds_warehouse=True)
    spec_yh = sources.SourceSpec(
        name="yahoo", bars=yh, symbols=yh, calendar=None,
        default_volume_unit="share", feeds_warehouse=False)
    monkeypatch.setattr(sources, "all_sources", lambda: (spec_ts, spec_yh))
    assert sources.bronze_files() == [ts, yh]
    assert sources.warehouse_inputs() == [ts]


def test_fetched_glob_is_evaluated_per_call(tmp_path, monkeypatch):
    """extra 里的 glob 每次调用都重新求值，同进程新落盘的文件也能进快照。"""
    fetched = tmp_path / "fetched"
    fetched.mkdir()
    monkeypatch.setattr(sources.paths, "FETCHED", fetched)
    before = sources.source("tushare")
    (fetched / "new.parquet").write_bytes(b"z")
    after = sources.source("tushare")
    assert fetched / "new.parquet" not in before.extra
    assert fetched / "new.parquet" in after.extra
```

- [x] **Step 2: 跑测试确认失败**

Run: `.venv\Scripts\python.exe -m pytest tests/test_sources.py -q`
Expected: FAIL，`ImportError: cannot import name 'sources'`

- [x] **Step 3: 实现注册表与 `sources.py`**

`providers/__init__.py` 加模块级 `_REGISTRY: dict[str, Provider]`、`register`、`get`、`available`、`load_builtin`（幂等，内部 import 两个 provider 模块触发各自的注册）。

`sources.py` 从 `paths` 取现有常量，不重复拼路径。`all_sources()` 每次调用重建：

```python
def all_sources() -> tuple[SourceSpec, ...]:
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
```

`bronze_files()` 与 `warehouse_inputs()` 共用内部 `_files(specs)`：按 `spec.bars`、`spec.symbols`、`spec.calendar`（非 None 时）、`spec.extra` 收集，过滤 `exists()`，按 `Path` 去重，按 `as_posix()` 排序。

`paths.py` 加三个常量，写法沿用现有 `_p`：
```python
YAHOO_BARS = _p("ETF_YAHOO_BARS_PARQUET", ROOT / "data/bronze/yahoo/bars_daily.parquet")
YAHOO_SYMBOLS = _p("ETF_YAHOO_SYMBOLS_PARQUET", ROOT / "data/bronze/yahoo/symbols.parquet")
YAHOO_CALENDAR = _p("ETF_YAHOO_CALENDAR_PARQUET", ROOT / "data/bronze/yahoo/trading_calendar.parquet")
```
同步在 `paths.py` 模块 docstring 的覆盖变量清单里加这三个名字。

`data_snapshot_id` 现在仍走旧逻辑，本 Task 不动，Task 5 切换。

- [x] **Step 4: 跑测试确认通过**

Run: `.venv\Scripts\python.exe -m pytest tests/test_sources.py -q`
Expected: 9 passed

- [x] **Step 5: Commit**

```bash
git add src/etf_rotation/data/sources.py src/etf_rotation/data/providers/__init__.py src/etf_rotation/data/paths.py tests/test_sources.py
git commit -m "feat(data): add provider registry and bronze source specs"
```

---

## Task 3: yahoo provider

**Files:**
- Create: `src/etf_rotation/data/providers/yahoo.py`
- Create: `tests/test_provider_yahoo.py`

**Interfaces:**
- Consumes: Task 1 的 `validate_bars`、`SYMBOL_COLUMNS`、`CALENDAR_COLUMNS`。
- Produces: `YahooProvider`，`name = "yahoo"`，`volume_unit = "share"`。模块底部调用 `providers.register(YahooProvider())`。
- Produces: `yahoo._fetch_raw(ticker: str, start: str, end: str) -> pd.DataFrame`，模块级函数，内部调 `yf.Ticker(ticker).history(...)`。测试打桩用这个符号。
- Produces: `yahoo._JITTER = 0.25`、`yahoo.MAX_ATTEMPTS = 4`。
- Produces: `yahoo.YFRateLimitError`，从 `yfinance.exceptions` 重导出。测试用它构造限速。
- Produces: `yahoo.bars_from_raw(ticker: str, raw: pd.DataFrame, volume_unit: str) -> pd.DataFrame`，纯函数，返回契约长表。
- Produces: `yahoo.PREFIX_TO_EXCHANGE: dict[str, str]`，本期为 `{"": "XNYS", ".HK": "XHKG", ".SS": "XSHG", ".SZ": "XSHE", ".L": "XLON", ".T": "XTKS"}`。
- Produces: `yahoo.PREFIX_TO_CALENDAR: dict[str, str]`，本期为 `{"": "US", ".HK": "HK", ".SS": "CN", ".SZ": "CN", ".L": "UK", ".T": "JP"}`。
- Produces: `yahoo.PREFIX_TO_CURRENCY: dict[str, str]`，本期为 `{"": "USD", ".HK": "HKD", ".SS": "CNY", ".SZ": "CNY", ".L": "GBP", ".T": "JPY"}`。
- Produces: `yahoo.classify_ticker(ticker: str) -> tuple[str, str, str]`，返回 `(exchange, calendar, currency)`。后缀不含已知键时抛 `ValueError`（消息含 `unsupported ticker suffix` 与该 ticker）。
- 说明：`fetch_symbols` 返回的 `SYMBOL_COLUMNS` 里 `volume_unit` 固定填 `"share"`。
- 说明：`Ticker.history` 返回**平铺列**（实测 `["Open","High","Low","Close","Adj Close","Volume"]`），不是 `yf.download` 的 MultiIndex。`bars_from_raw` 只处理平铺列，遇到 MultiIndex 时先 `droplevel` 兜底。

- [x] **Step 1: 写失败测试**

```python
# tests/test_provider_yahoo.py
"""yahoo provider：不打网络，只验证形状、换算与重试。"""
from __future__ import annotations

import pandas as pd
import pytest

from etf_rotation.data.providers import base, yahoo


def _raw(close=16.94, adj=15.10, volume=211687554.0, idx=None):
    idx = idx if idx is not None else pd.to_datetime(["2024-01-02", "2024-01-03"])
    return pd.DataFrame({
        "Open": [17.28, 16.72], "High": [17.40, 16.90],
        "Low": [16.90, 16.70], "Close": [close, close],
        "Adj Close": [adj, adj], "Volume": [volume, volume],
    }, index=idx)


def test_classify_ticker_us_hk_cn():
    assert yahoo.classify_ticker("SPY") == ("XNYS", "US", "USD")
    assert yahoo.classify_ticker("2800.HK") == ("XHKG", "HK", "HKD")
    assert yahoo.classify_ticker("513100.SS") == ("XSHG", "CN", "CNY")


def test_classify_ticker_rejects_unknown_suffix():
    with pytest.raises(ValueError, match="unsupported ticker suffix"):
        yahoo.classify_ticker("XYZ.AX")


def test_bars_from_raw_converts_adj_close_ratio_to_factor():
    """adj_factor = Adj Close / Close，复权价由 curate 用同一比例还原。"""
    out = yahoo.bars_from_raw("2800.HK", _raw(), volume_unit="share")
    assert list(out.columns) == list(base.BAR_COLUMNS)
    assert out.loc[0, "adj_factor"] == pytest.approx(15.10 / 16.94)
    assert out.loc[0, "currency"] == "HKD"
    assert out.loc[0, "amount"] == pytest.approx(16.94 * 211687554.0)


def test_bars_from_raw_normalizes_tz_index():
    """Ticker.history 的港股索引带 Asia/Hong_Kong，必须转成 naive 日期。"""
    idx = pd.DatetimeIndex(
        pd.to_datetime(["2024-01-02", "2024-01-03"]).tz_localize("Asia/Hong_Kong"))
    out = yahoo.bars_from_raw("2800.HK", _raw(idx=idx), volume_unit="share")
    assert out["ts"].dt.tz is None
    assert out.loc[0, "ts"] == pd.Timestamp("2024-01-02")


def test_bars_from_raw_fills_missing_adj_close_with_one():
    """Adj Close 全 NaN 的新上市标的：因子兜底 1.0，不许留 NaN。"""
    raw = _raw()
    raw["Adj Close"] = float("nan")
    out = yahoo.bars_from_raw("SPY", raw, volume_unit="share")
    assert list(out["adj_factor"]) == [1.0, 1.0]


def test_bars_from_raw_survives_zero_close():
    """Close 为 0 时 Adj Close / Close 是 inf，必须落回 1.0 并通过校验。"""
    raw = _raw()
    raw["Close"] = 0.0
    raw["Adj Close"] = 0.0
    out = yahoo.bars_from_raw("SPY", raw, volume_unit="share")
    assert list(out["adj_factor"]) == [1.0, 1.0]
    base.validate_bars(out)


def test_fetch_bars_retries_on_rate_limit(monkeypatch):
    calls = {"n": 0}

    def flaky(ticker, start, end):
        calls["n"] += 1
        if calls["n"] < 3:
            raise yahoo.YFRateLimitError()
        return _raw()

    monkeypatch.setattr(yahoo, "_fetch_raw", flaky)
    monkeypatch.setattr(yahoo.time, "sleep", lambda s: None)
    yahoo.YahooProvider().fetch_bars(["SPY"], "2024-01-02", "2024-01-03")
    assert calls["n"] == 3


def test_fetch_bars_retries_on_empty_result_then_gives_up(monkeypatch):
    """history 默认 raise_errors=False，限速也表现为空表，空表必须当可重试探子。"""
    calls = {"n": 0}

    def always_empty(ticker, start, end):
        calls["n"] += 1
        return _raw().iloc[0:0]

    monkeypatch.setattr(yahoo, "_fetch_raw", always_empty)
    monkeypatch.setattr(yahoo.time, "sleep", lambda s: None)
    out = yahoo.YahooProvider().fetch_bars(["SPY"], "2024-01-02", "2024-01-03")
    assert calls["n"] == yahoo.MAX_ATTEMPTS
    assert list(out.columns) == list(base.BAR_COLUMNS)
    assert out.empty


def test_fetch_symbols_falls_back_to_ticker_name(monkeypatch):
    """get_info 失败时返回单键字典，不抛异常，名字要退回 ticker。"""
    monkeypatch.setattr(yahoo, "_get_info", lambda t: {})
    out = yahoo.YahooProvider().fetch_symbols(["SPY"])
    assert list(out.columns) == list(base.SYMBOL_COLUMNS)
    assert out.loc[0, "name"] == "SPY"
    assert out.loc[0, "volume_unit"] == "share"
```

- [x] **Step 2: 跑测试确认失败**

Run: `.venv\Scripts\python.exe -m pytest tests/test_provider_yahoo.py -q`
Expected: FAIL，`ImportError: cannot import name 'yahoo'`

- [x] **Step 3: 实现 `yahoo.py`**

实现要点：

- 模块级 `_fetch_raw(ticker, start, end)` 调 `yf.Ticker(ticker).history(start=..., end=..., auto_adjust=False, actions=False, interval="1d")`。**不用 `yf.download`**，理由见设计决策 9。`auto_adjust=False` 才能拿到同时存在的 `Close` 与 `Adj Close`。
- 模块级 `_get_info(ticker)` 调 `yf.Ticker(ticker).get_info()`。
- 重试判定 `_is_transient(err)`：`err` 是 `YFRateLimitError`，或 `err` 的类名在 `{"Timeout","TimeoutError","ConnectionError","ConnectTimeout","ReadTimeout","ChunkedEncodingError","RemoteDisconnected","RequestsError"}` 中，或 `isinstance(err, OSError)`（curl_cffi 的 `RequestException` 继承 `OSError`，实测它的 MRO 是 `RequestException → CurlError → OSError`）。不要写 `requests.exceptions.RequestException`，实测 curl_cffi 的异常不是它的子类。
- 重试循环：最多 `MAX_ATTEMPTS = 4` 次，等待 `1.5 * 2 ** i + _JITTER` 秒。抖动取模块常量 `_JITTER = 0.25`，不用 `random`，因为测试要能确定地断言调用次数。
- **空表也算可重试**。`history` 默认 `raise_errors=False`，限速与真无数据都表现为空表。重试耗尽后记日志并继续下一个 ticker。
- 单标的失败记日志后继续，全部失败才抛 `RuntimeError`。空输入返回空表但保留 `BAR_COLUMNS`。
- `bars_from_raw(ticker, raw, volume_unit)` 是纯函数，负责：`columns.nlevels > 1` 时 `droplevel`、索引转 naive 日期（`tz_localize(None)`）、列改名、算 `adj_factor = Adj Close / Close`、把非有限或 `<= 0` 的比值落回 `1.0`、填 `currency` / `exchange` / `calendar`、算 `amount = close * volume * (100 if lot else 1)`、按 `ts` 排序、调 `validate_bars`。
- 多标的合并后校验一次，不要每只都校验。
- `fetch_symbols` 用 `_get_info(ticker)` 拿 `shortName`，失败时名字退回 ticker 本身。`listed_on` 由 `firstTradeDateMilliseconds` 换算，缺失为 `NaT`。
- `fetch_calendar` 本期返回空表加 `CALENDAR_COLUMNS`，跨市场日历留到后续计划。

- [x] **Step 4: 跑测试确认通过**

Run: `.venv\Scripts\python.exe -m pytest tests/test_provider_yahoo.py -q`
Expected: 9 passed

- [x] **Step 5: Commit**

```bash
git add src/etf_rotation/data/providers/yahoo.py tests/test_provider_yahoo.py
git commit -m "feat(data): add yahoo provider for HK and US ETFs"
```

---

## Task 4: tushare 迁成 provider

**Files:**
- Create: `src/etf_rotation/data/providers/tushare.py`
- Modify: `src/etf_rotation/data/ingest.py`
- Create: `tests/test_provider_tushare.py`
- Modify: `tests/test_ingest.py:1-20`

**Interfaces:**
- Consumes: Task 1 的 `validate_bars`、`BAR_COLUMNS`、`SYMBOL_COLUMNS`、`CALENDAR_COLUMNS`。
- Produces: `TushareProvider`，`name = "tushare"`，`volume_unit = "lot"`。模块底部调用 `providers.register(TushareProvider())` 时用无 token 的实例，取数方法在缺 token 时抛 `RuntimeError`。
- Produces: `tushare.to_contract(rows: list[pd.DataFrame], symbols: pd.DataFrame, adj_rows: list[pd.DataFrame] | None = None, volume_unit: str = "lot") -> pd.DataFrame`，把多块 `fund_daily` 形态的帧合成契约长表。`symbols` 至少含 `ticker` 列与 `volume_unit` 列（缺列时用入参 `volume_unit` 兜底）。`adj_rows` 缺失时 `adj_factor` 全为 1.0。
- Produces: `tushare.symbols_from_fund_basic(fund_basic: pd.DataFrame) -> pd.DataFrame`，返回 `SYMBOL_COLUMNS`。
- Produces: `tushare.EXCHANGE_BY_SUFFIX: dict[str, str] == {"SH": "XSHG", "SZ": "XSHE", "BJ": "XBSE"}`，未知后缀抛 `ValueError`。
- 行为保持：`ingest.fetch_index_daily` 与 `ingest.fetch_fund_basic` 的签名和返回列不变，`tests/test_ingest.py` 现有断言必须继续通过。
- 说明：`to_contract` 同时服务两条路径。抓数时传 API 返回的多块日帧，`curate` 时传 bronze 读出的单块日帧。两条路径共用同一份转换代码，避免口径分叉。

- [x] **Step 1: 写失败测试**

```python
# tests/test_provider_tushare.py
"""tushare provider：单位是手，因子是累计复权因子，指数接口原样保留。"""
from __future__ import annotations

import pandas as pd
import pytest

from etf_rotation.data.providers import base, tushare


def _day():
    return pd.DataFrame({
        "ts_code": ["513100.SH", "518880.SH"],
        "trade_date": ["20240102", "20240102"],
        "open": [1.0, 2.0], "high": [1.1, 2.1], "low": [0.9, 1.9],
        "close": [1.05, 2.05], "vol": [1000.0, 2000.0],
        "amount": [105000.0, 410000.0],
    })


def _symbols():
    return pd.DataFrame({
        "ticker": ["513100.SH", "518880.SH"],
        "currency": ["CNY", "CNY"],
        "exchange": ["XSHG", "XSHG"],
        "calendar": ["CN", "CN"],
        "volume_unit": ["lot", "lot"],
    })


def test_volume_unit_is_lot():
    assert tushare.TushareProvider().volume_unit == "lot"


def test_to_contract_keeps_volume_in_lots():
    out = tushare.to_contract([_day()], _symbols())
    assert list(out.columns) == list(base.BAR_COLUMNS)
    assert float(out.loc[0, "volume"]) == 1000.0


def test_to_contract_amount_matches_close_times_lot_value():
    """成交量单位是手，1 手 100 股，成交额 = close × 手数 × 100。"""
    out = tushare.to_contract([_day()], _symbols())
    assert float(out.loc[0, "amount"]) == pytest.approx(1.05 * 1000.0 * 100)


def test_to_contract_maps_adj_factor_when_given():
    adj = pd.DataFrame({
        "ts_code": ["513100.SH"], "trade_date": ["20240102"], "adj_factor": [3.14],
    })
    out = tushare.to_contract([_day()], _symbols(), [adj])
    assert float(out.loc[0, "adj_factor"]) == pytest.approx(3.14)
    assert float(out.loc[1, "adj_factor"]) == 1.0


def test_to_contract_accepts_bronze_frames():
    """bronze 读出的单帧（ts 已是 datetime、带 symbol 信息）也必须能转。"""
    bronze = pd.DataFrame({
        "ticker": ["513100.SH", "518880.SH"],
        "ts": pd.to_datetime(["2024-01-02", "2024-01-02"]),
        "open": [1.0, 2.0], "high": [1.1, 2.1], "low": [0.9, 1.9],
        "close": [1.05, 2.05], "volume": [1000.0, 2000.0],
    })
    out = tushare.to_contract([bronze], _symbols())
    assert list(out.columns) == list(base.BAR_COLUMNS)
    assert float(out.loc[0, "amount"]) == pytest.approx(1.05 * 1000.0 * 100)
    base.validate_bars(out)


def test_to_contract_does_not_multiply_by_100_for_share_unit():
    """单位是真值，不是常量：share 单位不得再乘 100。"""
    symbols = _symbols().assign(volume_unit=["share", "share"])
    out = tushare.to_contract([_day()], symbols)
    assert float(out.loc[0, "amount"]) == pytest.approx(1.05 * 1000.0)


def test_symbols_from_fund_basic_maps_columns():
    fb = pd.DataFrame({
        "ts_code": ["513100.SH"], "name": ["纳指ETF"],
        "fund_type": ["股票型"], "list_date": ["20130515"],
    })
    out = tushare.symbols_from_fund_basic(fb)
    assert list(out.columns) == list(base.SYMBOL_COLUMNS)
    assert out.loc[0, "currency"] == "CNY"
    assert out.loc[0, "calendar"] == "CN"
    assert out.loc[0, "exchange"] == "XSHG"
    assert out.loc[0, "volume_unit"] == "lot"


def test_unknown_ticker_suffix_raises():
    fb = pd.DataFrame({
        "ts_code": ["999999.XX"], "name": ["X"], "fund_type": ["股票型"],
        "list_date": ["20200101"],
    })
    with pytest.raises(ValueError, match="unsupported ticker suffix"):
        tushare.symbols_from_fund_basic(fb)
```

- [x] **Step 2: 跑测试确认失败**

Run: `.venv\Scripts\python.exe -m pytest tests/test_provider_tushare.py -q`
Expected: FAIL，`ImportError: cannot import name 'tushare'`

- [x] **Step 3: 实现 `tushare.py` 并让 `ingest.py` 转调**

`tushare.py` 实现 `TushareProvider`，构造签名 `TushareProvider(token: str | None = None)`。`token` 为 None 时在 `fetch_bars` / `fetch_symbols` / `fetch_calendar` 入口调 `config.load_token()`，取不到就抛 `RuntimeError("TUSHARE_TOKEN missing")`。这样模块底部注册一个无 token 实例不会在导入时炸，也守住「token 不落盘」的纪律。

`fetch_bars` 逐交易日调 `pro.fund_daily(trade_date=...)` 与 `pro.fund_adj(trade_date=...)`，节流 `time.sleep(0.12)`（沿用现有节奏），重试沿用 `scripts/fetch_etf_bars.py` 的 `_retry` 风格，抽到模块级 `_retry`。

`to_contract` 的输入兼容两种形态。API 形态有 `ts_code` / `trade_date` / `vol`，bronze 形态有 `ticker` / `ts` / `volume`。实现时按列名探测，不要按调用方区分：

```python
def _normalize(frame: pd.DataFrame, symbols: pd.DataFrame) -> pd.DataFrame:
    m = frame.copy()
    if "ts_code" in m.columns and "ticker" not in m.columns:
        m = m.rename(columns={"ts_code": "ticker"})
    if "trade_date" in m.columns and "ts" not in m.columns:
        m["ts"] = pd.to_datetime(m["trade_date"], format="%Y%m%d")
    if "vol" in m.columns and "volume" not in m.columns:
        m = m.rename(columns={"vol": "volume"})
    ...
```

`amount` 一律按 `close * volume * (100 if volume_unit == lot else 1)` 现算，丢弃源里的 `amount` 列。理由：tushare 的 `amount` 单位是千元，与契约的元不同，直接用会让流动性门槛错一笔。

`ingest.py` 保留两个公开函数但改为转调 provider 的低层方法，避免两处各写一份请求逻辑。`fetch_index_daily` 的返回列 `["ts_code", "ts", "close"]` 与重试次数 3 次、`sleep 1.5` 完全不变。

- [x] **Step 4: 跑两个测试文件确认通过**

Run: `.venv\Scripts\python.exe -m pytest tests/test_provider_tushare.py tests/test_ingest.py -q`
Expected: 9 passed（其中 `test_ingest.py` 的 1 个用例必须仍然通过）

- [x] **Step 5: Commit**

```bash
git add src/etf_rotation/data/providers/tushare.py src/etf_rotation/data/ingest.py tests/test_provider_tushare.py tests/test_ingest.py
git commit -m "refactor(data): move tushare fetch into provider, keep ingest API"
```

---

## Task 5: 快照按 feeds_warehouse 枚举

**Files:**
- Modify: `src/etf_rotation/data/snapshot.py:171-185`
- Modify: `tests/test_snapshot_ledger.py`
- Create: `tests/test_snapshot_multisource.py`

**Interfaces:**
- Consumes: Task 2 的 `sources.warehouse_inputs()`。
- 行为变化：`snapshot.data_snapshot_id()` 改用 `sources.warehouse_inputs()`。**tushare 数据不变时必须返回与改动前相同的 id**，这是本 Task 的硬性验收条件。
- 行为不变：yahoo 文件存在与否都不影响 `data_snapshot_id`，因为它的 `feeds_warehouse = False`。

- [x] **Step 1: 写失败测试**

```python
# tests/test_snapshot_multisource.py
"""快照身份：只枚举进 warehouse 的源，补充源不换 run 身份。"""
from __future__ import annotations

from pathlib import Path

from etf_rotation.data import snapshot, sources


def _spec(tmp_path: Path, name: str, files: dict[str, bytes],
          feeds: bool) -> sources.SourceSpec:
    made = {k: tmp_path / f"{name}-{k}.parquet" for k in files}
    for k, body in files.items():
        made[k].write_bytes(body)
    return sources.SourceSpec(
        name=name, bars=made["bars"], symbols=made["symbols"], calendar=None,
        default_volume_unit="share", feeds_warehouse=feeds)


def test_non_feeding_yahoo_file_keeps_snapshot_id(tmp_path, monkeypatch):
    """抓一次 yahoo 不许换掉所有历史 run 的身份。"""
    ts = _spec(tmp_path, "tushare", {"bars": b"a", "symbols": b"b"}, feeds=True)
    yh = _spec(tmp_path, "yahoo", {"bars": b"c", "symbols": b"d"}, feeds=False)
    monkeypatch.setattr(sources, "all_sources", lambda: (ts,))
    without_yahoo = snapshot.data_snapshot_id()
    monkeypatch.setattr(sources, "all_sources", lambda: (ts, yh))
    assert snapshot.data_snapshot_id() == without_yahoo


def test_feeding_source_file_changes_snapshot_id(tmp_path, monkeypatch):
    """进主表的新源必须进快照，否则换数据不换 id。"""
    ts = _spec(tmp_path, "tushare", {"bars": b"a", "symbols": b"b"}, feeds=True)
    third = _spec(tmp_path, "third", {"bars": b"z", "symbols": b"y"}, feeds=True)
    monkeypatch.setattr(sources, "all_sources", lambda: (ts,))
    before = snapshot.data_snapshot_id()
    monkeypatch.setattr(sources, "all_sources", lambda: (ts, third))
    assert snapshot.data_snapshot_id() != before


def test_third_source_needs_no_snapshot_edit(tmp_path, monkeypatch):
    """加第三个进主表的源不需要改 snapshot.py，文件进 warehouse_inputs 就进快照。"""
    ts = _spec(tmp_path, "tushare", {"bars": b"a", "symbols": b"b"}, feeds=True)
    third = _spec(tmp_path, "third", {"bars": b"q", "symbols": b"w"}, feeds=True)
    monkeypatch.setattr(sources, "all_sources", lambda: (ts,))
    before = set(snapshot._snapshot_inputs())
    monkeypatch.setattr(sources, "all_sources", lambda: (ts, third))
    after = set(snapshot._snapshot_inputs())
    # 只断言增量，不断言总数：MANIFEST 是否存在取决于本机跑没跑过 curate
    assert after - before == {third.bars, third.symbols}
```

- [x] **Step 2: 跑测试确认失败**

Run: `.venv\Scripts\python.exe -m pytest tests/test_snapshot_multisource.py -q`
Expected: FAIL。现状 `data_snapshot_id` 读的是写死的 `paths` 列表，monkeypatch `sources.all_sources` 不起作用，三个用例都失败。先记录实际报错再改代码。

- [x] **Step 3: 改 `snapshot.py`**

只改 `data_snapshot_id` 所在的这一块，加一个可测试的中间函数：

```python
def _snapshot_inputs() -> list[Path]:
    """快照覆盖的输入文件：进 warehouse 的源的 bronze 文件，加上 manifest。"""
    files = sources.warehouse_inputs()
    if MANIFEST.exists():
        files.append(MANIFEST)
    return files


def data_snapshot_id() -> str:
    return hash_files(_snapshot_inputs())
```

删掉原来手写的 `paths.BARS / ADJ / SYMBOLS / IDX` 列表与 `FETCHED.glob("*.parquet")`，这两段已由 Task 2 的 `sources.all_sources()` 承载。`snapshot.py` 顶部加 `from etf_rotation.data import sources`。

注意导入方向：`sources` 导入 `paths`，`snapshot` 导入 `sources` 与 `paths`，不要反向导入，否则循环。

- [x] **Step 4: 跑测试并核对 tushare id 未变**

Run: `.venv\Scripts\python.exe -m pytest tests/test_snapshot_multisource.py tests/test_snapshot_ledger.py -q`
Expected: 全部 passed

Run: `.venv\Scripts\python.exe -c "from etf_rotation.data import snapshot; print(snapshot.data_snapshot_id())"`
Expected: 输出 `cbcc8bf8953b`（这是 `reports/front-design/DESIGN.md` 记录的当前快照 id，审阅时已实测一致）。输出不同说明文件枚举口径变了，必须停下来对齐，不许继续。

- [x] **Step 5: Commit**

```bash
git add src/etf_rotation/data/snapshot.py tests/test_snapshot_multisource.py tests/test_snapshot_ledger.py
git commit -m "feat(data): derive snapshot id from warehouse-feeding sources"
```

---

## Task 6: curate 多源适配与真值字段

**Files:**
- Modify: `src/etf_rotation/data/curate.py`
- Modify: `scripts/curate_data.py`
- Create: `tests/test_curate_multisource.py`
- Modify: `tests/test_curate.py`

**Interfaces:**
- Consumes: Task 1 的 `BAR_COLUMNS`、Task 2 的 `sources.all_sources()` 与 `SourceSpec`、Task 4 的 `tushare.to_contract`。
- Produces: `curate.amount_from_volume(volume: pd.Series, close: pd.Series, volume_unit: str) -> pd.Series`，`lot` 乘 100，`share` 乘 1，未知单位抛 `ValueError`（消息含 `volume_unit`）。
- Produces: `curate.merge_sources(frames: list[pd.DataFrame]) -> pd.DataFrame`，按 `ticker` + `ts` 纵向合并，同名 `(ticker, ts)` 冲突抛 `ValueError`（消息含 `conflict`）并列出冲突行数。
- Produces: `curate.assign_symbol_ids(bars: pd.DataFrame, symbols: pd.DataFrame, existing: pd.DataFrame | None = None) -> tuple[pd.DataFrame, pd.DataFrame]`，返回 `(带 symbol_id 的 bars, 带 symbol_id 的 symbol 表)`。
  - `existing` 为 None：按 ticker 字典序从 1 连续编号（bootstrap 路径，与现有仓库一致）。
  - `existing` 非 None：沿用 `existing` 里的 `ticker → symbol_id` 映射，新 ticker 从 `max(symbol_id) + 1` 起按 ticker 字典序追加。
- Produces: `curate.calendar_for_exchange(exchange: str) -> str`，映射 `XSHG/XSHE/XBSE → CN`、`XHKG → HK`、`XNYS/XNAS/ARCX → US`，未知交易所抛 `ValueError`（消息含 `exchange`）。
- Produces: `curate.build_calendar_from_bars(bars: pd.DataFrame, calendar_code: str, source: str) -> pd.DataFrame`。替换现有 `build_trading_calendar` 的主体，后者保留为薄封装。
- Produces: `curate.load_contract(spec, volume_unit: str | None = None) -> pd.DataFrame`，按 `spec.name` 读 bronze 并转契约，未知源名抛 `ValueError`（消息含 `unsupported source`）。本期只注册 `"tushare"`。
- 行为要求：`curate` 写库时把 `currency` / `exchange` / `calendar` 从标的映射取真值，不再写字面 `"CNY"` / `"CN"`。`symbols` 表新增 `volume_unit` 列。
- 行为要求：`trading_calendar` 的 `exchange` 仍写 `"SSE"` 一份。多市场日历会让 `trading_days` 返回重复日期，必须有独立一期先改过滤条件。
- 行为要求：`symbol_id` 必须与改动前完全一致，否则 `symbols` 指纹变，`data_snapshot_id` 变。

- [x] **Step 1: 写失败测试**

```python
# tests/test_curate_multisource.py
"""多源 curate：单位换算、字段取真值、主键就地保留。"""
from __future__ import annotations

import pandas as pd
import pytest

from etf_rotation.data import curate, sources


def _bars(ticker, currency, exchange, calendar, volume, close, volume_unit="lot"):
    mult = 100 if volume_unit == "lot" else 1
    return pd.DataFrame({
        "ticker": [ticker] * 2,
        "ts": pd.to_datetime(["2024-01-02", "2024-01-03"]),
        "open": [close, close], "high": [close, close], "low": [close, close],
        "close": [close, close], "volume": [volume, volume],
        "amount": [close * volume * mult] * 2,
        "adj_factor": [1.0, 1.0],
        "currency": [currency] * 2, "exchange": [exchange] * 2,
        "calendar": [calendar] * 2,
    })


def test_amount_lot_multiplies_by_100():
    v = pd.Series([1000.0])
    c = pd.Series([1.05])
    assert float(curate.amount_from_volume(v, c, "lot").iloc[0]) == 1.05 * 1000.0 * 100


def test_amount_share_does_not_multiply():
    v = pd.Series([1000.0])
    c = pd.Series([16.94])
    assert float(curate.amount_from_volume(v, c, "share").iloc[0]) == 16.94 * 1000.0


def test_amount_unknown_unit_raises():
    with pytest.raises(ValueError, match="volume_unit"):
        curate.amount_from_volume(pd.Series([1.0]), pd.Series([1.0]), "ton")


def test_merge_sources_stacks_two_markets():
    cn = _bars("513100.SH", "CNY", "XSHG", "CN", 1000.0, 1.05)
    hk = _bars("2800.HK", "HKD", "XHKG", "HK", 1000.0, 16.94, "share")
    out = curate.merge_sources([cn, hk])
    assert len(out) == 4
    assert set(out["currency"]) == {"CNY", "HKD"}


def test_merge_sources_rejects_conflict():
    cn = _bars("513100.SH", "CNY", "XSHG", "CN", 1000.0, 1.05)
    with pytest.raises(ValueError, match="conflict"):
        curate.merge_sources([cn, cn.copy()])


def test_assign_symbol_ids_bootstrap_is_dense_and_sorted():
    bars = pd.concat([
        _bars("2800.HK", "HKD", "XHKG", "HK", 1.0, 16.94, "share"),
        _bars("513100.SH", "CNY", "XSHG", "CN", 1.0, 1.05),
    ], ignore_index=True)
    symbols = pd.DataFrame({
        "ticker": ["513100.SH", "2800.HK"],
        "currency": ["CNY", "HKD"], "exchange": ["XSHG", "XHKG"],
        "calendar": ["CN", "HK"], "volume_unit": ["lot", "share"],
    })
    b1, s1 = curate.assign_symbol_ids(bars, symbols)
    b2, s2 = curate.assign_symbol_ids(bars.iloc[::-1].reset_index(drop=True), symbols)
    assert list(s1["symbol_id"]) == list(s2["symbol_id"])
    assert sorted(s1["symbol_id"]) == [1, 2]
    assert set(b1["symbol_id"]) == {1, 2}


def test_assign_symbol_ids_preserves_existing_ids():
    """已有标的不换号：新增 ticker 排在字典序最前也不许重排。"""
    bars = pd.concat([
        _bars("513100.SH", "CNY", "XSHG", "CN", 1.0, 1.05),
        _bars("518880.SH", "CNY", "XSHG", "CN", 1.0, 2.05),
    ], ignore_index=True)
    symbols = pd.DataFrame({
        "ticker": ["518880.SH", "513100.SH"],
        "currency": ["CNY", "CNY"], "exchange": ["XSHG", "XSHG"],
        "calendar": ["CN", "CN"], "volume_unit": ["lot", "lot"],
    })
    existing = pd.DataFrame({"symbol_id": [7, 9], "ticker": ["513100.SH", "518880.SH"]})
    _, s = curate.assign_symbol_ids(bars, symbols, existing)
    got = dict(zip(s["ticker"], s["symbol_id"]))
    assert got == {"513100.SH": 7, "518880.SH": 9}


def test_assign_symbol_ids_appends_new_tickers_after_max():
    bars = pd.concat([
        _bars("2800.HK", "HKD", "XHKG", "HK", 1.0, 16.94, "share"),
        _bars("513100.SH", "CNY", "XSHG", "CN", 1.0, 1.05),
    ], ignore_index=True)
    symbols = pd.DataFrame({
        "ticker": ["513100.SH", "2800.HK"],
        "currency": ["CNY", "HKD"], "exchange": ["XSHG", "XHKG"],
        "calendar": ["CN", "HK"], "volume_unit": ["lot", "share"],
    })
    existing = pd.DataFrame({"symbol_id": [7], "ticker": ["513100.SH"]})
    _, s = curate.assign_symbol_ids(bars, symbols, existing)
    got = dict(zip(s["ticker"], s["symbol_id"]))
    assert got == {"513100.SH": 7, "2800.HK": 8}


def test_calendar_for_exchange_maps_cn_and_rejects_unknown():
    assert curate.calendar_for_exchange("XSHG") == "CN"
    assert curate.calendar_for_exchange("XSHE") == "CN"
    assert curate.calendar_for_exchange("XHKG") == "HK"
    with pytest.raises(ValueError, match="exchange"):
        curate.calendar_for_exchange("XMOON")


def test_load_contract_rejects_unknown_source():
    spec = sources.SourceSpec(
        name="martian", bars=None, symbols=None, calendar=None,
        default_volume_unit="share", feeds_warehouse=True)
    with pytest.raises(ValueError, match="unsupported source"):
        curate.load_contract(spec)


def test_build_trading_calendar_still_returns_sse_single_calendar():
    bars = pd.DataFrame({"ts": pd.to_datetime(["2024-01-02", "2024-01-02", "2024-01-03"])})
    cal = curate.build_trading_calendar(bars)
    assert list(cal["ts"]) == [pd.Timestamp("2024-01-02"), pd.Timestamp("2024-01-03")]
    assert set(cal["exchange"]) == {"SSE"}
    assert cal["ts"].is_unique
```

- [x] **Step 2: 跑测试确认失败**

Run: `.venv\Scripts\python.exe -m pytest tests/test_curate_multisource.py -q`
Expected: FAIL，`AttributeError: module 'etf_rotation.data.curate' has no attribute 'amount_from_volume'`

- [x] **Step 3: 实现 curate 新函数并改 `scripts/curate_data.py`**

`curate.py` 新增 `amount_from_volume`、`merge_sources`、`assign_symbol_ids`、`calendar_for_exchange`、`build_calendar_from_bars`、`load_contract`。`validate_ohlcv`、`adjusted_close` 不改。`build_trading_calendar` 保留并转调 `build_calendar_from_bars(bars, "CN", "tushare")`，`exchange` 写 `"SSE"`，让 `test_curate.py` 继续通过且 `trading_calendar` 内容不变。

`load_contract` 用模块级分发表，本期只有一项：

```python
_CONTRACT_LOADERS = {"tushare": _load_tushare_contract}
```

`_load_tushare_contract(spec)` 做三件事。读 `spec.bars`、`spec.symbols`、`spec.extra[0]`（复权表）三个 parquet。把 bronze 的 `symbol_id` 还原成 `ticker`。调 `tushare.to_contract([bars], symbols)`。

注意 bronze `symbols.parquet` 的 `calendar` 列是脏的（实测 2861 行全是 `XSHG`）。适配时不要用它，用 `curate.calendar_for_exchange(exchange)` 现推。`exchange` 从 ticker 后缀推（`tushare.EXCHANGE_BY_SUFFIX`），bronze 的 `exchange` 列只作兜底。

`scripts/curate_data.py` 的新流程：

1. 调 `providers.load_builtin()`。遍历 `sources.all_sources()`，只处理 `feeds_warehouse=True` 的源（本期只有 tushare）。`bars` 文件缺失直接报错退出，`symbols` 或复权文件缺失也要报错，因为主源不能半套。
2. 每个源调 `curate.load_contract(spec)` 得到契约长表，`curate.merge_sources` 合并。
3. 读 warehouse 现有的 `symbols` 表作为 `existing`，调 `curate.assign_symbol_ids(merged, symbols, existing)`。库里没有 `symbols` 表时传 `None`。
4. 按 `symbol.ticker` 的 `volume_unit` 调 `curate.amount_from_volume` 重算 `amount`，覆盖契约里的值。tushare 的 `volume_unit` 是 `lot`，算出来与现在的 `close * volume * 100` 一致。
5. `bars_out` 与 `close_out` 的 `currency` 从标的映射 join，不再写字面量。`source` 列记 provider 名。
6. `symbols` 表新增 `volume_unit` 列。写库前执行 `ALTER TABLE symbols ADD COLUMN IF NOT EXISTS volume_unit VARCHAR`（已实测 duckdb 1.5.6 支持该语法）。`INSERT OR REPLACE` 改写成显式列清单，不要用 `SELECT *`。
7. `trading_calendar` 仍按 `curate.build_calendar_from_bars(bars, "CN", "tushare")` 生成，`exchange = "SSE"`。
8. `snapshot.write_warehouse_manifest` 保持不变。

旧 bronze 没有 `volume_unit` 列，用 `spec.default_volume_unit` 补齐。

- [x] **Step 4: 跑测试确认通过**

Run: `.venv\Scripts\python.exe -m pytest tests/test_curate_multisource.py tests/test_curate.py tests/test_snapshot_ledger.py -q`
Expected: 全部 passed

- [x] **Step 5: 重建 warehouse 并核对身份未变**

Run: `.venv\Scripts\python.exe scripts\curate_data.py`
Expected: 打印 `curated <行数> bars`，行数与改前一致（审阅时实测 2724037 行、2639 个标的）

Run: `.venv\Scripts\python.exe -c "from etf_rotation.data import snapshot; print(snapshot.data_snapshot_id())"`
Expected: 仍为 `cbcc8bf8953b`。变了说明 `symbol_id` 或 `adjusted` 数值动了，必须回查。

- [x] **Step 6: Commit**

```bash
git add src/etf_rotation/data/curate.py scripts/curate_data.py tests/test_curate_multisource.py tests/test_curate.py
git commit -m "feat(data): curate warehouse sources with real currency and volume units"
```

---

## Task 7: yahoo 抓数脚本

**Files:**
- Create: `scripts/fetch_yahoo.py`
- Create: `tests/test_fetch_yahoo.py`

**Interfaces:**
- Consumes: Task 1 的 `BAR_COLUMNS`、`SYMBOL_COLUMNS`、Task 3 的 `YahooProvider`。
- Produces: `scripts.fetch_yahoo.main(argv)` 接受位置参数 `START END` 与选项 `--tickers FILE`、`--out DIR`。
- Produces: `fetch_yahoo.DEFAULT_TICKERS: tuple[str, ...]`，本期为 `("SPY", "QQQ", "IWM", "TLT", "GLD", "2800.HK", "2828.HK", "3033.HK")`。
- Produces: `fetch_yahoo._provider()`，返回 `YahooProvider()`。测试 monkeypatch 这个符号，所以它必须是模块级名字。
- Produces: 落盘 `bars_daily.parquet`、`symbols.parquet`。`--out` 给定时落在该目录，未给定时落在 `paths.YAHOO_BARS.parent` 与 `paths.YAHOO_SYMBOLS.parent`。
- 行为要求：只写 bronze，**不调 curate，不写 warehouse**。yahoo 目前是补充源，`feeds_warehouse = False`。
- 行为要求：不支持增量追加。每次全量覆盖写 `bars_daily.parquet`，因为追加会让同一 ticker 出现重复 `(ticker, ts)`，`validate_bars` 会拒绝。

- [x] **Step 1: 写失败测试**

```python
# tests/test_fetch_yahoo.py
"""抓数脚本：不联网，验证落盘列、覆盖写与失败汇总。"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pandas as pd

from etf_rotation.data.providers import base


def _load_script():
    path = Path(__file__).resolve().parents[1] / "scripts" / "fetch_yahoo.py"
    spec = importlib.util.spec_from_file_location("fetch_yahoo", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _Stub:
    name = "yahoo"
    volume_unit = "share"

    def __init__(self, rows: int = 1, fail: bool = False) -> None:
        self.rows = rows
        self.fail = fail

    def fetch_bars(self, tickers, start, end):
        idx = list(range(self.rows))
        out = pd.DataFrame({
            "ticker": ["SPY"] * self.rows,
            "ts": pd.to_datetime(["2024-01-02"] * self.rows),
            "open": [1.0] * self.rows, "high": [1.0] * self.rows,
            "low": [1.0] * self.rows, "close": [1.0] * self.rows,
            "volume": [1.0] * self.rows, "amount": [1.0] * self.rows,
            "adj_factor": [1.0] * self.rows,
            "currency": ["USD"] * self.rows, "exchange": ["XNYS"] * self.rows,
            "calendar": ["US"] * self.rows,
        })
        # 模拟重复行：validate_bars 会拒绝
        if self.fail:
            return pd.concat([out, out], ignore_index=True)
        return out.drop(index=idx[1:])

    def fetch_symbols(self, tickers=None):
        return pd.DataFrame({
            "ticker": ["SPY"], "name": ["SPDR S&P 500"],
            "currency": ["USD"], "exchange": ["XNYS"], "calendar": ["US"],
            "listed_on": pd.to_datetime(["1993-01-22"]),
            "volume_unit": ["share"],
        })


def test_writes_contract_columns(tmp_path, monkeypatch):
    mod = _load_script()
    monkeypatch.setattr(mod, "_provider", lambda: _Stub())
    mod.main(["2024-01-02", "2024-01-03", "--out", str(tmp_path)])
    bars = pd.read_parquet(tmp_path / "bars_daily.parquet")
    syms = pd.read_parquet(tmp_path / "symbols.parquet")
    assert list(bars.columns) == list(base.BAR_COLUMNS)
    assert list(syms.columns) == list(base.SYMBOL_COLUMNS)
    assert set(bars["calendar"]) == {"US"}


def test_rerun_overwrites_instead_of_appending(tmp_path, monkeypatch):
    mod = _load_script()
    monkeypatch.setattr(mod, "_provider", lambda: _Stub())
    mod.main(["2024-01-02", "2024-01-03", "--out", str(tmp_path)])
    mod.main(["2024-01-02", "2024-01-03", "--out", str(tmp_path)])
    bars = pd.read_parquet(tmp_path / "bars_daily.parquet")
    assert len(bars) == 1


def test_duplicate_rows_exit_nonzero(tmp_path, monkeypatch):
    """重复 (ticker, ts) 必须硬失败，不能写进 bronze。"""
    mod = _load_script()
    monkeypatch.setattr(mod, "_provider", lambda: _Stub(fail=True))
    code = mod.main(["2024-01-02", "2024-01-03", "--out", str(tmp_path)])
    assert code == 1
```

- [x] **Step 2: 跑测试确认失败**

Run: `.venv\Scripts\python.exe -m pytest tests/test_fetch_yahoo.py -q`
Expected: FAIL，`FileNotFoundError`，脚本不存在

- [x] **Step 3: 实现脚本**

要点：

- 不读 `.env`，yahoo 不需要 token。
- `main(argv) -> int`。返回 0 表示至少一只成功，1 表示全部失败或校验失败。`__main__` 里 `raise SystemExit(main())`。
- 逐 ticker 抓取，失败只打印并继续，最后汇总失败清单。全部失败退出码 1。
- 合并落盘前调 `base.validate_bars`。校验失败打印完整问题并返回 1，不写任何文件。
- 落盘用同目录临时文件加 `os.replace` 原子替换，避免中断留半截文件。
- 抓完打印行数、日期范围、每个 ticker 的缺失率。
- `--out` 缺省时用 `paths.YAHOO_BARS.parent`。设了 `--out` 就完全以它为准，两条路径都从它拼出来。

- [x] **Step 4: 跑测试确认通过**

Run: `.venv\Scripts\python.exe -m pytest tests/test_fetch_yahoo.py -q`
Expected: 3 passed

- [x] **Step 5: 真跑一次并核对快照未变**

Run: `.venv\Scripts\python.exe scripts\fetch_yahoo.py 2015-01-01 2026-07-31`
Expected: 至少 `2800.HK` 与 `SPY` 各 2000 行以上

Run: `.venv\Scripts\python.exe -c "from etf_rotation.data import snapshot; print(snapshot.data_snapshot_id())"`
Expected: 仍为 `cbcc8bf8953b`。yahoo 的 `feeds_warehouse = False`，抓数不换 run 身份。

- [x] **Step 6: Commit**

```bash
git add scripts/fetch_yahoo.py tests/test_fetch_yahoo.py
git commit -m "feat(scripts): add yahoo fetch script with atomic parquet writes"
```

---

## Task 8: 双源口径对照脚本

**Files:**
- Create: `scripts/crosscheck_sources.py`
- Create: `tests/test_crosscheck_sources.py`
- Modify: `.gitignore:20-60`

**Interfaces:**
- Consumes: `pipeline.load_prices()` 的 `close` 面板、Task 7 的 yahoo bronze 文件。
- Produces: `crosscheck_sources.compare(ts_close: pd.Series, yh_close: pd.Series) -> dict`，返回 `{"rows": int, "overlap_days": int, "corr_daily_ret": float, "ann_ret_diff": float, "max_abs_ret_diff": float, "max_abs_ret_diff_date": str}`。`ann_ret_diff` 定义固定为 `ann_ret(ts) - ann_ret(yh)`，正值表示 tushare 那边收益更高。
- Produces: `crosscheck_sources.TICKER_PAIRS: dict[str, str]`，把 tushare ticker 映射到 yahoo ticker。本期为 `{"513100.SH": "513100.SS", "518880.SH": "518880.SS"}`。
- Produces: `crosscheck_sources.load_yahoo_close(ticker: str, bars_path: Path) -> pd.Series`，从 yahoo bronze 里取原始 `close`（不是复权价），与 `pipeline.load_prices` 的后复权口径只比日收益。
- 产物写到 `reports/source_crosscheck.json`，只出报告，不回写 warehouse，不参与回测。实现时在 `.gitignore` 的「Generated reports & artifacts」段落加一行 `reports/source_crosscheck.json`，与其他派生 json 同处理。

- [x] **Step 1: 写失败测试**

```python
# tests/test_crosscheck_sources.py
"""双源对照：只比对日收益，价格水平不同不算差异。"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pandas as pd
import pytest


def _load_script():
    path = Path(__file__).resolve().parents[1] / "scripts" / "crosscheck_sources.py"
    spec = importlib.util.spec_from_file_location("crosscheck_sources", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_identical_series_has_zero_diff():
    mod = _load_script()
    idx = pd.to_datetime(["2024-01-02", "2024-01-03", "2024-01-04", "2024-01-05"])
    s = pd.Series([1.0, 1.1, 1.05, 1.2], index=idx)
    out = mod.compare(s, s)
    assert out["overlap_days"] == 4
    assert out["max_abs_ret_diff"] == 0.0
    assert out["corr_daily_ret"] == pytest.approx(1.0)


def test_level_offset_does_not_create_diff():
    """两源价格水平不同（不同起点或复权锚），日收益必须一致。"""
    mod = _load_script()
    idx = pd.to_datetime(["2024-01-02", "2024-01-03", "2024-01-04", "2024-01-05"])
    a = pd.Series([1.0, 1.1, 1.05, 1.2], index=idx)
    out = mod.compare(a, a * 10.0)
    assert out["max_abs_ret_diff"] < 1e-12


def test_missing_days_are_dropped_not_filled():
    mod = _load_script()
    a = pd.Series([1.0, 1.1, 1.21],
                  index=pd.to_datetime(["2024-01-02", "2024-01-03", "2024-01-04"]))
    b = pd.Series([1.0, 1.21], index=pd.to_datetime(["2024-01-02", "2024-01-04"]))
    out = mod.compare(a, b)
    assert out["overlap_days"] == 2


def test_reports_worst_day_and_annualized_gap():
    """单日收益差最大的一天要能定位到具体日期，年化差按 ts − yh 定符号。"""
    mod = _load_script()
    idx = pd.to_datetime(["2024-01-02", "2024-01-03", "2024-01-04"])
    a = pd.Series([1.0, 1.1, 1.1], index=idx)
    b = pd.Series([1.0, 1.1, 1.32], index=idx)
    out = mod.compare(a, b)
    assert out["max_abs_ret_diff_date"] == "2024-01-04"
    assert out["max_abs_ret_diff"] == pytest.approx(abs(1.32 / 1.1 - 1.0))
    assert out["ann_ret_diff"] < 0


def test_load_yahoo_close_reads_bronze_contract(tmp_path):
    mod = _load_script()
    path = tmp_path / "bars.parquet"
    pd.DataFrame({
        "ticker": ["513100.SS", "513100.SS"],
        "ts": pd.to_datetime(["2024-01-02", "2024-01-03"]),
        "close": [1.0, 1.1],
    }).to_parquet(path, index=False)
    s = mod.load_yahoo_close("513100.SS", path)
    assert list(s.dt.date.astype(str)) == ["2024-01-02", "2024-01-03"]
    assert float(s.iloc[-1]) == pytest.approx(1.1)
```

- [x] **Step 2: 跑测试确认失败**

Run: `.venv\Scripts\python.exe -m pytest tests/test_crosscheck_sources.py -q`
Expected: FAIL，脚本不存在

- [x] **Step 3: 实现脚本**

要点：

- 先取两源的公共交易日，`reindex` 后 `pct_change`，不做前向填充。缺日直接丢，因为填充会伪造零收益压低差异。
- 写 JSON 前用 `json.dumps(..., allow_nan=False)`，NaN 转 `None`。
- 输出字段加上 `"note"` 说明「只比日收益，不比价格水平，价格水平差异来自复权锚点不同」。
- 脚本在 yahoo bronze 缺失时打印提示并退出 0，不报错。
- 逐对比较时任一序列为空只跳过该对并记录，不中断整轮。

- [x] **Step 4: 跑测试确认通过**

Run: `.venv\Scripts\python.exe -m pytest tests/test_crosscheck_sources.py -q`
Expected: 5 passed

- [x] **Step 5: Commit**

```bash
git add scripts/crosscheck_sources.py tests/test_crosscheck_sources.py .gitignore
git commit -m "feat(scripts): add cross-source daily return comparison"
```

---

## Task 9: 文档回填与全量验收

**Files:**
- Create: `docs/数据源接入.md`
- Modify: `docs/assumptions.md`
- Modify: `README.md:18-26`
- Modify: `CHANGELOG.md`
- Modify: `.env.example`
- Modify: `pyproject.toml:9-14`

**Interfaces:**
- Consumes: Task 1 到 8 的全部产出。
- Produces: 一份给后来者看的接入指南，说明加第三个源要改哪五个位置。
- 说明：本 Task **不改 `AGENTS.md`**。工作区指令文件由维护者在合并后单独确认，实现者不动它。

- [x] **Step 1: 更新依赖与示例环境变量**

`pyproject.toml` 的 `dependencies` 加 `"yfinance>=1.7"`。

`.env.example` 加三行注释说明 yahoo 不需要 token，但可用 `ETF_YAHOO_BARS_PARQUET` / `ETF_YAHOO_SYMBOLS_PARQUET` / `ETF_YAHOO_CALENDAR_PARQUET` 覆盖落盘路径。不写任何真实路径。

注意：工作区里 `.env.example` 与 `requirements.txt` 已有未提交改动（AmazingData 相关）。开工前先让维护者处理，不要顺手带进本计划的 commit。

- [x] **Step 2: 写 `docs/数据源接入.md`**

按 zh-plain 写。必须覆盖：

- 现有两个源、各自覆盖的市场、各自单位口径、**各自是否进 warehouse**。
- bar 长表 12 列契约，以及 `adj_factor` 的比例语义。
- `volume_unit` 的取值与 `amount` 换算公式。
- 加新源的五个改动点：新建 `providers/<name>.py`、在 `sources.all_sources()` 加一项并显式声明 `feeds_warehouse`、在 `providers/__init__.py` 的 `load_builtin()` 注册、在 `curate.load_contract` 的分发表加一项、在 `curate_data.py` 确认单位映射与交易所口径。
- **重点写清「进 warehouse 的代价」**：`pipeline.load_prices` 用 `pivot` 把全部 ticker 透成列，日期取并集。混入不同市场的交易日会稀释 `rolling(20).mean()` 的有效窗口。本期实测把 `avg20` 的 NaN 率从 63.25% 抬到 84.54%，流动性门槛少通过 323,859 个 A 股格子。所以新源默认 `feeds_warehouse = False`。
- **写清现有数据流**（照抄本文件「现有数据流」一节的表格），说明回测读 warehouse 不读 bronze，以及 `warehouse` 缺失时没有兜底。
- yahoo 的限速事实：`YfConfig.network.retries` 默认 0，429 不自动重试，`yf.download` 会吞掉 `YFRateLimitError`，所以 provider 走 `Ticker.history` 并自己退避。
- 一条命令的例子：`scripts/fetch_yahoo.py` 与 `scripts/crosscheck_sources.py`。

- [x] **Step 3: 回填假设账本与 README**

`docs/assumptions.md` 加 H11 一行：数据源单一性。代码位置写 `data/sources.py`，当前值写「tushare 主源（进 warehouse）+ yahoo 港美补充（仅 bronze）」，敏感性候选写「yahoo 全替代」，网格化写「❌ 结构」。同时改 H9 的说明，加一句「yahoo 的 `Adj Close / Close` 可用作复权口径对照，见 `scripts/crosscheck_sources.py`」。

`README.md` 的「数据」一节加 yahoo 的两条命令与路径覆盖变量。同时补一句：回测读 `warehouse.duckdb`，bronze 只供指数与基础信息，改 bronze 后必须重跑 `scripts/curate_data.py`。

- [x] **Step 4: 全量验收**

Run: `.venv\Scripts\python.exe -m pytest tests -q`
Expected: 全部 passed。记录准确数字（改前基线是 **297 passed**，耗时约 104 秒，本次新增用例会变多）。

Run: `.venv\Scripts\python.exe -c "from etf_rotation.data import snapshot; print(snapshot.data_snapshot_id())"`
Expected: `cbcc8bf8953b`

Run: `.venv\Scripts\python.exe -m pytest tests/test_calendar.py tests/test_pipeline.py tests/test_backtest.py -q`
Expected: 全部 passed。这三个文件覆盖策略链与日历，不通过说明 Task 6 的 curate 改动影响了主线。

Run: `.venv\Scripts\python.exe scripts\run_backtest.py 2019-01-01 2026-07-31`
Expected: 指标与改前逐值一致。改前先跑一次存下 `metrics.json`，改后再跑一次逐字段比对。本计划不碰策略与价格数据，必须零变化。

- [x] **Step 5: Commit**

```bash
git add docs/数据源接入.md docs/assumptions.md README.md CHANGELOG.md .env.example pyproject.toml
git commit -m "docs: document multi-source provider layer and yahoo setup"
```

---

## 验收清单

全部完成后再勾。

- [x] `pytest tests -q` 全绿，用例数比改前 297 多。
- [x] `data_snapshot_id()` 仍为 `cbcc8bf8953b`，且跑完 `fetch_yahoo.py` 后仍不变。
- [x] `run_backtest.py 2019-01-01 2026-07-31` 的指标与改前逐值一致（本计划不碰策略与价格数据，必须零变化）。
- [x] `scripts/curate_data.py` 重建 warehouse 后，`close_adj` 与 `bars_daily` 行数与改前一致（2724037 行，2639 个标的），`data_snapshot_id()` 不变。
- [x] `symbols` 表里存量标的的 `symbol_id` 与改前完全一致，新增标的从 `max + 1` 起。
- [x] `trading_calendar` 仍只有 `exchange = 'SSE'` 一份，`trading_days` 返回的索引唯一且升序。
- [x] `scripts/fetch_yahoo.py` 能拉到 `2800.HK` 与 `SPY` 各 2000 行以上，且不写 warehouse。
- [x] `scripts/crosscheck_sources.py` 产出 `reports/source_crosscheck.json`，`513100.SH` 对 `513100.SS` 的日收益相关系数大于 0.99。低于这个值时把实测值写进报告，不要改阈值掩盖。
- [x] `.env` 未进 git，token 未出现在任何日志或文档里。
- [x] `AGENTS.md` 未被本计划的 commit 触碰。

## 执行记录

2026-11-12 复核。9 个 Task 的代码在 `8b405c3`..`3b81f21`，另有两次加固提交 `7b419f5` 与 `a704d34`。

| 验收项 | 实测值 |
|---|---|
| `pytest tests -q` | 370 passed，106 秒（改前基线 297） |
| `data_snapshot_id()` | `cbcc8bf8953b`，跑完 yahoo 抓数后不变 |
| 基准回测指标 | 45 个指标与基线 run `4b303fe538c2`（`git_sha=5016f25`）逐值零差异 |
| `bars_daily` / `close_adj` | 各 2724037 行，2639 个标的 |
| `symbols.symbol_id` | 1..2861 连续且按 ticker 字典序，无 yahoo 标的混入 |
| `trading_calendar` | 2855 行，只有 `SSE` 一份，`trading_days` 1838 天唯一升序 |
| yahoo bronze | 10 个 ticker、25026 行，`2800.HK` 2848 行、`SPY` 2910 行 |
| 双源日收益相关 | `513100.SH` vs `513100.SS` 0.99988，`518880.SH` vs `.SS` 0.99999 |
| `verify_warehouse(strict=True)` | 通过，指纹与 manifest 一致 |

本版修订第 1、2 条与设计决策 7 的 `avg20` 数字在 2026-11-12 重新实测：回测窗口面板 1838 行加 `2800.HK` 后变 2905 行，NaN 率 63.25% 升到 84.54%，A 股列上流动性门槛少通过 323,859 个格子。早期写的「1.40% 升到 34.33%」「1918 行」「1816 个格子」按当前数据无法复现，已整篇替换。
