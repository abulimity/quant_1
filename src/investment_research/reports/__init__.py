"""Traceable Markdown reports for investment research lines."""

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from investment_research.records import RecordService
from investment_research.storage import RecordError


def build_line_report(service: RecordService, line_id: str) -> dict[str, Any]:
    """Append a reproducible report built from saved records."""
    line = service.get(line_id)
    if line["kind"] != "strategy_line":
        raise RecordError("report target must be a strategy_line")
    versions = [item for item in service.list("strategy_version") if item["links"].get("line_id") == line_id]
    codes = [item for item in service.list("code_package") if item["links"].get("strategy_line_id") == line_id]
    code_ids = {item["id"] for item in codes}
    version_ids = {item["id"] for item in versions}
    experiments = [item for item in service.list("experiment") if item["links"].get("code_id") in code_ids]
    decisions = [item for item in service.list("decision") if item["links"].get("strategy_version_id") in version_ids]
    data_ids = {item["links"].get("data_version_id") for item in experiments}
    data_versions = [item for item in service.list("data_version") if item["id"] in data_ids]
    packages = service.list("information_package")
    assertions = service.list("assertion")
    policies = service.list("policy_version")

    source = {
        "line": line, "versions": versions, "codes": codes, "data_versions": data_versions,
        "experiments": experiments, "decisions": decisions, "policies": policies,
        "information_packages": packages, "assertions": assertions,
    }
    digest = hashlib.sha256(json.dumps(source, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")).hexdigest()
    generated_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    report = _render(source, digest, generated_at)
    report_id = service.new_id("report")
    relative = Path("reports") / "research_lines" / line_id / f"{report_id}.md"
    target = service.root / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        with target.open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(report)
    except OSError as exc:
        raise RecordError(f"cannot write report: {relative}") from exc
    record = service.create(
        "report", {"path": relative.as_posix(), "fingerprint": digest, "generated_at": generated_at},
        links={"strategy_line_id": line_id}, record_id=report_id, status="正式",
    )
    return {"path": relative.as_posix(), "fingerprint": digest, "generated_at": generated_at, "record": record}


def _render(source: dict[str, Any], digest: str, generated_at: str) -> str:
    line = source["line"]
    out = [f"# 研究线报告：{line['content'].get('name', line['id'])}", "", f"研究线编号：`{line['id']}`", f"生成时间：{generated_at}", f"报告指纹：`{digest}`", "", "## 假设与约束", "", f"假设：{line['content'].get('hypothesis', '未记录')}"]
    out.extend([f"- 约束 `{item['id']}`：{_json(item['content'])}" for item in source["policies"]] or ["- 尚无约束记录。"])
    out += ["", "## 信息与断言", ""]
    for item in source["information_packages"]:
        out.append(f"- 信息材料 `{item['id']}`：{_json(item['content'])}")
    for item in source["assertions"]:
        out.append(f"- 断言 `{item['id']}`（来源 `{item['links'].get('information_id')}`）：{_json(item['content'])}")
    if not source["information_packages"] and not source["assertions"]:
        out.append("尚无信息材料或断言。")
    out += ["", "## 策略版本", ""]
    if source["versions"]:
        for item in source["versions"]:
            out.append(f"- `{item['id']}` v{item.get('version', '?')}，状态：{item['status']}，内容：{_json(item['content'])}")
    else:
        out.append("尚无策略版本记录。")
    out += ["", "## 代码与数据", ""]
    for item in source["codes"]:
        out.append(f"- 代码包 `{item['id']}`：{_json(item['content'])}")
    for item in source["data_versions"]:
        out.append(f"- 数据版本 `{item['id']}`：{_json(item['content'])}")
    if not source["codes"] and not source["data_versions"]:
        out.append("尚无代码包或数据版本记录。")
    out += ["", "## 实验与评估", ""]
    if source["experiments"]:
        for item in source["experiments"]:
            content = item["content"]
            out.append(f"### `{item['id']}`（{content.get('state', item['status'])}）")
            out.append(f"- 代码：`{item['links'].get('code_id', '缺失')}`；数据：`{item['links'].get('data_version_id', '缺失')}`")
            if content.get("input_fingerprint"):
                out.append(f"- 输入指纹：`{content['input_fingerprint']}`")
            if content.get("outputs_summary"):
                out.append(f"- 评估：{_json(content['outputs_summary'].get('metrics', content['outputs_summary']))}")
            if content.get("error"):
                out.append(f"- 失败：{_json(content['error'])}")
            for name, path in content.get("paths", {}).items():
                label = {"errors": "错误产物", "outputs": "实验产物", "inputs": "实验输入"}.get(name, name)
                out.append(f"- {label}：`{path}`")
    else:
        out.append("尚无实验记录。")
    out += ["", "## 人工决定", ""]
    for item in source["decisions"]:
        out.append(
            f"- 决定 `{item['id']}`，策略版本 `{item['links'].get('strategy_version_id')}`："
            f"{item['content'].get('decision')}。理由：{item['content'].get('reason', '未记录')}。"
            f"证据：{item['content'].get('evidence', '未记录')}"
        )
    if not source["decisions"]:
        out.append("尚无人工决定。")
    out += ["", "## 下一步", "", "下一步由研究者根据上述记录决定。"]
    return "\n".join(out) + "\n"


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


__all__ = ["build_line_report"]
