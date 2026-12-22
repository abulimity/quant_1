# 个人投资研究系统

本项目在本机保存个人投资研究记录、策略代码包和可复现实验。策略代码只输出目标权重，系统使用 `bt` 执行回测。系统不调用 AI，不自动交易，也不自动作投资决定。

## 环境

- Python 3.10，虚拟环境 `.venv`。
- Windows PowerShell。
- 依赖声明在 `pyproject.toml` 和 `requirements.txt`，精确解析结果保存在 `uv.lock`。

安装项目：

```powershell
uv pip install --python ".venv\Scripts\python.exe" -e ".[dev]"
```

## 常用命令

```powershell
$env:PYTHONIOENCODING="utf-8"
.venv\Scripts\investment-research.exe --help
.venv\Scripts\python.exe -m pytest tests -q
```

CLI 默认把本地研究记录保存到 `data/research/`。使用 `--data-dir` 可指定临时或替代目录。

## 研究流程

1. 建立个人约束和研究线。
2. 导入信息材料并登记断言。
3. 确认策略版本，生成规则说明并登记代码包。
4. 登记数据版本，运行实验并查看指标和产物。
5. 人工记录继续研究或淘汰决定。
6. 生成研究线报告并备份研究目录。

详细设计、计划和决策记录见 `docs/investment_research/`。本地研报资料位于 `data/library/papers/`。旧项目资料保存在 `archive/quant_1/`，待删除内容保存在 `to_delete/quant_1/`；本次未执行永久删除。
