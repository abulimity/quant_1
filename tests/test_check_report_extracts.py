"""check_report_extracts 的校验规则测试（Task 4）。

纪律：
- 全程离线，只写 tmp_path，不碰真实 docs/reports/。
- 校验器只返回问题，不抛异常。空文件、非 UTF-8 文件、畸形 manifest 都归到问题列表。
- 「口径」列按表头文字定位，不写死列号。真实 extract 的绩效表可能有 5 列。
- 骨架在不算通过。绩效表要有数据行，数值要写，模板空表不算成品。
- 「未披露」只认紧邻的「原文」二字。`原文中未披露` 也算裸的。
- 标题按固定八条前缀匹配，允许标题后跟文字。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import check_report_extracts  # noqa: E402

CHART_NOTE = "原文为图，未能提取"

GOOD = """# A01 标题

## 0 识别
| 项 | 值 |
|---|---|
| 机构 | 中信证券 |
| 发布日期 | 2025-11-27 |
| 报告ID | 8866383 |
| 页数 | 2 |

## 1 投资假设
一句话。

## 2 信号构造
| 信号 | 定义 | 窗口 | 数据来源 | 需未来数据 | 备注 |
|---|---|---|---|---|---|
| t | d | 120d | Wind | 否 | - |

## 3 回测设置
| 项 | 值 |
|---|---|
| 样本期 | 2012-2025 |
| 调仓频率 | 月度 |
| 成本假设 | 计入 |

## 4 绩效
| 指标 | 数值 | 口径 | 出处 |
|---|---|---|---|
| 年化 | 8.97% | 组合-年化 | p3 |

## 5 可移植性与风险
- A 股 ETF 可映射性：可
- 数据可得性：Wind
- 原文自认风险：无
- 审计补充风险：无
- 置信度：中

## 6 复现判断
能否在 bt 框架复现：改造成能。
理由：需补指数数据。

## 7 提取完整性
- 来自正文：全部
- 来自图表（未提取）：无
- 原文未披露：换手率
"""

# 计划里的模板，只有表头没有数据。原样复制就是失败样例。
TEMPLATE_EMPTY = """# {code} {标题}

## 0 识别
| 项 | 值 |
|---|---|
| 机构 | |
| 分析师 | |
| 发布日期 | |
| 页数 | |
| 报告ID | |
| 策略族 | |
| 原始PDF | docs/reports/pdf/{id}.pdf |

## 1 投资假设
一句话。它赌的是什么。

## 2 信号构造
| 信号 | 定义 | 窗口 | 数据来源 | 需未来数据 | 备注 |
|---|---|---|---|---|---|

因子总数：待补。其中计入风控层的：待补。

## 3 回测设置
| 项 | 值 |
|---|---|
| 样本期 |  |
| 样本内外划分 |  |
| 调仓频率 |  |
| 持仓数量 |  |
| 权重方式 |  |
| 成本假设 |  |
| 基准 |  |
| 其他约定 |  |

## 4 绩效
| 指标 | 数值 | 口径 | 出处 |
|---|---|---|---|

## 5 可移植性与风险
- A 股 ETF 可映射性：
- 数据可得性：
- 原文自认风险：
- 审计补充风险：
- 置信度：中

## 6 复现判断
能否在 bt 框架复现：能。
理由：—

## 7 提取完整性
- 来自正文：
- 来自图表（未提取）：
- 原文未披露：
"""

TABLE4 = """## 4 绩效
| 指标 | 数值 | 口径 | 出处 |
|---|---|---|---|
| 年化 | 8.97% | 组合-年化 | p3 |
"""

TABLE4_FIVE_COLS = """## 4 绩效
| 指标 | 数值 | 出处 | 口径 | 备注 |
|---|---|---|---|---|
| 年化 | 8.97% | p3 | 组合-年化 | 重点 |
"""

TABLE4_NO_CALIBER = """## 4 绩效
| 指标 | 数值 | 出处 |
|---|---|---|
| 年化 | 8.97% | p3 |
"""

TABLE4_NO_ROWS = """## 4 绩效
| 指标 | 数值 | 口径 | 出处 |
|---|---|---|---|
"""


def _write(tmp_path, text, name="x.md"):
    p = tmp_path / name
    p.write_text(text, encoding="utf-8")
    return p


def _ignore(tmp_path, text):
    return check_report_extracts.check_file(_write(tmp_path, text))


def _swap_lines(text, first, second):
    lines = text.splitlines(keepends=True)
    i = lines.index(first + "\n")
    j = lines.index(second + "\n")
    lines[i], lines[j] = lines[j], lines[i]
    return "".join(lines)


# ---------------------------------------------------------------- 基础六条


def test_good_file_passes(tmp_path):
    assert _ignore(tmp_path, GOOD) == []


def test_missing_section_reported(tmp_path):
    bad = GOOD.replace("## 6 复现判断", "## 6 别的")
    assert any("6 复现判断" in p for p in _ignore(tmp_path, bad))


def test_bad_caliber_reported(tmp_path):
    bad = GOOD.replace("| 8.97% | 组合-年化 |", "| 8.97% | 年化 |")
    assert any("口径" in p for p in _ignore(tmp_path, bad))


def test_todo_reported(tmp_path):
    bad = GOOD.replace("一句话。", "TODO")
    assert any("TODO" in p for p in _ignore(tmp_path, bad))


def test_bare_weipilu_reported(tmp_path):
    bad = GOOD.replace("原文未披露：换手率", "未披露：换手率")
    assert any("原文" in p for p in _ignore(tmp_path, bad))


# ---------------------------------------------------------------- Ruling B


def test_caliber_column_located_by_header(tmp_path):
    """口径在第 4 列时也必须查这一列，不能写死索引 2。"""
    assert _ignore(tmp_path, GOOD.replace(TABLE4, TABLE4_FIVE_COLS)) == []


def test_missing_caliber_column_reported(tmp_path):
    problems = _ignore(tmp_path, GOOD.replace(TABLE4, TABLE4_NO_CALIBER))
    assert problems == ["「## 4 绩效」表缺少「口径」列"]


# ---------------------------------------------------------------- 口径两段式


VALID_CALIBERS = (
    "组合-年化",
    "超额-累计",
    "组合-最大回撤",
    "超额-最大回撤",
    "组合-夏普",
    "组合-换手率",
    "超额-信息比率",
    "组合-年内",
)


def _perf_row(caliber, value="8.97%"):
    return f"| 年化 | {value} | {caliber} | p3 |"


def test_valid_calibers_pass(tmp_path):
    """两段式的合法取值全部通过，覆盖收益与风险两类度量。"""
    for caliber in VALID_CALIBERS:
        ok = GOOD.replace(_perf_row("组合-年化"), _perf_row(caliber))
        assert _ignore(tmp_path, ok) == [], caliber


def test_risk_measure_caliber_passes(tmp_path):
    """回撤行用 `组合-最大回撤`，数值是图表标记，必须通过。"""
    ok = GOOD.replace(
        _perf_row("组合-年化"),
        _perf_row("组合-年化") + "\n" + _perf_row("组合-最大回撤", CHART_NOTE),
    )
    assert _ignore(tmp_path, ok) == []


def test_caliber_without_owner_reported(tmp_path):
    """裸的 `最大回撤` 缺归属，必须拦住。"""
    bad = GOOD.replace(_perf_row("组合-年化"), _perf_row("最大回撤"))
    problems = _ignore(tmp_path, bad)
    assert any("组合-年化" in p for p in problems), problems


def test_caliber_unknown_measure_reported(tmp_path):
    """`组合-久期` 的度量不在闭集。"""
    bad = GOOD.replace(_perf_row("组合-年化"), _perf_row("组合-久期"))
    assert any("久期" in p for p in _ignore(tmp_path, bad))


def test_caliber_without_measure_reported(tmp_path):
    """`组合` 缺度量。"""
    bad = GOOD.replace(_perf_row("组合-年化"), _perf_row("组合"))
    assert any("口径" in p for p in _ignore(tmp_path, bad))


def test_caliber_empty_measure_reported(tmp_path):
    """`组合-` 的度量为空。"""
    bad = GOOD.replace(_perf_row("组合-年化"), _perf_row("组合-"))
    assert any("度量为空" in p for p in _ignore(tmp_path, bad))


def test_caliber_empty_owner_reported(tmp_path):
    """`-年化` 的归属为空。"""
    bad = GOOD.replace(_perf_row("组合-年化"), _perf_row("-年化"))
    assert any("归属为空" in p for p in _ignore(tmp_path, bad))


def test_bare_year_measure_rejected(tmp_path):
    """裸的 `年内` 不含归属，必须拦住。"""
    bad = GOOD.replace(_perf_row("组合-年化"), _perf_row("年内"))
    assert any("口径" in p for p in _ignore(tmp_path, bad))


def test_caliber_unknown_owner_reported(tmp_path):
    """`基准-年化` 的归属不在闭集。基准行是 Task 6 很可能写的行。"""
    bad = GOOD.replace(_perf_row("组合-年化"), _perf_row("基准-年化"))
    problems = _ignore(tmp_path, bad)
    assert any("归属「基准」" in p and "组合 或 超额" in p for p in problems), problems


def test_caliber_unknown_measure_names_allowed_values(tmp_path):
    """度量不在闭集时，报错要给出可选值，子 agent 才能自己改对。"""
    bad = GOOD.replace(_perf_row("组合-年化"), _perf_row("组合-久期"))
    problems = _ignore(tmp_path, bad)
    message = next(p for p in problems if "久期" in p)
    for allowed in ("年化波动", "最大回撤", "夏普", "信息比率"):
        assert allowed in message, allowed


def test_emphasis_around_risk_caliber_passes(tmp_path):
    """强调符剥离对风险度量口径同样有效。"""
    ok = GOOD.replace(_perf_row("组合-年化"), _perf_row("**组合-最大回撤**"))
    assert _ignore(tmp_path, ok) == []


def test_caliber_column_located_by_header_for_risk_measure(tmp_path):
    """口径在 5 列表的第 4 列时，风险度量同样按表头定位。"""
    table = TABLE4_FIVE_COLS.replace(
        "| 年化 | 8.97% | p3 | 组合-年化 | 重点 |",
        "| 回撤 | -8.26% | p3 | 组合-最大回撤 | 重点 |",
    )
    assert _ignore(tmp_path, GOOD.replace(TABLE4, table)) == []


# ---------------------------------------------------------------- Ruling C


def test_original_zhong_weipilu_flagged(tmp_path):
    """只认紧邻的「原文未披露」。`原文中未披露` 仍算裸的。"""
    bad = GOOD.replace("原文未披露：换手率", "原文中未披露：换手率")
    assert any("原文未披露" in p for p in _ignore(tmp_path, bad))


# ---------------------------------------------------------------- Ruling F


def test_heading_order_reported(tmp_path):
    bad = _swap_lines(GOOD, "## 5 可移植性与风险", "## 6 复现判断")
    assert any("顺序" in p for p in _ignore(tmp_path, bad))


def test_duplicate_heading_reported(tmp_path):
    bad = GOOD + "\n## 3 回测设置\n"
    assert any("重复" in p for p in _ignore(tmp_path, bad))


# ---------------------------------------------------------------- Ruling H


def test_verdict_trailing_space_passes(tmp_path):
    assert _ignore(tmp_path, GOOD.replace("改造成能。", "改造成能 ")) == []


def test_verdict_not_in_enum_reported(tmp_path):
    bad = GOOD.replace("改造成能。", "可能。")
    problems = _ignore(tmp_path, bad)
    assert any("复现判断" in p and "可能" in p for p in problems)


def test_missing_verdict_line_reported(tmp_path):
    bad = GOOD.replace("能否在 bt 框架复现：改造成能。", "结论待定。")
    assert any("能否在 bt 框架复现" in p for p in _ignore(tmp_path, bad))


def test_confidence_missing_reported(tmp_path):
    bad = GOOD.replace("- 置信度：中", "- 把握：中")
    assert any("置信度" in p for p in _ignore(tmp_path, bad))


def test_ascii_colon_accepted(tmp_path):
    ok = GOOD.replace("能否在 bt 框架复现：改造成能。", "能否在 bt 框架复现: 改造成能.")
    assert _ignore(tmp_path, ok) == []


# ---------------------------------------------------------------- Ruling E


def _make_root(tmp_path, text):
    """造一个临时仓库根，manifest 两条记录，只写其中一份 extract。"""
    reports_dir = tmp_path / "docs" / "reports"
    extracts = reports_dir / "extracts"
    extracts.mkdir(parents=True)
    (extracts / "111.md").write_text(text, encoding="utf-8")
    manifest = {
        "version": 1,
        "reports": [
            {"id": "111", "extract_path": "docs/reports/extracts/111.md"},
            {"id": "222", "extract_path": "docs/reports/extracts/222.md"},
        ],
    }
    (reports_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
    )
    return reports_dir


def test_check_all_reports_missing_extract(tmp_path):
    """没写的篇目要在结果里留一条问题，不能被静默跳过。"""
    _make_root(tmp_path, GOOD)
    out = check_report_extracts.check_all(tmp_path)
    assert set(out) == {"111", "222"}
    assert out["111"] == []
    assert len(out["222"]) == 1
    assert "缺少 extract 文件" in out["222"][0]
    assert "222.md" in out["222"][0]


def test_empty_file_returns_problems(tmp_path):
    problems = check_report_extracts.check_file(_write(tmp_path, ""))
    assert len(problems) >= 5
    assert any("0 识别" in p for p in problems)


def test_non_utf8_file_returns_single_problem(tmp_path):
    p = tmp_path / "bad.md"
    p.write_bytes(b"\xff\xfe\x00\x00\x80\x81")
    problems = check_report_extracts.check_file(p)
    assert len(problems) == 1
    assert "UTF-8" in problems[0]


# ---------------------------------------------------------------- C1 绩效表内容


def test_perf_table_without_data_rows_reported(tmp_path):
    """只有表头加分隔行，必须报「没有数据行」，不能真空通过。"""
    problems = _ignore(tmp_path, GOOD.replace(TABLE4, TABLE4_NO_ROWS))
    assert any("没有数据行" in p for p in problems)


def test_perf_value_empty_reported(tmp_path):
    bad = GOOD.replace("| 年化 | 8.97% | 组合-年化 | p3 |", "| 年化 |  | 组合-年化 | p3 |")
    assert any("数值为空" in p for p in _ignore(tmp_path, bad))


def test_chart_note_accepted_as_value(tmp_path):
    """图表数字的唯一合法写法是「原文为图，未能提取」。"""
    ok = GOOD.replace(
        "| 年化 | 8.97% | 组合-年化 | p3 |", "| 年化 | 原文为图，未能提取 | 组合-年化 | p4 |"
    )
    assert _ignore(tmp_path, ok) == []


# ---------------------------------------------------------------- I1 内容下限


def test_template_copy_with_only_enums_reported(tmp_path):
    """模板原样复制、只填两个枚举行，至少要报 4 条内容问题。"""
    problems = _ignore(tmp_path, TEMPLATE_EMPTY)
    assert len(problems) >= 4
    assert any("没有数据行" in p for p in problems)


def test_empty_ident_rows_reported(tmp_path):
    bad = GOOD.replace("| 机构 | 中信证券 |\n", "| 机构 | — |\n")
    assert any("机构" in p and "为空" in p for p in _ignore(tmp_path, bad))


def test_signal_table_without_rows_reported(tmp_path):
    bad = GOOD.replace("| t | d | 120d | Wind | 否 | - |\n", "")
    assert any("信号构造" in p and "没有数据行" in p for p in _ignore(tmp_path, bad))


def test_completeness_empty_value_reported(tmp_path):
    bad = GOOD.replace("- 原文未披露：换手率", "- 原文未披露：")
    assert any("提取完整性" in p and "原文未披露" in p for p in _ignore(tmp_path, bad))


def test_placeholder_dash_in_required_cell_reported(tmp_path):
    """必填单元格写 `-` 等于没写，但 §2 备注列的 `-` 不能误报。"""
    bad = GOOD.replace("| 样本期 | 2012-2025 |", "| 样本期 | - |")
    assert any("样本期" in p for p in _ignore(tmp_path, bad))
    assert _ignore(tmp_path, GOOD) == []


# ---------------------------------------------------------------- I2 畸形 manifest


MALFORMED_PAYLOADS = {
    "顶层是列表": "[]",
    "reports 是字符串": '{"reports": "abc"}',
    "reports 里是字符串": '{"reports": ["abc"]}',
    "extract_path 为 null": '{"reports": [{"id": "111", "extract_path": null}]}',
    "reports 为 null": '{"reports": null}',
    "reports 为空": '{"reports": []}',
    "缺少 reports": '{"version": 1}',
}


def _manifest_root(tmp_path, payload: bytes):
    reports_dir = tmp_path / "docs" / "reports"
    reports_dir.mkdir(parents=True)
    (reports_dir / "extract.md").write_text(GOOD, encoding="utf-8")
    (reports_dir / "manifest.json").write_bytes(payload)
    return tmp_path


def test_malformed_manifest_returns_problems(tmp_path):
    """七种畸形形状都不能抛异常，每种至少一条问题。"""
    for i, (label, payload) in enumerate(MALFORMED_PAYLOADS.items()):
        root = _manifest_root(tmp_path / f"case{i}", payload.encode("utf-8"))
        out = check_report_extracts.check_all(root)
        assert isinstance(out, dict), label
        assert out, label
        assert any(out.values()), label


def test_manifest_not_utf8_returns_problem(tmp_path):
    root = _manifest_root(tmp_path / "bad", b"\xff\xfe\x00\x00\x80\x81")
    out = check_report_extracts.check_all(root)
    assert out
    assert any("manifest" in p for problems in out.values() for p in problems)


# ---------------------------------------------------------------- I3 围栏与截断


def test_whole_file_in_fence_fails(tmp_path):
    """整篇包在围栏块里等于没有真标题，不能通过。"""
    problems = _ignore(tmp_path, "```markdown\n" + GOOD + "```\n")
    assert problems
    assert any("缺少标题" in p for p in problems)


def test_unknown_heading_truncating_perf_reported(tmp_path):
    """§4 中插入未知二级标题会截断绩效表，必须点名，不能静默放过。"""
    bad = GOOD.replace(
        "| 年化 | 8.97% | 组合-年化 | p3 |\n",
        "| 年化 | 8.97% | 组合-年化 | p3 |\n\n## 分年度明细\n| 年份 | 数值 | 口径 |\n|---|---|---|\n"
        "| 2020 | 1% | 乱写 |\n",
    )
    problems = _ignore(tmp_path, bad)
    assert any("绩效" in p and "未知标题" in p for p in problems)


def test_fenced_heading_not_counted_as_duplicate(tmp_path):
    """围栏里引用的标题不算真标题，不能报重复。"""
    ok = GOOD.replace("理由：需补指数数据。", "理由：需补指数数据。\n\n```\n## 0 识别\n```")
    assert _ignore(tmp_path, ok) == []


# ---------------------------------------------------------------- M1 矛盾取值


def test_contradictory_verdict_reported(tmp_path):
    bad = GOOD.replace("理由：需补指数数据。", "能否在 bt 框架复现：不能")
    problems = _ignore(tmp_path, bad)
    assert any("矛盾" in p for p in problems)


def test_second_conflicting_confidence_reported(tmp_path):
    bad = GOOD.replace("- 置信度：中", "- 置信度：中\n- 置信度：高")
    assert any("矛盾" in p for p in _ignore(tmp_path, bad))


# ---------------------------------------------------------------- M3 强调符


def test_emphasis_around_enum_passes(tmp_path):
    ok = GOOD.replace("- 置信度：中", "- 置信度：**中**").replace(
        "| 8.97% | 组合-年化 | p3 |", "| 8.97% | **组合-年化** | p3 |"
    )
    assert _ignore(tmp_path, ok) == []


# ---------------------------------------------------------------- N1 标签位


def test_key_mid_sentence_not_treated_as_label(tmp_path):
    """键出现在句子中间不算取值行，否则会误报枚举外与矛盾。"""
    ok = GOOD.replace(
        "- 置信度：中",
        "- 置信度：中\n- 审计补充风险：原文未给出置信度的量化依据",
    )
    assert _ignore(tmp_path, ok) == []


def test_key_as_table_first_cell_passes(tmp_path):
    """`| 置信度 | 中 |` 的标签在第 1 个单元格，不能因为不是 bullet 而漏掉。"""
    ok = GOOD.replace(
        "- 置信度：中",
        "| 项 | 值 |\n|---|---|\n| 置信度 | 中 |",
    )
    assert _ignore(tmp_path, ok) == []


def test_key_as_table_first_cell_still_checked(tmp_path):
    """表格形态仍要真校验，写错值必须报。"""
    bad = GOOD.replace(
        "- 置信度：中",
        "| 项 | 值 |\n|---|---|\n| 置信度 | 很高 |",
    )
    assert any("置信度" in p and "枚举" in p for p in _ignore(tmp_path, bad))


def test_key_with_leading_bullet_variants_passes(tmp_path):
    """`- 置信度：中`、`* 置信度：中`、`+ 置信度：中` 三种前置符都认。"""
    for mark in ("-", "*", "+"):
        ok = GOOD.replace("- 置信度：中", f"{mark} 置信度：中")
        assert _ignore(tmp_path, ok) == [], mark


# ---------------------------------------------------------------- N2 §7 标签


def test_completeness_label_with_emphasis_passes(tmp_path):
    """`- **来自正文**：全部` 的标签带强调符，不能报缺项。"""
    ok = GOOD.replace("- 来自正文：全部", "- **来自正文**：全部")
    assert _ignore(tmp_path, ok) == []


def test_completeness_bullet_variants_pass(tmp_path):
    """`-`、`*`、`+` 三种 bullet 在 §7 都要认。"""
    for mark in ("-", "*", "+"):
        ok = GOOD.replace("- 来自正文：全部", f"{mark} 来自正文：全部")
        assert _ignore(tmp_path, ok) == [], mark


def test_completeness_emphasis_on_all_three_items_passes(tmp_path):
    """三个 bullet 同时带强调符与不同前置符，仍应全通过。"""
    ok = (
        GOOD.replace("- 来自正文：全部", "* **来自正文**：全部")
        .replace("- 来自图表（未提取）：无", "+ **来自图表（未提取）**：无")
        .replace("- 原文未披露：换手率", "- **原文未披露**：换手率")
    )
    assert _ignore(tmp_path, ok) == []


# ---------------------------------------------------------------- N3 §2 散文行


def _signal_prose(text):
    """把 GOOD 的 §2 表换成带指定散文行的版本。"""
    body = "| t | d | 120d | Wind | 否 | - |\n\n" + text + "\n"
    return GOOD.replace("| t | d | 120d | Wind | 否 | - |\n", body)


def test_signal_prose_literal_letter_rejected(tmp_path):
    """`因子总数：N` 是计划原稿的写法，必须拦住，否则照抄计划的子 agent 会带进产物。"""
    problems = _ignore(tmp_path, _signal_prose("因子总数：N。其中计入风控层的：M。"))
    assert any("因子总数" in p and "字面占位符" in p for p in problems), problems
    assert any("其中计入风控层的" in p and "字面占位符" in p for p in problems), problems


def test_signal_prose_pending_word_rejected(tmp_path):
    """`待补`、`待定` 都是占位符，不是计数。"""
    for word in ("待补", "待定", "N/A", "-"):
        problems = _ignore(tmp_path, _signal_prose(f"因子总数：{word}。"))
        assert any("因子总数" in p for p in problems), (word, problems)


def test_signal_prose_numbers_pass(tmp_path):
    assert _ignore(tmp_path, _signal_prose("因子总数：3。其中计入风控层的：1。")) == []


def test_signal_prose_undisclosed_passes(tmp_path):
    assert _ignore(tmp_path, _signal_prose("因子总数：原文未披露。其中计入风控层的：原文未披露。")) == []


def test_signal_prose_escape_with_reason_passes(tmp_path):
    """说清「无法」的句子是合法说明，不是占位符。"""
    ok = _signal_prose("因子总数：原文未披露具体数量，无法从摘要确定。")
    assert _ignore(tmp_path, ok) == []


def test_signal_prose_bare_undisclosed_rejected(tmp_path):
    """裸的 `未披露` 仍按全局规则报，散文行不给它开后门。"""
    problems = _ignore(tmp_path, _signal_prose("因子总数：未披露。"))
    assert any("裸的「未披露」" in p for p in problems), problems


def test_signal_prose_rejects_unrelated_prose(tmp_path):
    """既不是数字也不是「原文未披露」的取值要报，避免写成模糊形容词。"""
    problems = _ignore(tmp_path, _signal_prose("因子总数：若干。"))
    assert any("因子总数" in p and "不是数字" in p for p in problems), problems


def test_signal_prose_absent_is_not_an_error(tmp_path):
    """没有这两行散文时不额外报错，该节的下限由表格规则管。"""
    assert _ignore(tmp_path, GOOD) == []


# ---------------------------------------------------------------- CLI


def test_cli_exit_codes(tmp_path, capsys):
    """干净文件 --strict 返 0，有问题返 1，非 strict 有问题也返 0。"""
    root = _make_root(tmp_path, GOOD)
    (root / "extracts" / "222.md").write_text(GOOD, encoding="utf-8")
    base = str(root.parent.parent)
    assert check_report_extracts.main(["--root", base, "--strict"]) == 0
    capsys.readouterr()

    (root / "extracts" / "111.md").write_text(
        GOOD.replace("一句话。", "TODO"), encoding="utf-8"
    )
    assert check_report_extracts.main(["--root", base, "--strict"]) == 1
    assert check_report_extracts.main(["--root", base]) == 0
