"""校验研报 extract 的八节结构、关键枚举与内容下限。

纪律：
- 只返回问题列表，不抛异常。文件不存在、读不动、不是 UTF-8，都归到问题列表。
- 八节标题按前缀匹配。标题后跟文字仍算存在，标题重复单独报一条。
- 围栏代码块内的行不算标题，也不算表格。整篇包在围栏里会因缺标题而失败。
- 「口径」列按表头文字定位，不写死列号。绩效表可能有 5 列或更多。
- 口径是两段式 `<归属>-<度量>`。归属只认 `组合` 与 `超额`。度量覆盖收益与风险两类。
- 骨架在不算通过。绩效表必须有数据行，数值不能为空，`原文为图，未能提取` 是合法数值。
- 空表、空单元格、`—`、`-`、`N/A`、`待定`、`未知`、`{占位}` 都算没写。只查必填单元格，不全局扫。
- 「未披露」只认紧邻的「原文」二字。`原文中未披露` 仍算裸的，Task 6 的指令会锁死这个写法。
- `check_all` 对缺失的 extract 文件报一条问题，对畸形 manifest 报一条总体问题，不抛异常。

用法：
    .venv\\Scripts\\python.exe scripts/check_report_extracts.py --strict
"""
from __future__ import annotations

import argparse
import json
import os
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

HEADING_IDENT = "## 0 识别"
HEADING_HYPOTHESIS = "## 1 投资假设"
HEADING_SIGNAL = "## 2 信号构造"
HEADING_BACKTEST = "## 3 回测设置"
HEADING_PERF = "## 4 绩效"
HEADING_PORTABILITY = "## 5 可移植性与风险"
HEADING_VERDICT = "## 6 复现判断"
HEADING_COMPLETENESS = "## 7 提取完整性"

# 口径是两段式 `<归属>-<度量>`，两段都是闭集。
# 归属决定这个数是组合的还是超额的，这是口径列存在的原因。
# 度量覆盖收益与风险两类指标，第四节要同时装二者。
CALIBER_OWNERS = ("组合", "超额")
CALIBER_MEASURES = (
    "年化",
    "累计",
    "最大回撤",
    "年化波动",
    "夏普",
    "卡玛",
    "信息比率",
    "跟踪误差",
    "换手率",
    "胜率",
    "年内",
)
CALIBER_SEPARATOR = "-"
CALIBER_SHAPE = f"{CALIBER_OWNERS[0]}-{CALIBER_MEASURES[0]}"

VERDICTS = {"能", "改造成能", "不能"}
CONFIDENCES = {"高", "中", "低"}

VERDICT_KEY = "能否在 bt 框架复现"
CONFIDENCE_KEY = "置信度"
CALIBER_HEADER = "口径"
VALUE_HEADER = "数值"
SIGNAL_HEADER = "信号"

# 图表数字的唯一合法写法，计划里已固定，不当作占位符。
CHART_NOTE = "原文为图，未能提取"

# §0 与 §3 的表格下限：行数与必填键。
KV_SECTIONS = (
    (HEADING_IDENT, 3, ("机构", "发布日期", "报告ID")),
    (HEADING_BACKTEST, 3, ("样本期", "调仓频率", "成本假设")),
)

COMPLETENESS_ITEMS = ("来自正文", "来自图表（未提取）", "原文未披露")

# §2 表下的两行散文。它们在表格之外，`_is_placeholder_cell` 扫不到，
# 所以字面 `N`、`M`、`待定` 能一路过关。这里按标签单独校验取值。
SIGNAL_PROSE_LABELS = ("因子总数", "其中计入风控层的")
SIGNAL_PROSE_UNDISCLOSED = "原文未披露"
SIGNAL_PROSE_ESCAPE = "无法"
SIGNAL_PROSE_PLACEHOLDERS = (
    "",
    "-",
    "—",
    "–",
    "N/A",
    "n/a",
    "NA",
    "待定",
    "待补",
    "未知",
    "未披露",
)
# 单个拉丁字母（含 N、M）就是没填。只认单字符，`A 股` 这类正文不误伤。
SIGNAL_PROSE_LETTER_RE = re.compile(r"^[A-Za-z]$")
# 取值到句子结束或下一个标签为止。
SIGNAL_PROSE_STOP = "。"

# 全局占位符，出现在任何位置都报。
PLACEHOLDER_WORDS = ("TODO", "TBD", "待补")

# 必填单元格里的占位符。只查必填单元格，避免把 §2 备注列的 `-` 当问题。
PLACEHOLDER_CELLS = {"", "—", "–", "-", "N/A", "n/a", "待定", "未知"}

EMPHASIS_CHARS = "*`"
BARE_MARK = "未披露"
MARK_OK_PREFIX = "原文"
TRAILING_PUNCT = "。.，"

FENCE_MARKS = ("```", "~~~")
SEPARATOR_RE = re.compile(r"^[\s|:-]+$")

# 行首 bullet 符。标签前面可能带这些符号。
BULLET_CHARS = "-*+ \t"
# 标签前允许出现的行首符，比对前先剥掉。
LABEL_LEAD_CHARS = "-*+` \t"
# 键之后只允许这些字符紧接，否则说明键只是句子里的一部分。
LABEL_STOP_CHARS = "：:| \t"


def _heading_of(line: str) -> str | None:
    """返回该行命中的规范标题，未命中返回 None。按前缀匹配。"""
    for heading in HEADINGS:
        if line.startswith(heading):
            return heading
    return None


def _fence_mask(lines: list[str]) -> list[bool]:
    """标记围栏代码块内的行，含围栏标记行自身。"""
    mask: list[bool] = []
    inside = False
    for line in lines:
        body = line.strip()
        if body.startswith(FENCE_MARKS):
            mask.append(True)
            inside = not inside
            continue
        mask.append(inside)
    return mask


def _read_text(path: Path) -> tuple[str | None, str | None]:
    """读 UTF-8 文本。失败时返回 `(None, 问题描述)`。"""
    try:
        return Path(path).read_text(encoding="utf-8"), None
    except UnicodeDecodeError as exc:
        return None, f"读取失败：文件不是合法 UTF-8（{exc}）"
    except OSError as exc:
        return None, f"读取失败：{type(exc).__name__}: {exc}"


def _sections(
    lines: list[str], mask: list[bool]
) -> tuple[dict[str, list[tuple[int, str]]], list[tuple[int, str, str]]]:
    """按二级标题切段。返回 `(段落表, 未知标题列表)`。

    段落表的值是 `(行号, 原文)`，含标题行自身。围栏内的行两个返回值都不收。
    未知标题列表的元素是 `(行号, 原文, 所在段落)`。
    """
    sections: dict[str, list[tuple[int, str]]] = {}
    unknown: list[tuple[int, str, str]] = []
    current: str | None = None
    for index, line in enumerate(lines):
        lineno = index + 1
        if mask[index]:
            continue
        heading = _heading_of(line)
        if heading is not None:
            current = heading
            sections.setdefault(heading, []).append((lineno, line))
            continue
        if line.strip().startswith("## "):
            if current is not None:
                unknown.append((lineno, line.strip(), current))
            current = None
            continue
        if current is not None:
            sections[current].append((lineno, line))
    return sections, unknown


def _strip_emphasis(text: str) -> str:
    """剥掉 Markdown 强调符与反引号，避免 `**中**` 被当成非法值。"""
    return text.strip().strip(EMPHASIS_CHARS).strip()


def _cells(line: str) -> list[str]:
    return [_strip_emphasis(cell) for cell in line.strip().strip("|").split("|")]


def _is_separator(line: str) -> bool:
    """表格分隔行，例如 `|---|---|` 或 `|:---|---:|`。"""
    body = line.strip()
    return bool(body) and body.startswith("|") and bool(SEPARATOR_RE.match(body)) and "-" in body


def _is_placeholder_cell(value: str) -> bool:
    """必填单元格是否等于没写。空、短横线、N/A、待定、`{占位}` 都算没写。"""
    cell = _strip_emphasis(value)
    if cell in PLACEHOLDER_CELLS:
        return True
    if cell.upper() in {"N/A", "NA", "TODO", "TBD"}:
        return True
    return cell.startswith("{") and cell.endswith("}")


def _first_table(
    section: list[tuple[int, str]],
) -> tuple[list[str], list[tuple[int, str]]] | None:
    """取段落里第一张表。返回 `(表头, 数据行)`，找不到返回 None。"""
    rows = [(lineno, line) for lineno, line in section if line.strip().startswith("|")]
    for i in range(len(rows) - 1):
        if _is_separator(rows[i + 1][1]):
            header = _cells(rows[i][1])
            data = [(n, l) for n, l in rows[i + 2 :] if not _is_separator(l)]
            return header, data
    return None


def _check_headings(lines: list[str], mask: list[bool]) -> list[str]:
    """检查八节是否齐全、是否重复、是否按序。"""
    problems: list[str] = []
    seen_order: list[str] = []
    for index, line in enumerate(lines):
        if mask[index]:
            continue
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


def _check_unknown_in_perf(unknown: list[tuple[int, str, str]]) -> list[str]:
    """绩效表被未知标题截断时要点名，不能静默少查一张表。"""
    problems: list[str] = []
    for lineno, text, where in unknown:
        if where == HEADING_PERF:
            problems.append(f"「{HEADING_PERF}」内出现未知标题，绩效表可能被截断")
        else:
            problems.append(f"「{where}」第 {lineno} 行出现未知标题「{text}」，该节可能被截断")
    return problems


def _caliber_problem(value: str) -> str | None:
    """口径值不合法时返回说明，合法返回 None。

    合法形态是 `<归属>-<度量>`。两段都必须在闭集里，都不得为空。
    """
    if CALIBER_SEPARATOR not in value:
        return f"口径值「{value}」缺少归属或度量，期望形如 {CALIBER_SHAPE}"
    owner, _, measure = value.partition(CALIBER_SEPARATOR)
    if not owner:
        return f"口径值「{value}」的归属为空，期望形如 {CALIBER_SHAPE}"
    if not measure:
        return f"口径值「{value}」的度量为空，期望形如 {CALIBER_SHAPE}"
    if owner not in CALIBER_OWNERS:
        return f"口径值「{value}」的归属「{owner}」应为 {' 或 '.join(CALIBER_OWNERS)}"
    if measure not in CALIBER_MEASURES:
        return (
            f"口径值「{value}」的度量「{measure}」不在闭集内，"
            f"可选 {'、'.join(CALIBER_MEASURES)}"
        )
    return None


def _check_perf_table(section: list[tuple[int, str]]) -> list[str]:
    """绩效表逐行校验：表要有数据行，数值要写，口径要合两段式形态。"""
    table = _first_table(section)
    if table is None:
        return [f"「{HEADING_PERF}」表缺少「{CALIBER_HEADER}」列"]
    header, data = table
    if CALIBER_HEADER not in header:
        return [f"「{HEADING_PERF}」表缺少「{CALIBER_HEADER}」列"]
    caliber_at = header.index(CALIBER_HEADER)

    problems: list[str] = []
    value_at = header.index(VALUE_HEADER) if VALUE_HEADER in header else None
    if value_at is None:
        problems.append(f"「{HEADING_PERF}」表缺少「{VALUE_HEADER}」列")

    if not data:
        problems.append(f"「{HEADING_PERF}」表没有数据行")
        return problems

    for lineno, line in data:
        cells = _cells(line)
        if value_at is not None:
            value = cells[value_at] if value_at < len(cells) else ""
            if value != CHART_NOTE and _is_placeholder_cell(value):
                problems.append(f"「{HEADING_PERF}」第 {lineno} 行数值为空")
        caliber = cells[caliber_at] if caliber_at < len(cells) else ""
        if _is_placeholder_cell(caliber):
            problems.append(f"「{HEADING_PERF}」第 {lineno} 行缺少口径值")
            continue
        detail = _caliber_problem(caliber)
        if detail is not None:
            problems.append(f"「{HEADING_PERF}」第 {lineno} 行{detail}")
    return problems


def _check_kv_table(
    section: list[tuple[int, str]], heading: str, min_rows: int, required: tuple[str, ...]
) -> list[str]:
    """两列键值表的下限：多少行有内容，哪几个键必须非空。"""
    table = _first_table(section)
    if table is None:
        return [f"「{heading}」缺少表格"]
    _, data = table
    filled = 0
    pairs: dict[str, list[str]] = {}
    for _, line in data:
        cells = _cells(line)
        key = cells[0] if cells else ""
        value = cells[1] if len(cells) > 1 else ""
        if key:
            pairs.setdefault(key, []).append(value)
        if not _is_placeholder_cell(value):
            filled += 1

    problems: list[str] = []
    if filled < min_rows:
        problems.append(f"「{heading}」至少需要 {min_rows} 行有内容，当前 {filled} 行")
    for key in required:
        values = pairs.get(key)
        if values is None:
            problems.append(f"「{heading}」缺少必填项「{key}」")
        elif all(_is_placeholder_cell(value) for value in values):
            problems.append(f"「{heading}」必填项「{key}」的值为空")
    return problems


def _check_signal_table(section: list[tuple[int, str]]) -> list[str]:
    """信号表至少一行数据行，且每行「信号」列非空。"""
    table = _first_table(section)
    if table is None:
        return [f"「{HEADING_SIGNAL}」缺少表格"]
    header, data = table
    if SIGNAL_HEADER not in header:
        return [f"「{HEADING_SIGNAL}」表缺少「{SIGNAL_HEADER}」列"]
    if not data:
        return [f"「{HEADING_SIGNAL}」表没有数据行"]
    signal_at = header.index(SIGNAL_HEADER)
    problems: list[str] = []
    for lineno, line in data:
        cells = _cells(line)
        value = cells[signal_at] if signal_at < len(cells) else ""
        if _is_placeholder_cell(value):
            problems.append(f"「{HEADING_SIGNAL}」第 {lineno} 行信号为空")
    return problems


def _check_signal_prose(section: list[tuple[int, str]]) -> list[str]:
    """§2 表下的散文行也要校验取值，不能被字面占位符蒙混。

    这两行在表格之外，`_is_placeholder_cell` 只看单元格，扫不到它们。
    计划里原本写 `因子总数：N`，照抄计划的子 agent 会把 `N` 带进产物。
    """
    problems: list[str] = []
    for lineno, line in section:
        for label in SIGNAL_PROSE_LABELS:
            start = line.find(label)
            if start < 0:
                continue
            rest = line[start + len(label) :]
            if not rest.lstrip().startswith(("：", ":")):
                continue
            detail = _signal_prose_problem(_signal_prose_value(rest))
            if detail is not None:
                problems.append(f"「{HEADING_SIGNAL}」第 {lineno} 行 {label}{detail}")
    return problems


def _signal_prose_value(rest: str) -> str:
    """取标签冒号之后的取值，截到句号或下一个标签为止。"""
    body = rest.lstrip()
    body = body[1:] if body[:1] in ("：", ":") else body
    cut = len(body)
    for stop in (SIGNAL_PROSE_STOP,) + tuple(f"{label}：" for label in SIGNAL_PROSE_LABELS):
        index = body.find(stop)
        if index >= 0:
            cut = min(cut, index)
    return _strip_emphasis(body[:cut])


def _signal_prose_problem(value: str) -> str | None:
    """取值合法返回 None。只认数字、原文未披露、含「无法」的说明。"""
    if not value:
        return " 的值为空，填数字或「原文未披露」"
    if value == SIGNAL_PROSE_UNDISCLOSED:
        return None
    if SIGNAL_PROSE_ESCAPE in value:
        return None
    if value[:1].isdigit():
        return None
    if SIGNAL_PROSE_LETTER_RE.match(value):
        return f" 的取值「{value}」是字面占位符，填数字或「原文未披露」"
    if value in SIGNAL_PROSE_PLACEHOLDERS or value.lower() in ("n/a", "na"):
        return f" 的取值「{value}」是占位符，填数字或「原文未披露」"
    return f" 的取值「{value}」不是数字、也不是「原文未披露」，请给出计数或说明无法确定"


def _check_prose(section: list[tuple[int, str]], heading: str) -> list[str]:
    """段落至少要有一行实词，不能只剩标题。"""
    for index, (_, line) in enumerate(section):
        if index == 0:
            continue
        body = _strip_emphasis(line)
        if body and not _is_placeholder_cell(body):
            return []
    return [f"「{heading}」没有任何内容"]


def _check_completeness(section: list[tuple[int, str]]) -> list[str]:
    """§7 三个 bullet 的值都必须非空。标签允许带强调符，前置符认三种。"""
    problems: list[str] = []
    for key in COMPLETENESS_ITEMS:
        values: list[str | None] = []
        for _, line in section:
            body = line.strip().lstrip(BULLET_CHARS)
            label = _plain(body).lstrip()
            if not label.startswith(key):
                continue
            rest = label[len(key) :].lstrip()
            if rest and rest[0] not in LABEL_STOP_CHARS:
                continue
            values.append(_value_after_colon(body))
        if not values:
            problems.append(f"「{HEADING_COMPLETENESS}」缺少「{key}」项")
        elif all(v is None or _is_placeholder_cell(v) for v in values):
            problems.append(f"「{HEADING_COMPLETENESS}」的「{key}」值为空")
    return problems


def _value_after_colon(line: str) -> str | None:
    """取第一个冒号之后的内容，去空白、强调符与尾部标点。中英文冒号都接。"""
    positions = [idx for idx in (line.find("："), line.find(":")) if idx >= 0]
    if not positions:
        return None
    value = _strip_emphasis(line[min(positions) + 1 :])
    while value and value[-1] in TRAILING_PUNCT:
        value = _strip_emphasis(value[:-1])
    return value


def _plain(text: str) -> str:
    """去掉全部 Markdown 强调符与反引号，只留文字，用于标签比对。"""
    plain = text
    for char in EMPHASIS_CHARS:
        plain = plain.replace(char, "")
    return plain


def _label_value(line: str, key: str) -> tuple[bool, str | None]:
    """键在行首标签位时返回 `(True, 值)`，否则 `(False, None)`。

    行中间出现的键不算标签。例如 `- 审计补充风险：原文未给出置信度…`
    里的「置信度」在句子中间，不能当成取值的标签行。
    表格形态 `| 置信度 | 中 |` 的标签是第 1 个单元格。
    行首的 bullet 符、强调符、反引号、空白先剥掉。
    """
    body = line.strip()
    if body.startswith("|"):
        cells = _cells(body)
        if not cells or cells[0] != key:
            return False, None
        return True, cells[1] if len(cells) > 1 else None

    label = _plain(body.lstrip(LABEL_LEAD_CHARS)).lstrip()
    if not label.startswith(key):
        return False, None
    rest = label[len(key) :].lstrip()
    if rest and rest[0] not in LABEL_STOP_CHARS:
        return False, None
    return True, _value_after_colon(body)


def _check_enum_lines(
    section: list[tuple[int, str]],
    key: str,
    allowed: set[str],
    where: str,
) -> list[str]:
    """只校验键在行首标签位的行。取值互相矛盾时单独报一条。"""
    hits = [(lineno, line) for lineno, line in section if _label_value(line, key)[0]]
    if not hits:
        return [f"「{where}」缺少「{key}」行"]

    problems: list[str] = []
    seen: list[str] = []
    for lineno, line in hits:
        _, value = _label_value(line, key)
        if value is not None:
            seen.append(value)
        if value in allowed:
            continue
        shown = value if value is not None else ""
        problems.append(
            f"「{where}」第 {lineno} 行 {key} 取值「{shown}」不在枚举内，"
            f"可选 {'、'.join(sorted(allowed))}"
        )

    distinct: list[str] = []
    for value in seen:
        if value not in distinct:
            distinct.append(value)
    if len(distinct) > 1:
        problems.append(
            f"「{where}」{key} 出现互相矛盾的取值：" + "、".join(distinct)
        )
    return problems


def _check_placeholders(lines: list[str]) -> list[str]:
    problems: list[str] = []
    for lineno, line in enumerate(lines, start=1):
        lowered = line.lower()
        for word in PLACEHOLDER_WORDS:
            if word.lower() in lowered:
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
                problems.append(f"第 {lineno} 行出现裸的「未披露」（应写「原文未披露」）")
            start = idx + len(BARE_MARK)
    return problems


def check_file(path: Path) -> list[str]:
    """校验单个 extract 文件。返回问题列表，空列表表示通过。"""
    text, error = _read_text(path)
    if error is not None:
        return [error]
    lines = (text or "").splitlines()
    mask = _fence_mask(lines)
    sections, unknown = _sections(lines, mask)

    problems: list[str] = []
    problems.extend(_check_headings(lines, mask))
    problems.extend(_check_unknown_in_perf(unknown))

    for heading, min_rows, required in KV_SECTIONS:
        if heading in sections:
            problems.extend(_check_kv_table(sections[heading], heading, min_rows, required))

    if HEADING_HYPOTHESIS in sections:
        problems.extend(_check_prose(sections[HEADING_HYPOTHESIS], HEADING_HYPOTHESIS))
    if HEADING_SIGNAL in sections:
        problems.extend(_check_signal_table(sections[HEADING_SIGNAL]))
        problems.extend(_check_signal_prose(sections[HEADING_SIGNAL]))
    if HEADING_PERF in sections:
        problems.extend(_check_perf_table(sections[HEADING_PERF]))
    if HEADING_VERDICT in sections:
        problems.extend(
            _check_enum_lines(
                sections[HEADING_VERDICT], VERDICT_KEY, VERDICTS, HEADING_VERDICT[3:]
            )
        )
    if HEADING_PORTABILITY in sections:
        problems.extend(
            _check_enum_lines(
                sections[HEADING_PORTABILITY],
                CONFIDENCE_KEY,
                CONFIDENCES,
                HEADING_PORTABILITY[3:],
            )
        )
    if HEADING_COMPLETENESS in sections:
        problems.extend(_check_completeness(sections[HEADING_COMPLETENESS]))

    problems.extend(_check_placeholders(lines))
    problems.extend(_check_bare_undisclosed(lines))
    return problems


def _resolve(root: Path, value: str) -> Path:
    """manifest 存仓库相对路径，测试里可能是绝对路径，两种都接。"""
    path = Path(value)
    return path if path.is_absolute() else Path(root) / path


def _load_manifest(root: Path) -> tuple[dict | None, list[str]]:
    """读 manifest 并校验形状。第二个返回值非空表示整份不可用。"""
    path = root / "docs" / "reports" / "manifest.json"
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None, [f"缺少 manifest 文件: {path}"]
    except (OSError, ValueError) as exc:
        return None, [f"读取 manifest 失败: {type(exc).__name__}: {exc}"]

    try:
        manifest = json.loads(raw)
    except ValueError as exc:
        return None, [f"manifest 不是合法 JSON: {exc}"]

    if not isinstance(manifest, dict):
        return None, [f"manifest 顶层不是对象，实际是 {type(manifest).__name__}"]
    reports = manifest.get("reports")
    if reports is None:
        return None, ["manifest 缺少 reports 字段"]
    if not isinstance(reports, list):
        return None, [f"manifest 的 reports 不是列表，实际是 {type(reports).__name__}"]
    if not reports:
        return None, ["manifest 没有记录"]
    return manifest, []


def check_all(root: Path) -> dict[str, list[str]]:
    """按 manifest 校验全部篇目。键是 id，缺失的文件与畸形条目都留一条问题。"""
    root = Path(root)
    manifest, fatal = _load_manifest(root)
    if manifest is None:
        return {"manifest": fatal}

    results: dict[str, list[str]] = {}
    structure: list[str] = []
    for index, report in enumerate(manifest["reports"], start=1):
        if not isinstance(report, dict):
            structure.append(f"manifest 第 {index} 条不是对象")
            continue
        rid = report.get("id")
        key = str(rid) if rid not in (None, "") else f"第{index}条"
        value = report.get("extract_path")
        if not isinstance(value, (str, os.PathLike)) or not str(value).strip():
            results[key] = [f"extract_path 不是有效路径: {value!r}"]
            continue
        path = _resolve(root, str(value))
        if not path.is_file():
            results[key] = [f"缺少 extract 文件: {path}"]
        else:
            results[key] = check_file(path)

    if structure:
        results["manifest"] = structure
    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="校验研报 extract 的八节结构与内容下限")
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
        print(f"共 {len(results)} 项，{failed} 项有问题，合计 {total} 条")
        return 1 if args.strict else 0
    print(f"共 {len(results)} 项，全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
