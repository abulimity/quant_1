"""校验研报 extract 的八节结构与关键枚举。

纪律：
- 只返回问题列表，不抛异常。文件不存在、读不动、不是 UTF-8，都归到问题列表。
- 八节标题按前缀匹配。标题后跟文字仍算存在，标题重复单独报一条。
- 「口径」列按表头文字定位，不写死列号。绩效表可能有 5 列或更多。
- 「未披露」只认紧邻的「原文」二字。`原文中未披露` 仍算裸的，Task 6 的指令会锁死这个写法。
- `check_all` 对缺失的 extract 文件报一条问题，不静默跳过。

用法：
    .venv\\Scripts\\python.exe scripts/check_report_extracts.py --strict
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

HEADINGS = [
    "## 0 识别",
    "## 1 投资假设",
    "## 2 信号构造",
    "## 3 回测设置",
    "## 4 绩效",
    "## 5 可移植性与风险",
    "## 6 复现判断",
    "## 7 提取完整性",
]

HEADING_PERF = "## 4 绩效"
HEADING_PORTABILITY = "## 5 可移植性与风险"
HEADING_VERDICT = "## 6 复现判断"

CALIBERS = {"组合-年化", "组合-累计", "超额-年化", "超额-累计", "年内"}
VERDICTS = {"能", "改造成能", "不能"}
CONFIDENCES = {"高", "中", "低"}

VERDICT_KEY = "能否在 bt 框架复现"
CONFIDENCE_KEY = "置信度"
CALIBER_HEADER = "口径"

PLACEHOLDER_WORDS = ("TODO", "TBD", "待补")
BARE_MARK = "未披露"
MARK_OK_PREFIX = "原文"
TRAILING_PUNCT = "。.，"

SEPARATOR_RE = re.compile(r"^[\s|:-]+$")


def _heading_of(line: str) -> str | None:
    """返回该行命中的规范标题，未命中返回 None。按前缀匹配。"""
    for heading in HEADINGS:
        if line.startswith(heading):
            return heading
    return None


def _read_text(path: Path) -> tuple[str | None, str | None]:
    """读 UTF-8 文本。失败时返回 `(None, 问题描述)`。"""
    try:
        return Path(path).read_text(encoding="utf-8"), None
    except UnicodeDecodeError as exc:
        return None, f"读取失败：文件不是合法 UTF-8（{exc}）"
    except OSError as exc:
        return None, f"读取失败：{type(exc).__name__}: {exc}"


def _sections(lines: list[str]) -> dict[str, list[tuple[int, str]]]:
    """按二级标题切段。值是 `(行号, 原文)` 列表，含标题行自身。"""
    sections: dict[str, list[tuple[int, str]]] = {}
    current: str | None = None
    for lineno, line in enumerate(lines, start=1):
        heading = _heading_of(line)
        if heading is not None:
            current = heading
            sections.setdefault(heading, []).append((lineno, line))
            continue
        if line.strip().startswith("## "):
            current = None
            continue
        if current is not None:
            sections[current].append((lineno, line))
    return sections


def _cells(line: str) -> list[str]:
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def _is_separator(line: str) -> bool:
    """表格分隔行，例如 `|---|---|` 或 `|:---|---:|`。"""
    body = line.strip()
    return bool(body) and body.startswith("|") and bool(SEPARATOR_RE.match(body)) and "-" in body


def _check_headings(lines: list[str]) -> list[str]:
    """检查八节是否齐全、是否重复、是否按序。"""
    problems: list[str] = []
    seen_order: list[str] = []
    for line in lines:
        heading = _heading_of(line)
        if heading is not None:
            seen_order.append(heading)

    for heading in HEADINGS:
        count = seen_order.count(heading)
        if count == 0:
            problems.append(f"缺少标题：{heading}")
        elif count > 1:
            problems.append(f"标题重复 {count} 次：{heading}")

    present = [h for h in HEADINGS if h in seen_order]
    deduped: list[str] = []
    for heading in seen_order:
        if heading not in deduped:
            deduped.append(heading)
    if deduped != present:
        problems.append(
            "标题顺序错误，应为 " + " → ".join(present) + "，实际为 " + " → ".join(deduped)
        )
    return problems


def _check_calibers(section: list[tuple[int, str]]) -> list[str]:
    """绩效表逐行校验口径列。列号来自 `口径` 表头。"""
    rows = [(lineno, line) for lineno, line in section if line.strip().startswith("|")]
    header_at = None
    header_cells: list[str] = []
    for i, (_, line) in enumerate(rows[:-1]):
        if _is_separator(rows[i + 1][1]):
            header_at = i
            header_cells = _cells(line)
            break
    if header_at is None:
        return [f"「{HEADING_PERF}」表缺少「{CALIBER_HEADER}」列"]

    if CALIBER_HEADER not in header_cells:
        return [f"「{HEADING_PERF}」表缺少「{CALIBER_HEADER}」列"]
    index = header_cells.index(CALIBER_HEADER)

    problems: list[str] = []
    for lineno, line in rows[header_at + 2 :]:
        if _is_separator(line):
            continue
        cells = _cells(line)
        if index >= len(cells) or not cells[index]:
            problems.append(f"「{HEADING_PERF}」第 {lineno} 行缺少口径值")
            continue
        value = cells[index]
        if value not in CALIBERS:
            problems.append(
                f"「{HEADING_PERF}」第 {lineno} 行口径值「{value}」不在枚举内"
            )
    return problems


def _value_after_colon(line: str) -> str | None:
    """取第一个冒号之后的内容，去空白并去尾部标点。中英文冒号都接。"""
    positions = [idx for idx in (line.find("："), line.find(":")) if idx >= 0]
    if not positions:
        return None
    raw = line[min(positions) + 1 :]
    value = raw.strip()
    while value and value[-1] in TRAILING_PUNCT:
        value = value[:-1].strip()
    return value


def _check_enum_line(
    section: list[tuple[int, str]],
    key: str,
    allowed: set[str],
    where: str,
) -> list[str]:
    """在指定段落里找关键行，校验冒号后的取值。"""
    for lineno, line in section:
        if key not in line:
            continue
        value = _value_after_colon(line)
        if value in allowed:
            return []
        shown = value if value is not None else ""
        return [f"「{where}」{key}取值「{shown}」不在枚举内，可选 {'、'.join(sorted(allowed))}"]
    return [f"「{where}」缺少「{key}」行"]


def _check_placeholders(lines: list[str]) -> list[str]:
    problems: list[str] = []
    for lineno, line in enumerate(lines, start=1):
        lowered = line.lower()
        for word in PLACEHOLDER_WORDS:
            token = word.lower()
            if token in lowered:
                problems.append(f"第 {lineno} 行出现占位符 {word}")
    return problems


def _check_bare_undisclosed(lines: list[str]) -> list[str]:
    """任何「未披露」都必须紧跟在「原文」后面。"""
    problems: list[str] = []
    for lineno, line in enumerate(lines, start=1):
        start = 0
        while True:
            idx = line.find(BARE_MARK, start)
            if idx < 0:
                break
            if line[max(0, idx - len(MARK_OK_PREFIX)) : idx] != MARK_OK_PREFIX:
                problems.append(
                    f"第 {lineno} 行出现裸的「未披露」（应写「原文未披露」）"
                )
            start = idx + len(BARE_MARK)
    return problems


def check_file(path: Path) -> list[str]:
    """校验单个 extract 文件。返回问题列表，空列表表示通过。"""
    text, error = _read_text(path)
    if error is not None:
        return [error]
    lines = (text or "").splitlines()
    sections = _sections(lines)

    problems: list[str] = []
    problems.extend(_check_headings(lines))

    if HEADING_PERF in sections:
        problems.extend(_check_calibers(sections[HEADING_PERF]))
    if HEADING_VERDICT in sections:
        problems.extend(
            _check_enum_line(sections[HEADING_VERDICT], VERDICT_KEY, VERDICTS, HEADING_VERDICT[3:])
        )
    if HEADING_PORTABILITY in sections:
        problems.extend(
            _check_enum_line(
                sections[HEADING_PORTABILITY], CONFIDENCE_KEY, CONFIDENCES, HEADING_PORTABILITY[3:]
            )
        )
    problems.extend(_check_placeholders(lines))
    problems.extend(_check_bare_undisclosed(lines))
    return problems


def _resolve(root: Path, value: str | Path) -> Path:
    """manifest 存仓库相对路径，测试里可能是绝对路径，两种都接。"""
    path = Path(value)
    return path if path.is_absolute() else Path(root) / path


def check_all(root: Path) -> dict[str, list[str]]:
    """按 manifest 校验全部篇目。键是 id，缺失的 extract 也留一条问题。"""
    root = Path(root)
    manifest_path = root / "docs" / "reports" / "manifest.json"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"manifest": [f"缺少 manifest 文件: {manifest_path}"]}
    except (OSError, json.JSONDecodeError) as exc:
        return {"manifest": [f"读取 manifest 失败: {type(exc).__name__}: {exc}"]}

    results: dict[str, list[str]] = {}
    for report in manifest.get("reports", []):
        rid = str(report.get("id"))
        path = _resolve(root, report.get("extract_path", ""))
        if not path.is_file():
            results[rid] = [f"缺少 extract 文件: {path}"]
        else:
            results[rid] = check_file(path)
    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="校验研报 extract 的八节结构与关键枚举")
    parser.add_argument("--root", default=".", help="仓库根目录（默认当前目录）")
    parser.add_argument("--strict", action="store_true", help="有任何问题就以退出码 1 结束")
    args = parser.parse_args(argv)

    root = Path(args.root).resolve()
    results = check_all(root)
    failed = 0
    total = 0
    for rid, problems in results.items():
        if not problems:
            print(f"[{rid}] 通过")
            continue
        failed += 1
        total += len(problems)
        print(f"[{rid}] 有问题")
        for problem in problems:
            print(f"  - {problem}")

    if failed:
        print(f"共 {len(results)} 篇，{failed} 篇有问题，合计 {total} 条")
        return 1 if args.strict else 0
    print(f"共 {len(results)} 篇，全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
