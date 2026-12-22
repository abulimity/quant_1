from pathlib import Path

import pytest

from investment_research.contracts.specs import build_code_brief, build_information_brief, build_rules_brief
from investment_research.records import RecordService
from investment_research.storage import RecordError


def test_information_brief_lists_source_assertion_and_prediction_fields():
    brief = build_information_brief()

    for field in ("取得时间", "来源链接", "访问限制", "证据位置", "验证条件", "不确定项", "观察期", "基准"):
        assert field in brief
    assert "AI 只写入草稿目录" in brief
    assert "系统不调用 AI" in brief


def test_rules_brief_requires_formal_strategy_and_lists_required_rules(tmp_path: Path):
    service = RecordService(tmp_path)
    line = service.create("strategy_line", {"name": "Trend", "hypothesis": "Persist"}, status="正式")
    rules = {
        "rules": "monthly trend", "assets": ["AAA"], "frequency": "monthly",
        "available_at": "month end after close", "parameters": {"lookback": 12},
        "trading_rules": "enter on trend; exit on cash", "costs": "commission and slippage",
        "benchmark": "cash", "invalidation": "trend stops working",
    }
    version = service.create("strategy_version", rules, links={"line_id": line["id"]}, version=1, reason="Initial")

    with pytest.raises(RecordError, match="正式"):
        build_rules_brief(service, version["id"])

    formal = service.create("strategy_version", rules, links={"line_id": line["id"]}, version=1, reason="Confirmed", status="正式")
    brief = build_rules_brief(service, formal["id"])
    assert formal["id"] in brief
    assert "入场" in brief and "退出" in brief and "成本假设" in brief
    assert "lookback" in brief


def test_rules_brief_rejects_a_formal_version_with_missing_rule_sections(tmp_path: Path):
    service = RecordService(tmp_path)
    line = service.create("strategy_line", {"name": "Trend", "hypothesis": "Persist"})
    formal = service.create(
        "strategy_version", {"rules": "monthly trend"},
        links={"line_id": line["id"]}, version=1, reason="Confirmed", status="正式",
    )

    with pytest.raises(RecordError, match="missing rule sections"):
        build_rules_brief(service, formal["id"])


def test_code_brief_declares_the_four_package_files_and_schema():
    brief = build_code_brief("code_123", "strategy_123", "version_123", "rule_123")

    for filename in ("manifest.json", "strategy.py", "requirements.txt", "README.md"):
        assert filename in brief
    for field in ("code_id", "strategy_line_id", "strategy_version_id", "rules_version_id", "entry_point", "params", "interface_version", "input_output_version"):
        assert field in brief
