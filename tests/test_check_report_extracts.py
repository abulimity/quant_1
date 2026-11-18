"""check_report_extracts 的校验规则测试（Task 4）。

纪律：
- 全程离线，只写 tmp_path，不碰真实 docs/reports/。
- 校验器只返回问题，不抛异常。空文件与非 UTF-8 文件都归到问题列表。
- 「口径」列按表头文字定位，不写死列号。真实 extract 的绩效表可能有 5 列。
- 「未披露」只认紧邻的「原文」二字。`原文中未披露` 也算裸的。
- 标题按固定八条前缀匹配，允许标题后跟文字。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import check_report_extracts  # noqa: E402

GOOD = """# A01 标题

## 0 识别
| 项 | 值 |
|---|---|
| 机构 | 中信证券 |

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


def _write(tmp_path, text, name="x.md"):
    p = tmp_path / name
    p.write_text(text, encoding="utf-8")
    return p


def _ignore(tmp_path, text):
    return check_report_extracts.check_file(_write(tmp_path, text))


def test_good_file_passes(tmp_path):
    assert _ignore(tmp_path, GOOD) == []


def test_missing_section_reported(tmp_path):
    bad = GOOD.replace("## 6 复现判断", "## 6 别的")
    problems = _ignore(tmp_path, bad)
    assert any("6 复现判断" in p for p in problems)


def test_bad_caliber_reported(tmp_path):
    bad = GOOD.replace("| 8.97% | 组合-年化 |", "| 8.97% | 年化 |")
    assert any("口径" in p for p in _ignore(tmp_path, bad))


def test_todo_reported(tmp_path):
    bad = GOOD.replace("一句话。", "TODO")
    assert any("TODO" in p for p in _ignore(tmp_path, bad))


def test_bare_weipilu_reported(tmp_path):
    bad = GOOD.replace("原文未披露：换手率", "未披露：换手率")
    assert any("原文" in p for p in _ignore(tmp_path, bad))


def test_caliber_column_located_by_header(tmp_path):
    """口径在第 4 列时也必须查这一列，不能写死索引 2。"""
    good = GOOD.replace(TABLE4, TABLE4_FIVE_COLS)
    assert _ignore(tmp_path, good) == []


def test_missing_caliber_column_reported(tmp_path):
    bad = GOOD.replace(TABLE4, TABLE4_NO_CALIBER)
    problems = _ignore(tmp_path, bad)
    assert problems == ["「## 4 绩效」表缺少「口径」列"]


def test_original_zhong_weipilu_flagged(tmp_path):
    """只认紧邻的「原文未披露」。`原文中未披露` 仍算裸的。"""
    bad = GOOD.replace("原文未披露：换手率", "原文中未披露：换手率")
    assert any("原文未披露" in p for p in _ignore(tmp_path, bad))


def _swap_lines(text, first, second):
    lines = text.splitlines(keepends=True)
    i = lines.index(first + "\n")
    j = lines.index(second + "\n")
    lines[i], lines[j] = lines[j], lines[i]
    return "".join(lines)


def test_heading_order_reported(tmp_path):
    bad = _swap_lines(GOOD, "## 5 可移植性与风险", "## 6 复现判断")
    assert any("顺序" in p for p in _ignore(tmp_path, bad))


def test_duplicate_heading_reported(tmp_path):
    bad = GOOD + "\n## 3 回测设置\n"
    assert any("重复" in p for p in _ignore(tmp_path, bad))


def test_verdict_trailing_space_passes(tmp_path):
    ok = GOOD.replace("改造成能。", "改造成能 ")
    assert _ignore(tmp_path, ok) == []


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


def test_check_all_reports_missing_extract(tmp_path):
    """没写的篇目要在结果里留一条问题，不能被静默跳过。"""
    reports_dir = tmp_path / "docs" / "reports"
    extracts = reports_dir / "extracts"
    extracts.mkdir(parents=True)
    (extracts / "111.md").write_text(GOOD, encoding="utf-8")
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
