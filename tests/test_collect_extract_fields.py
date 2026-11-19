"""collect_extract_fields 的字段抽取测试。

只覆盖解析逻辑，不读真实 extract，全部用 tmp 文件构造。
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import collect_extract_fields as cef  # noqa: E402

GOOD = """# A01 标题

## 0 识别
| 项 | 值 |
|---|---|
| 机构 | 中信证券 |
| 分析师 | 某甲 |
| 发布日期 | 2025-11-27 |
| 报告ID | 8866383 |

## 1 投资假设
一句话。

## 2 信号构造
| 信号 | 定义 | 窗口 | 数据来源 | 需未来数据 | 备注 |
|---|---|---|---|---|---|
| t | d | 120d | Wind | 否 | - |

因子总数：3。其中计入风控层的：1。

## 3 回测设置
| 项 | 值 |
|---|---|
| 样本期 | 2012-2025 |
| 调仓频率 | 月度 |
| 成本假设 | 单边千一 |
| 基准 | 中证 500 |

## 4 绩效
| 指标 | 数值 | 口径 | 出处 |
|---|---|---|---|
| 年化 | 8.97% | 组合-年化 | p1 |
| 最大回撤 | -8.26% | 组合-最大回撤 | p2 |
| 超额回撤 | 11.08% | 超额-最大回撤 | p3 |
| 图里的夏普 | 原文为图，未能提取 | 组合-夏普 | p4 |

## 5 可移植性与风险
- A 股 ETF 可映射性：可，股债商均有对应 ETF。
- 数据可得性：Wind
- 原文自认风险：无
- 审计补充风险：无
- 置信度：中

## 6 复现判断
能否在 bt 框架复现：改造成能。
理由：需替换标的。

## 7 提取完整性
- 来自正文：全部
- 来自图表（未提取）：无
- 原文未披露：换手率
"""


def _write(tmp_path: Path, text: str = GOOD) -> Path:
    p = tmp_path / "x.md"
    p.write_text(text, encoding="utf-8")
    return p


def test_section_extracts_between_headings():
    lines = GOOD.splitlines()
    sec = cef.section(lines, "## 4")
    assert any("组合-年化" in line for line in sec)
    assert not any("样本期" in line for line in sec)


def test_table_rows_skips_header_and_separator():
    lines = ["| a | b |", "|---|---|", "| 1 | 2 |", "| 3 | 4 |"]
    rows = cef.table_rows(lines)
    assert rows == [["a", "b"], ["1", "2"], ["3", "4"]]


def test_kv_finds_value():
    rows = cef.table_rows(cef.section(GOOD.splitlines(), "## 3"))
    assert cef.kv(rows, "样本期") == "2012-2025"
    assert cef.kv(rows, "缺的键") == ""


def test_parse_perf_splits_portfolio_and_excess_drawdown():
    perf = cef.parse_perf(GOOD.splitlines())
    assert perf["rows"] == 4
    assert list(perf["portfolio_dd"]) == [("最大回撤", "-8.26%")]
    assert list(perf["excess_dd"]) == [("超额回撤", "11.08%")]
    assert perf["chart_only"] == 1


def test_parse_perf_locates_caliber_column_by_header():
    old_table = (
        "| 指标 | 数值 | 口径 | 出处 |\n"
        "|---|---|---|---|\n"
        "| 年化 | 8.97% | 组合-年化 | p1 |\n"
        "| 最大回撤 | -8.26% | 组合-最大回撤 | p2 |\n"
        "| 超额回撤 | 11.08% | 超额-最大回撤 | p3 |\n"
        "| 图里的夏普 | 原文为图，未能提取 | 组合-夏普 | p4 |\n"
    )
    new_table = (
        "| 指标 | 数值 | 出处 | 口径 | 备注 |\n"
        "|---|---|---|---|---|\n"
        "| 年化 | 8.97% | p1 | 组合-年化 | x |\n"
        "| 最大回撤 | -8.26% | p2 | 组合-最大回撤 | x |\n"
        "| 超额回撤 | 11.08% | p3 | 超额-最大回撤 | x |\n"
        "| 图里的夏普 | 原文为图，未能提取 | p4 | 组合-夏普 | x |\n"
    )
    text = GOOD.replace(old_table, new_table)
    assert text != GOOD, "替换没有生效，夹具与正文不一致"
    perf = cef.parse_perf(text.splitlines())
    assert perf["calibers"] == {"组合-年化": 1, "组合-最大回撤": 1, "超额-最大回撤": 1, "组合-夏普": 1}


def test_parse_perf_returns_empty_without_caliber_header():
    text = GOOD.replace("| 指标 | 数值 | 口径 | 出处 |", "| 指标 | 数值 | 别称 | 出处 |")
    assert cef.parse_perf(text.splitlines()) == {}


def test_parse_verdict():
    lines = GOOD.splitlines()
    assert cef.parse_verdict(lines) == "改造成能"


def test_parse_verdict_missing_returns_empty():
    lines = GOOD.replace("能否在 bt 框架复现：改造成能。", "别的：能。").splitlines()
    assert cef.parse_verdict(lines) == ""


def test_parse_confidence():
    assert cef.parse_confidence(GOOD.splitlines()) == "中"


def test_parse_confidence_missing_returns_empty():
    lines = GOOD.replace("- 置信度：中", "- 别的：中").splitlines()
    assert cef.parse_confidence(lines) == ""


def test_parse_mappability_strips_trailing_period():
    got = cef.parse_mappability(GOOD.splitlines())
    assert got == "可，股债商均有对应 ETF"


def test_parse_undisclosed_count():
    assert cef.parse_undisclosed_count(GOOD) == 1


def test_section_tolerates_empty_section():
    lines = ["## 4 绩效", "## 5 可移植性与风险"]
    assert cef.section(lines, "## 4") == []
