# 旧项目可逆迁移记录

日期：2026-12-20
依据：`designs/system-design.md` 第 6 节和 `decisions/2026-12-20-legacy-disposition.md`
状态：已迁移；待删除区未清空。

## 迁移去向

| 原路径 | 去向 | 处理 |
|---|---|---|
| `src/etf_rotation/`、旧 `scripts/`、旧测试、`tools/` | `to_delete/quant_1/` | 整体隔离，未永久删除。 |
| `.sdd/`、`.superpowers/`、本机临时缓存 | `to_delete/quant_1/development/`、`scratch/` | 移入待删除区，未清空。 |
| `config/`、旧 README、TODO、CHANGELOG、旧报告和旧设计 | `archive/quant_1/` | 归档供查阅。 |
| `data/warehouse.duckdb`、`data/cache/`、旧实验大产物和报告镜像 | `to_delete/quant_1/` | 隔离；`data/bronze/` 留在原位。 |
| `data/warehouse.manifest.json` | `archive/quant_1/data/` | 保留旧数据库指纹清单。 |
| `paper/`、旧报告目录内的 PDF | `data/library/papers/` | 迁入本地研报资料库；逐项清单记录实际文件。 |
| 主需求、方法论、信息处理方法、研报筛选清单、当前设计和计划 | `docs/investment_research/` | 归入新系统正式文档。 |
| 其余旧文档、旧规格、旧图表和旧流程计划 | `archive/quant_1/docs/` | 归档供查阅。 |

## 保留项

- `.env` 留在原位。本次未读取其内容，未复制或归档。
- `.venv/`、`.git/` 和 `.opencode/` 留在原位。
- `data/bronze/` 留在原位；`data/silver/` 与 `data/gold/` 未发现文件，空目录保留。
- 新系统业务记录仍使用 `data/research/`，旧实验没有导入。

## 验证

- 迁移后旧应用入口和 64 个旧测试不在活动路径；新系统保留 71 个测试。
- 新包只包含 `investment_research`。
- CLI 端到端流程和新系统全量测试在旧代码移出后重新运行：`71 passed`。
- `.venv\Scripts\investment-research.exe --help` 正常；`uv.lock` 与项目依赖同步。

待删除区是可恢复隔离区。永久清空需要之后单独检查和人工操作。

## 逐项文件清单

`2026-12-20-legacy-file-inventory.csv` 按当前落点逐文件登记归档区、待复核隔离区和研究资料库中的文件，并记录处置类别与处理理由。清单共 2766 个文件：归档 779 个、隔离待复核 1940 个、迁入研究资料库 47 个 PDF。

清单记录的是迁移后的当前路径；源路径按迁移记录中的目录映射和保留的相对层级核对。清单不含 `.env`、`.venv/`、`.git/` 和保留在原位的 `data/bronze/`。对隔离文件不执行永久删除。
