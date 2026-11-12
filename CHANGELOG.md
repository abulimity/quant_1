# Changelog

## Unreleased · fix: warehouse 可重建 + corporate_actions 接通 + symbols 补真值

- 新增 `data/schema.py`：warehouse 五张表的 DDL 与幂等 `ensure_schema()`。改前 `curate_data.py` 假设表已存在，第一句 `ALTER TABLE symbols` 在空库上直接抛 `CatalogException`，而仓库里没有任何建表代码，删库或换机器后无法重建。`ensure_schema()` 全部用 `CREATE TABLE IF NOT EXISTS`，DDL 与既有库逐字一致（含外键、主键、CHECK），已有库上调用是空操作。`curate_data.py` 入口先调它。
- `corporate_actions` 接通：bronze 里那 2174 行过去既不进 warehouse 也不进快照，表和通道都断着。现在 `curate.load_actions` 读 bronze，`curate.assign_action_symbol_ids` 按 ticker 重映射主键（bronze 与 warehouse 的 `symbol_id` 同号只是巧合），`curate_data.py` 在同一事务里先 `DELETE ... WHERE snapshot_id` 再插入。`available_utc` 保留 bronze 原值（公告公开时点），不改写为 curate 运行时刻。缺文件时跳过，不拖垮整次建库。
- `corporate_actions` 只做留存，**不进 `data_snapshot_id`**：策略与回测都不读它，算进快照会平白换掉全部历史 run 身份。`SourceSpec` 新增 `actions` 字段并显式排除在 `warehouse_inputs()` 之外，`bronze_files()` 仍然收。`cbcc8bf8953b` 未变。
- `symbols` 补真值字段：`_symbols_for()` 从 `fund_basic` 补 `name` / `invest_type` / `listed_on` / `delisted_on`，从 bronze 补 `lot_size`。改前 `symbols.name` 2861 行全 NULL（bronze 的 `symbols.parquet` 只有 9 列、没有 name），看板只能绕开 warehouse 直接读 fund_basic。现在 `name` / `slot_size` / `volume_unit` 2861 行全有值，`invest_type` 2518 行、`listed_on` 2726 行、`delisted_on` 625 行。缺 `fund_basic` 时退回 bronze 的 `listed_on`，名称留空。
- 复权口径统一为后复权：`curate.adjusted_close()` 原来写 `transform("last")`（除以最晚因子，实为前复权），与 `curate_data.py` 落库用的 `adj_factor_first` 相反。改为按 `ts` 升序取最早一期因子，与落地脚本一致。该函数生产代码已无调用方，改动不影响任何数字。
- 文档修正：`docs/数据源接入.md` 的复权公式改为 `adj_factor_first` 并补实测数值；`docs/代码审阅手册.md` §3.2 澄清 `pipeline._load_prices_from_bronze` 的 `transform("last")` 只是靠 bronze 倒序落盘才与后复权等价。
- 重建后 `bars_daily` / `close_adj` / `symbols` 指纹与改前逐值一致，`data_snapshot_id` 仍为 `cbcc8bf8953b`，基准回测 45 个指标零差异。

## Unreleased · feat: 数据源 provider 抽象层（tushare + yahoo）

- 新增 `data/providers/` 包：`Provider` 协议与固定 12 列 bar 长表契约，`validate_bars` 拒绝缺列/多列/带时区 `ts`/重复 `(ticker, ts)`/非正因子/负成交量。
- 新增 `data/sources.py`：各源 bronze 落盘位置与 `feeds_warehouse` 声明。`data_snapshot_id` 只枚举进 warehouse 的源，抓一次补充源不换历史 run 身份（`cbcc8bf8953b` 未变）。
- tushare 迁成 provider（成交量单位 `lot`，累计复权因子），`data/ingest.py` 保留原公开签名与 3 次/1.5 秒重试。
- 新增 yahoo provider（港美 ETF，`share` 单位，`Adj Close / Close` 比例因子）。抓数走 `Ticker.history` 并自己退避，不用 `yf.download`（它会吞掉 `YFRateLimitError`）。
- `curate` 支持多源：`amount_from_volume`、`merge_sources`、`assign_symbol_ids`、`calendar_for_exchange`、`load_contract`。写库时 `currency` / `exchange` / `calendar` 取真值，`symbols` 新增 `volume_unit` 列，`symbol_id` 就地保留。
- 重建 warehouse 后 `bars_daily` / `close_adj` / `symbols` 三表指纹与改前逐值一致（2724037 行，2861 标的），`data_snapshot_id` 仍为 `cbcc8bf8953b`。
- 新增 `scripts/fetch_yahoo.py`（只写 bronze，原子替换）与 `scripts/crosscheck_sources.py`（双源日收益对照，两边都复权、剔除停牌占位 bar）。实测 513100.SH 对 513100.SS 日收益相关 0.99988、最大日差 0.76%，518880.SH 对 518880.SS 为 0.99999、0.09%。
- 落地加固：进主表的源缺文件时快照硬失败（不再静默算出一个新 id）；`curate_data.py` 写库整体事务化；契约拒绝 `NaT` 与带时分秒的 `ts`；单个 ticker 的契约错误只降级该只；`load_builtin()` 跳过缺依赖的源；`curate.adjusted_close` 的因子按标的分组。
- 文档：新增 `docs/数据源接入.md`，`docs/assumptions.md` 加 H11。

## Unreleased · fix: 审计整改（证据链 / 派生镜像 / 计划尾巴）

- 证据链：campaign trial 按 `run_id` 去重（49 成员位 → 40 唯一搜索 trial）；`family.json` 记录 `git_dirty/dirty_hash`，脏工作区 run 与脏 family 移出 DSR 分母；`verify_families` 校验成员 git_sha/data_snapshot_id/execution 一致性并告警 equity 首行 NaN。
- 派生镜像只跟随 latest：`build_report_data.py --mirror auto|always|never`，镜像原子替换、不残留旧 step；`verify_reports` 校验 latest ↔ derived ↔ analysis 身份。
- `performance.json` 增加 `summary.max_drawdown` 并与 metrics 对账；`DERIVED_VERSION=2` 参与 `--only` 增量判断。
- 同一 `run_id` 的写入加排它锁（`os.open(O_CREAT|O_EXCL)`），Hydra 重复候选值不再并发写坏目录。
- `collect_runs.py` 生成 `reports/index.md`；`run_report.py` 成本敏感性改读 cost family（不再混用顶层 campaign 文件）。
- 网格脚本默认 `--save-profile standard` 并落 `benchmark.parquet`。
- 全量重跑：在干净 commit `5016f25` 上重建 campaign `tuning-2026-10`（基线 `4b303fe538c2`，45 run / 12 family），旧 52 run / 14 family 归档到 `reports/legacy/pre-remediation/`；净值与 v1.1.1 零差异。
- 测试：273 passed。

## Unreleased · feat: 回测/网格持久化 v2 + 报告派生数据

- 回测产物按 run 落盘：`reports/runs/{run_id}/`（`meta/metrics/artifacts` + parquet 产物），新增 `--save-profile minimal|standard|full`（默认 standard）；`reports/latest.json` 指向最新 run，顶层保留兼容镜像。
- 三级内容寻址：`data_snapshot_id`（bronze + warehouse 表指纹）、`signal_id`（信号代码 + 参数 + 数据）、`run_id`（参数 + 代码 + 数据 + 执行口径 + signal_id）。`dirty_hash` 排除 `reports/`、`data/`，同一份代码重跑得到同一 `run_id`。
- 登记层从共享 duckdb 改为 parquet + DuckDB 只读查询，并行回测不再撞写锁；新增 family/trial 与 campaign 级 DSR（分母只计 grid/ablation/assumption）。
- 信号面板缓存 `data/cache/signals/{signal_id}/`：冷 10m00s → 热 4m36s；dtype 原样保存、原子写入、`price_hash` 防串。
- 7 个网格/消融/假设/OOS/成本脚本统一走 `store_run`，`collect_runs.py` 生成 family summary；`--keys` 支持假设敏感性分块执行。
- 报告派生层：`etf_rotation.report`（context/serialize/runner + 10 个 step）与 `scripts/build_report_data.py`，输出绑定 `run_id` 与输入 sha256；下游 `run_attribution/exposure/report` 支持 `--run-id`。
- 修 `compute_benchmark` 双重 `shift(1)`（lag 峰值回到 0、首日置零）；修 `build_equity_frame` 把 bt bootstrap 日并入索引导致 equity 首行 `nav=NaN`。
- 校验与清理：`verify_artifacts.py`（哈希 + 费用对账 + derived 溯源）、`prune_runs.py`（默认 dry-run）。
- 测试：249 passed。

## Unreleased · docs

- 全仓代码补充中文注释：`src/etf_rotation/**`（39 个文件）+ `scripts/**`（15 个文件），tests 不动。
- 注释深度：解释「为什么」+ 决策链路导航 + **代码块级粒度** + 每个计算块列出**显式计算公式**（60 条公式逐条落到注释里）。
- 补齐 21 处缺失的函数/类 docstring；`scripts/` 全部 `main()` 均有说明（用法、输出产物、口径注意事项）。
- 关键防错说明已固化到注释里：`run_oos_check.py`「全窗口建权再切片」（禁止子区间独立 `build_weights`）、`run_attribution.py` / `run_exposure.py` 的四分类映射、`shift_weights` 的 T 日信号 T+1 生效纪律。
- 顺带修正 `docs/代码审阅手册.md` 的过期描述：基线 commit 与单测数（32 → 97 passed）、`calendar.py` 日历主路径已改读 `warehouse.trading_calendar`、point-in-time 过滤已移入 `pipeline._daily_target`、`momentum_panel` 已迁至 `signals/trend.py`、默认参数（bull 0.30 / bear −0.35 / corr 0.85）、回测引擎已改 `WeighTarget` + `OpenRebalance`、`open_price` 不再是死参数、`metrics.from_stats` 不含 VaR/CVaR、`trades.csv` 已改为以引擎成交为依据、§8.1–§8.5 标注当前修复状态。
- **仅注释与 docstring 改动**：零逻辑、零数值变化。验收用剥 docstring 后的 AST dump 与改动前逐文件比对完全一致，基准回测指标与改动前 IDENTICAL。

## v1.1.1 (2026-10-21)

- 修复 `deflated_sharpe` 标准误用「候选数 N」当「观测数 T」的 bug（旧 DSR ~0.54 为公式伪影；修正后成本变体 DSR 0.985、18 变体 DSR 0.9934）。
- 假设敏感性补充多重检验（DSR / Sharpe haircut）与 H1/H7 样本外子区间复核（2019–2023 / 2024–2026）：H1 exp 与 H7 纳指 -0.05 两个子区间收益均相对默认改善，通过 DSR + OOS 两道关。
- 机制 ablation 变体登记 registry；暴露分析报告（`scripts/run_exposure.py`，HHI 0.226 / 有效持仓 6.99 / 资产类暴露）；registry 增加 `execution` 列与 `superseded` 标记。
- Hydra 网格默认执行口径 close → open（与全局默认一致）。
- 回测报告成本/OOS/执行精度表刷新为 open 口径；TODO.md 勾选、代码审阅手册更新。
- 测试：97 passed。

## v1.1.0 (2026-10-20)

- 工程化基础设施：run 身份哈希含「参数+代码+数据+执行+信号版本」（ml4t-registry-system）、append-only 登记、参数 schema 校验、H1–H10 参数化 + 假设账本（docs/assumptions.md）、Hydra multirun 网格、bronze 数据快照哈希。
- 默认执行口径切到 T+1 开盘成交（OpenRebalance）；候选参数（bull 0.30 / corr 0.85）写回默认。
- 修复 open 执行下前导纯现金日导致净值全 NaN 的 bug。
- 测试：90 passed。默认基线 open 口径 9.61% / -15.79% / 0.88 / 0.61。

## v1.0.1 (2026-10-16)

- bt 官方用法收敛：单次 `bt.run`、`WeighTarget` 按名传数（`additional_data`）、净值/收益改用 `Result.prices`。
- `BacktestResult` 暴露引擎 `cash` / `positions` / `fees`；交易成本以引擎 `strategy.fees` 对账，`metrics.json` 新增 `total_fees`。
- 基准/沪深300 保持向量化 `compute_benchmark`（bt 引擎化实测出现严重性能回退与 `PerformanceWarning` 洪水，已否决并回退）。
- 验证：全量单测 46 通过；基准回测指标与基线一致（年化 12.48%、total_fees 0.2414）。

## v1.0.0 (2026-10-12)

- 完成规则驱动多资产 ETF 轮动策略复现：数据引导、信号、组合、风控、执行、回测、评估全链路。
- 回测引擎使用 bt；可视化使用 plotly（自包含交互式 HTML，8 张图 + 指标卡）。
- 基准（计入单边 8bp 成本，2019-01 ~ 2026-07）：年化 13.64%、最大回撤 -12.98%、Sharpe 1.10、Calmar 1.05。
- 修复两处代码缺陷：市场状态/纳指黄金动量前视错位、震荡市 95% 重复扣减（见 docs/代码审阅手册.md §8）。
- 测试：33 个单测通过。
- 已知限制见 TODO.md；复现差异见 reports/回测报告.md。

