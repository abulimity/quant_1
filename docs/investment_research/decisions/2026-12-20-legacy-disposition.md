# 旧项目内容去向清单

日期：2026-12-20
依据：`docs/investment_research/designs/system-design.md` 第 6 节
状态：首版验收后执行可逆迁移。只移动到归档区或待删除区，不永久删除。

| 内容 | 当前范围 | 去向 | 处理边界 |
|---|---|---|---|
| ETF 轮动策略代码 | `src/etf_rotation/` | 复用候选 | 只按接口检查数据读取、执行和指标实现。移植后保留新实现与测试，不直接依赖旧流水线。 |
| 回测与数据脚本 | `scripts/` | 归档 | 旧命令不作为新系统入口。未来确认可复用的独立逻辑后，再复制到新包并测试。 |
| ETF 历史数据及缓存 | `data/` | 归档 | 不纳入新研究目录，不在阶段 0 复制或清理。含凭据的配置不得归档。 |
| 回测、网格和报告产物 | `reports/`、`reports/runs/` | 归档 | 只读保留供旧研究查阅，不导入新实验记录。 |
| 旧策略说明、假设和回测文档 | `docs/` 根目录及旧 `docs/superpowers/` 文档 | 归档 | 已移入 `archive/quant_1/docs/`。 |
| 新个人投资系统设计和需求文档 | 原 `docs/superpowers/` 与 `docs/` 根目录中的新系统文件 | 迁入新目录 | 设计、计划、主需求和方法论已归入 `docs/investment_research/`。 |
| 旧测试 | `tests/` | 待删除区 | 已移入 `to_delete/quant_1/tests/`。新测试放在 `tests/` 并使用 `test_investment_research_` 前缀。 |
| 依赖和项目配置 | `pyproject.toml`、`requirements.txt` | 复用候选 | 新系统使用的依赖须另行核对。不得把旧项目专属依赖直接当成新系统必需项。 |
| 项目说明与待办 | `README.md`、`TODO.md`、`CHANGELOG.md` | 归档并更新 | 旧文件已归档；新 README 描述个人投资研究系统。 |
| 本机凭据 | `.env` | 保留原位 | 不读取、不复制、不打包、不归档、不提交。 |
| Python 环境 | `.venv/` | 保留复用 | 留在原位，用于新系统；不归档、不删除。 |
| 本机缓存 | `.pytest_cache/`、`__pycache__/`、`.acl-recovery/`、`.archify/`、`.openchamber/` | 待删除区 | 移入 `to_delete/quant_1/scratch/`，可恢复，不永久删除。 |
| 交易研究源文件 | `paper/`、研报 PDF | 迁入研究库 | PDF 移入 `data/library/papers/`；抽取文本与重复文件进入待删除区或归档区。 |
| Git 和工具配置 | `.git/`、`.gitignore`、`.gitattributes`、工具目录 | 复用候选 | Git 历史和通用配置先保留。仅在新结构确定后调整忽略规则。 |

## 已完成的移动前检查

- 逐项查明文件引用和运行入口。
- 需要复用的能力先复制到新包并通过对应检查。
- 归档前确认文件不含未提交凭据。
- 本次不执行永久删除。待删除区不参与构建、测试和运行。

## 本次迁移边界

- 保留 `.git/`、`.venv/`、`.env`、`.opencode/` 和 `data/bronze/`。
- `data/silver/` 与 `data/gold/` 按文件清点；空目录保留，不整目录删除。
- 旧策略代码、脚本、旧测试和旧临时过程移入 `to_delete/quant_1/`。
- 旧研究证据和旧配置移入 `archive/quant_1/`；新系统正式文档归入 `docs/investment_research/`。
- 移动后重跑新系统全量测试和 CLI 入口检查。
