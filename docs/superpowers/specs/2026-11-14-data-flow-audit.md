# 数据流审计：从抓数到报告

**审计日期**：2026-11-14
**代码基线**：`34c0f87`（工作区干净）
**范围**：摄取、bronze、curate、warehouse、取数、回测、产物、派生、报告
**方法**：只读审计加实测验证。全部结论都附可复现命令，未验证的标「未验证」。

一、结论

数据层有四个真问题，按严重度排：复权因子用 bfill（前视）、快照身份漏掉交易日历、curate 用常量 snapshot_id 覆盖历史状态、bronze 与 warehouse 混版本无强制校验。其余是工程完整性问题（抓数无幂等、无质量闸、遗留表无写入方）。回测产物与派生层做得相对扎实，原子写、内容寻址、并发锁都有实现，问题集中在「数据身份」而非「结果持久化」。

二、全链路现状

| 环节 | 实现位置 | 现状 | 问题 |
|---|---|---|---|
| 抓数 | fetch_etf_bars.py / fetch_data.py / fetch_yahoo.py | 逐交易日 API 拉取，全量覆盖写 | 无断点续传、无幂等、无抓取元数据 |
| bronze | data/bronze/{tushare,yahoo}/ | parquet 落盘，5 到 13 列不等 | 无 schema 版本、无校验和、路径含硬编码 |
| 契约 | providers/base.py | 12 列 bar 长表 + validate_bars | 不查 OHLC 逻辑、不查价格为正 |
| 合表 | curate.py + curate_data.py | 读 bronze 转契约，合表，分配 symbol_id | 复权 bfill 前视、snapshot_id 常量 |
| warehouse | schema.py + duckdb | 五张表，DDL 进版本库，事务写 | 日历不入指纹、五张遗留空表 |
| 取数 | pipeline.load_prices | 读 warehouse，空则回退 bronze | 两条路径复权实现不同 |
| 回测 | backtest/run.py + open_rebalance.py | bt 记账，OpenRebalance | 未见明显缺口 |
| 产物 | evaluation/artifacts.py | staging + 原子改名 + 内容寻址 | 缺 manifest 哈希的事后校验 |
| 派生 | report/runner.py | step 发现 + 原子替换 + 镜像守卫 | 单步失败只记 ok=False |
| 质量闸 | audit_data_quality.py | 生成 data_quality.json | 无人调用，不阻断任何流程 |

三、缺失与漏洞

1. 复权因子用 bfill 引入前视（高）
   现象：停牌或缺因子日，用时间上更晚的因子补当前缺口。
   证据：scripts/curate_data.py:118-119 `groupby("ticker")["adj_factor"].bfill()`。providers/tushare.py:169 同样 bfill。
   影响：实测 63594 行缺因子，其中 40435 行填了 1.0，23159 行用了未来因子，涉及 97 个标的。
   实证：构造 5 行样本，01-03 缺因子、01-04 除权后因子从 2.0 降到 1.0，bfill 让 01-03 的 close_adj 变成 5.0，ffill 是 10.0，差 2 倍。
   回测窗口内：2019 之后仅 3 行（161131.SZ，2021-08-03 到 08-05），且该标的这三天没有持仓。所以当前 baseline 数值未受影响，但机制是前视，换标的或换窗口就会踩到。
   严重度：高（机制性，当前未触发不等于安全）。

2. 快照身份漏掉交易日历（高）
   现象：data_snapshot_id 只哈希 close_adj / bars_daily / symbols 三表指纹加 bronze 文件。
   证据：src/etf_rotation/data/snapshot.py:32-36 `_TABLES` 只有三张表。实测 `trading_calendar` 不在其中。
   实证：复制 warehouse 到临时目录，删掉 trading_calendar 一天的行，data_snapshot_id 不变（`cd588b4b90b1` 前后相同）。改 close_adj 再重写 manifest，id 变成 `e3032ec836b4`。
   影响：交易日历直接决定 build_weights 的循环日期（calendar.trading_days），改日历会改回测长度与结果，但 run 身份不变。回测窗口 1838 天全部来自这张表。
   严重度：高。

3. curate 用常量 snapshot_id 覆盖历史状态（高）
   现象：`SNAPSHOT_ID = "curated-1"` 写死，每次 curate 都 `DELETE ... WHERE snapshot_id = 'curated-1'` 再插入。
   证据：scripts/curate_data.py:19、242-244。
   影响：warehouse 只保留一份当前状态。历史 run 的 data_snapshot_id 指向的 bronze 还在，但它当时对应的 warehouse 状态已被覆盖，无法回滚复现。实测 bars_daily 的 snapshot_id 全表只有 `curated-1` 一个值。
   严重度：高（可复现性）。

4. bronze 与 warehouse 混版本，无强制校验（高）
   现象：load_prices 读 warehouse，load_indices 与 load_fund_basic 读 bronze。data_snapshot_id 哈希 bronze 加 manifest，但没有任何代码在回测前比对「warehouse 内容是否等于 manifest 记录的」。
   证据：scripts/run_backtest.py:103 只算 id 不校验。snapshot.py:130 的 verify_warehouse 只在 tests 与外部脚本里调用，run_backtest 不调。
   影响：改 bronze 换快照 id，但 warehouse 还是旧的，同一个 run 的 close 来自旧库、分类与指数来自新 bronze。这种状态能生成合法 run 且看不出来。
   严重度：高。

5. validate_bars 不查 OHLC 逻辑关系（中）
   现象：契约层只查列名、ts 类型、重复键、因子、成交量、币种、交易所。
   证据：providers/base.py:55-111 逐项检查清单里没有 high>=low、close 在 [low,high]、open 在区间、价格为正。
   实证：构造 high=0.5、low=2.0、close=5.0 的帧喂给 validate_bars，放行不报错。
   补充：curate.validate_ohlcv 会查这些，但只在 curate_data.py:163 打 WARNING，不阻断。
   影响：脏 bar 进 bronze 后一路直通回测。当前数据实测全量 zero issue（high_lt_low / close_outside / open_outside / null_close 全为 0），所以是「闸门缺失」而非「已发生污染」。
   严重度：中。

6. 抓数脚本无幂等、无续跑、无元数据（中）
   现象：fetch_etf_bars.py 按交易日循环，任何一天永久失败就整批失败。重跑全量覆盖，无断点。
   证据：scripts/fetch_etf_bars.py:94-125，无 resume / checkpoint / manifest 逻辑。`bars.to_parquet` 直接覆盖。
   影响：几十万行的抓取中断一次就要从头来。抓了哪些天、失败哪些天、行数多少、日期范围多大，全都没落盘。warehouse 里的 ingest_runs 表有 30 行历史记录，但那是 2026-10 之前另一套摄取层留下的，现在的抓数脚本根本不写它。
   严重度：中。

7. data_snapshot_id 的 hash_files 排序依赖完整路径、拼接只用文件名（低）
   现象：`sorted(paths)` 按完整路径排序，`f"{p.name}:{digest}"` 拼接只用文件名。
   证据：src/etf_rotation/data/snapshot.py:57-58。
   实证：把 bronze 整棵树换到临时目录，id 不变（`cbcc8bf8953b`）。把快照子目录改名后 id 也不变。说明排序顺序稳定。但排序键与拼接键用了不同语义，一旦同一批文件在不同目录布局下顺序变化，就会得到不同 id。当前布局下未触发。
   严重度：低。

8. 五张遗留表无写入方（低）
   现象：fundamentals / fx_rates / macro_series / ingest_runs / schema_migrations 有 DDL、无代码写入。
   证据：全仓 grep 这五个表名，生产代码零命中（只有 tests 与 docs）。
   影响：ingest_runs 里的 30 行指向前一代摄取层，容易被误读成当前抓数记录。schema_migrations 两条记录对应的迁移脚本不在仓库。
   严重度：低（干扰认知，不影响数值）。

9. 数据质量脚本未接入流程（中）
   现象：audit_data_quality.py 只生成 reports/data_quality.json，没有任何地方调用它，也不阻断 curate 或回测。
   证据：全仓 grep `audit_data_quality`，只在它自己的文件里出现。
   严重度：中。

10. load_prices 的两条路径复权实现不同（中）
    现象：warehouse 路径走 curate_data.py 的 bfill + first。bronze 回退路径走 pipeline.py 的 ffill + transform("last")。
    证据：pipeline.py:131-137 vs scripts/curate_data.py:117-121。
    实证：当前数据上两者完全等价（close / opn / amt 三个面板最大差异 0.0），原因是 bronze 恰好在停牌缺口上 bfill 与 ffill 都填到 1.0，且倒序落盘让 last 等于 first。这是巧合，不是设计保证。
    严重度：中。

四、整个数据流应该怎么设计

分层：

```
源层      provider.fetch_*          —— 只负责 HTTP 与字段映射
落地层    bronze/{source}/{snap}/   —— 不可变，带 manifest.json
契约层    validate_bars             —— 结构 + 逻辑双重闸门
库层      warehouse.duckdb          —— 只读派生，内容寻址
取数层    pipeline.load_*           —— 单一入口，不跨层
回测层    backtest.run              —— 纯计算
产物层    runs/{run_id}/            —— 不可变，带 manifest 与哈希
派生层    runs/{run_id}/derived/    —— 可重建
呈现层    derived -> dashboard      —— 只读派生
```

关键改动：

A. 抓数改成可续跑 + 有记录
```python
def fetch_bars(self, tickers, start, end, ledger: IngestionLedger) -> pd.DataFrame:
    """逐日抓取，每完成一天写一条 ledger 记录。重跑时跳过已 ok 的天。"""
```
ledger 落 `bronze/{source}/{snap}/ingest_ledger.jsonl`，每天一行：date / rows / bytes / sha256 / status。中断后重跑只补 failed 与缺失的天。

B. 快照覆盖全部影响数值的表
```python
_TABLES = {
    "close_adj":        ("symbol_id", "ts", "close_adj", "adj_factor"),
    "bars_daily":       ("symbol_id", "ts", "open", "high", "low", "close", "volume", "amount"),
    "symbols":          ("symbol_id", "ticker", "exchange", "calendar", "currency", "listed_on", "delisted_on"),
    "trading_calendar": ("exchange", "ts", "is_open"),
    "corporate_actions": ("symbol_id", "ex_date", "kind", "ratio", "cash"),
}
```
判据是「改这张表会不会改任何回测数字」，不是「有没有代码读它」。

C. curate 追加而不是覆盖
把 `SNAPSHOT_ID = "curated-1"` 换成 `snapshot_id = data_snapshot_id()` 或自增版本号。DELETE 只删本次要重写的那个 snapshot_id。这样历史 warehouse 状态可共存，旧 run 的身份仍能回溯到对应数据。

D. 回测前强制校验
```python
def load_verified_prices() -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """取数前校验 warehouse 指纹与 manifest 一致，不一致直接拒绝。"""
    snapshot.verify_warehouse(strict=True)
    return load_prices()
```
run_backtest 改调它。这样「改了 bronze 没重跑 curate」会在回测启动时炸，而不是静默混版本。

E. 复权改 ffill + 显式缺口标识
```python
def adjusted_close(bars, adj, fill: str = "ffill") -> pd.DataFrame:
    """后复权。停牌日沿用上一有效因子（只用过去信息）。"""
```
缺因子且无法 ffill 的行（标的上市首段）留 NaN 或记 `adj_method='none'`，不要静默填 1.0 当成未复权。这样缺口可见，不会伪装成正常数据。

F. 数据质量闸接进 curate
```python
def assert_data_quality(bars: pd.DataFrame, max_bad_ratio: float = 1e-4) -> None:
    """OHLC 逻辑、价格为正、因子覆盖率的硬闸门，超阈值直接失败。"""
```
curate_data 写库前调用。同时把 audit_data_quality 的输出并进 warehouse.manifest.json，让质量指标跟着数据身份走。

G. 契约层加逻辑校验
validate_bars 增加四项：high >= low、close 在 [low, high]、open 在 [low, high]、四价严格为正。当前数据实测全过，加了不影响任何数值。

H. 清理遗留表
在 schema.py 里显式列出「归档表」与「活跃表」两组。归档表标 deprecated 并在文档里写明不可当证据源。或者一次性 DROP 掉五张空表加 ingest_runs。

五、可以直接复现的证据命令

```powershell
$env:PYTHONIOENCODING="utf-8"

# 1. validate_bars 放行 OHLC 逻辑错误
.venv\Scripts\python.exe -c "
import pandas as pd
from etf_rotation.data.providers.base import validate_bars
df = pd.DataFrame({'ticker':['A'],'ts':pd.to_datetime(['2024-01-02']),
 'open':[1.0],'high':[0.5],'low':[2.0],'close':[5.0],'volume':[1.0],'amount':[1.0],
 'adj_factor':[1.0],'currency':['CNY'],'exchange':['XSHG'],'calendar':['CN']})
validate_bars(df); print('放行')
"

# 2. 快照 id 不覆盖交易日历
.venv\Scripts\python.exe -c "
from etf_rotation.data import snapshot
print('_TABLES:', list(snapshot._TABLES))"

# 3. 复权 bfill 的前视效果
.venv\Scripts\python.exe -c "
import pandas as pd, numpy as np
b = pd.DataFrame({'ticker':['A']*5,
 'ts':pd.to_datetime(['2024-01-02','2024-01-03','2024-01-04','2024-01-05','2024-01-08']),
 'close':[10.0]*3+[5.0,5.0],'adj_factor':[2.0,np.nan,1.0,1.0,1.0]})
w=b.copy(); w['f']=w.groupby('ticker')['adj_factor'].bfill().fillna(1.0)
f=b.copy(); f['f']=f.groupby('ticker')['adj_factor'].ffill().fillna(1.0)
print('bfill:', list(w['close']*w['f']/w['f'].iloc[0]))
print('ffill:', list(f['close']*f['f']/f['f'].iloc[0]))
"

# 4. curate 只有一份 snapshot
.venv\Scripts\python.exe -c "
import duckdb
con=duckdb.connect('data/warehouse.duckdb',read_only=True)
print(con.execute('select distinct snapshot_id from bars_daily').fetchall())"

# 5. warehouse 与 bronze 混版本无校验
.venv\Scripts\python.exe -c "
import pathlib
src = pathlib.Path('scripts/run_backtest.py').read_text(encoding='utf-8')
print('verify_warehouse 出现在 run_backtest:', 'verify_warehouse' in src)
"
```

六、优先级

先做 C（curate 不覆盖）与 D（回测前校验），这两条是「证据链完整性」的根。再做 A（复权改 ffill）与 B（快照覆盖日历），这两条改数值口径，会换掉全部历史 run 的身份，要单独一期并重跑基线。最后做 E 到 H 的工程完善。
