import json
from typing import Any

from investment_research.records import RecordService
from investment_research.storage import RecordError


def build_information_brief() -> str:
    return """# 信息整理交付说明

请把整理结果保存为 Markdown、JSON 或 CSV。系统不调用 AI。

## 输入

- 来源名称、来源链接和访问限制。
- 取得时间、原文或摘录、关联标的和证据位置。
- 需要核查的问题。

## 输出字段

- `source`: 来源名称。
- `acquired_at`: 取得时间。
- `source_url`: 来源链接。
- `access_limits`: 访问限制。
- `material`: 原文或摘录。
- `content_type`: 信息类型。
- `symbols`: 关联标的。
- `assertions`: 断言列表。
- `observation_period`: 预测观察期。
- `benchmark`: 比较基准。

每条断言包含具体内容、验证条件、不确定项和证据位置。条件判断要分开写条件和推论。纯观点要标记为不作为证据。

## 示例

```json
{
  "source": "研究资料",
  "acquired_at": "2026-12-20",
  "source_url": "https://example.com/research",
  "access_limits": "仅供个人研究",
  "material": "原文摘录及页码",
  "content_type": "事实",
  "symbols": ["ETF 示例"],
  "assertions": [
    {
      "claim": "具体断言",
      "verification": "可观察的验证条件",
      "uncertainty": "仍需确认的信息",
      "evidence_location": "文件名和页码"
    }
  ],
  "observation_period": "未来 12 个月",
  "benchmark": "指定基准"
}
```

AI 只写入草稿目录。投资者修改并确认后，系统才保存确认稿和正式断言。
"""


def build_rules_brief(service: RecordService, strategy_version_id: str) -> str:
    version = service.get(strategy_version_id)
    if version["kind"] != "strategy_version" or version["status"] != "正式":
        raise RecordError("规则包只能从正式确认的策略版本生成")
    line = service.get(version["links"]["line_id"])
    if line["kind"] != "strategy_line":
        raise RecordError("策略版本没有有效的策略研究线")
    rules = version["content"]
    if not isinstance(rules, dict) or not rules:
        raise RecordError("confirmed strategy version has no rules")
    content = json.dumps(rules, ensure_ascii=False, indent=2)
    required_sections = (
        ("inputs/assets/frequency/available_at", ("inputs", "assets", "frequency", "available_at")),
        ("parameters", ("parameters",)),
        ("trading_rules", ("trading_rules",)),
        ("costs", ("costs",)),
        ("benchmark", ("benchmark",)),
        ("invalidation", ("invalidation",)),
    )
    missing = [
        label for label, keys in required_sections
        if not any(rules.get(key) not in (None, "", [], {}) for key in keys)
    ]
    if missing:
        raise RecordError("confirmed strategy version missing rule sections: " + ", ".join(missing))
    return f"""# 策略规则交付说明

策略研究线编号：`{line['id']}`
策略版本编号：`{version['id']}`
版本号：`{version['version']}`

下面的规则来自已确认版本。请保留记录编号，并把规则映射到代码入口 `build_targets(data, params, context)`。

## 规则输入

说明输入数据、目标标的、频率和每个字段的可得时点。

## 参数

列出参数名称、类型、默认值、候选范围和来源。

## 交易规则

说明入场、加仓、减仓、退出、再平衡、仓位、风险处理、成交时点、成本假设、基准和失效条件。

## 已确认的策略版本内容

```json
{content}
```

规则包是外部工具的输入，不是可执行代码。系统不生成策略代码。
"""


def build_code_brief(
    code_id: str,
    strategy_line_id: str,
    strategy_version_id: str,
    rules_version_id: str,
    *,
    params: dict[str, Any] | None = None,
    interface_version: int = 1,
    input_output_version: int = 1,
) -> str:
    manifest = {
        "code_id": code_id,
        "strategy_line_id": strategy_line_id,
        "strategy_version_id": strategy_version_id,
        "rules_version_id": rules_version_id,
        "entry_point": "strategy:build_targets",
        "params": params or {},
        "interface_version": interface_version,
        "input_output_version": input_output_version,
    }
    return f"""# 策略代码包交付说明

请提交一个包含下列文件的目录：

```text
manifest.json
strategy.py
requirements.txt
README.md
```

`manifest.json` 至少包含以下字段：

```json
{json.dumps(manifest, ensure_ascii=False, indent=2)}
```

`strategy.py` 必须实现统一入口：

```python
def build_targets(data, params, context):
    ...
```

入口必须读取系统提供的只读数据，并返回符合 `input_output_version` 的 `TargetWeights`。它不得直接下单、记账或写业务记录。`requirements.txt` 列出依赖。`README.md` 说明运行方法和已知限制。
"""
