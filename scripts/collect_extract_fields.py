"""从 27 份 extract 机械抽取对照表所需的字段。

只读 extract 与 manifest，不写任何文件。输出为 JSON 到 stdout，供人工核对后写文档。
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "docs" / "reports" / "manifest.json"
EXTRACTS = ROOT / "docs" / "reports" / "extracts"

PERF_LABELS = ("年化", "累计", "年内", "最大回撤", "年化波动", "夏普", "卡玛", "信息比率", "跟踪误差", "换手率", "胜率")


def section(lines: list[str], heading: str) -> list[str]:
    """取某个二级标题到下一个二级标题之间的行。"""
    out: list[str] = []
    inside = False
    for line in lines:
        if line.startswith("## "):
            inside = line.startswith(heading)
            continue
        if inside:
            out.append(line)
    return out


def table_rows(lines: list[str]) -> list[list[str]]:
    """把 markdown 表格的数据行拆成单元格。跳过表头与分隔行。"""
    rows = []
    for line in lines:
        s = line.strip()
        if not s.startswith("|") or s.count("|") < 2:
            continue
        if set(s) <= set("|-: "):
            continue
        cells = [c.strip() for c in s.strip("|").split("|")]
        rows.append(cells)
    return rows


def kv(rows: list[list[str]], key: str) -> str:
    for cells in rows:
        if len(cells) >= 2 and cells[0] == key:
            return cells[1]
    return ""


def parse_perf(lines: list[str]) -> dict:
    """第四节指标表：返回口径分布与关键数值。"""
    rows = table_rows(section(lines, "## 4"))
    if not rows:
        return {}
    header = rows[0]
    if "口径" not in header:
        return {}
    i_num, i_cal = header.index("数值"), header.index("口径")
    i_name = header.index("指标") if "指标" in header else 0
    by_caliber: dict[str, int] = {}
    portfolio_dd: list[tuple[str, str]] = []
    excess_dd: list[tuple[str, str]] = []
    for cells in rows[1:]:
        if len(cells) <= max(i_num, i_cal, i_name):
            continue
        cal, num, name = cells[i_cal], cells[i_num], cells[i_name]
        by_caliber[cal] = by_caliber.get(cal, 0) + 1
        if cal == "组合-最大回撤" and num not in ("原文为图，未能提取", "原文未披露"):
            portfolio_dd.append((name, num))
        if cal == "超额-最大回撤" and num not in ("原文为图，未能提取", "原文未披露"):
            excess_dd.append((name, num))
    return {
        "rows": len(rows) - 1,
        "calibers": dict(sorted(by_caliber.items(), key=lambda kv2: -kv2[1])),
        "portfolio_dd": portfolio_dd,
        "excess_dd": excess_dd,
        "chart_only": sum(1 for cells in rows[1:] if len(cells) > i_num and cells[i_num] == "原文为图，未能提取"),
    }


def parse_verdict(lines: list[str]) -> str:
    for line in section(lines, "## 6"):
        m = re.search(r"能否在 bt 框架复现[：:]\s*([^\s。，,]+)", line)
        if m:
            return m.group(1)
    return ""


def parse_confidence(lines: list[str]) -> str:
    for line in section(lines, "## 5"):
        m = re.match(r"\s*[-*+]\s*置信度[：:]\s*(\S+)", line)
        if m:
            return m.group(1)
    return ""


def parse_mappability(lines: list[str]) -> str:
    for line in section(lines, "## 5"):
        m = re.match(r"\s*[-*+]\s*A 股 ETF 可映射性[：:]\s*(.+)$", line)
        if m:
            return m.group(1).strip().rstrip("。")
    return ""


def parse_undisclosed_count(text: str) -> int:
    return len(re.findall("原文未披露", text))


def main() -> int:
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    out = []
    for rec in manifest["reports"]:
        path = ROOT / rec["extract_path"]
        text = path.read_text(encoding="utf-8")
        lines = text.splitlines()
        ident = table_rows(section(lines, "## 0"))
        back = table_rows(section(lines, "## 3"))
        out.append({
            "id": rec["id"],
            "code": rec["code"] or "-",
            "org": rec["org"],
            "date": rec["date"],
            "family": rec["family"],
            "pages": rec["pages"],
            "chars": rec["chars"],
            "analyst": kv(ident, "分析师"),
            "sample": kv(back, "样本期"),
            "freq": kv(back, "调仓频率"),
            "cost": kv(back, "成本假设"),
            "benchmark": kv(back, "基准"),
            "verdict": parse_verdict(lines),
            "confidence": parse_confidence(lines),
            "mappability": parse_mappability(lines),
            "perf": parse_perf(lines),
            "undisclosed": parse_undisclosed_count(text),
        })
    json.dump(out, sys.stdout, ensure_ascii=False, indent=1)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
