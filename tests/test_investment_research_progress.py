from investment_research.evaluation.progress import strategy_line_progress
from investment_research.records import RecordService


def test_progress_reports_confirmation_backtest_and_unsupported_robustness(tmp_path):
    service = RecordService(tmp_path)
    line = service.create("strategy_line", {"name": "trend"})
    version = service.create(
        "strategy_version", {"hypothesis": "trend", "rules": "trend"},
        links={"line_id": line["id"]}, version=1, reason="initial", status="正式",
    )
    service.create(
        "experiment", {
            "state": "formal", "input_fingerprint": "abc",
            "inputs": {"params": {}}, "paths": {"outputs": "experiments/test/outputs"},
        },
        links={"strategy_line_id": line["id"], "strategy_version_id": version["id"]},
        status="正式",
    )

    progress = strategy_line_progress(service, line["id"])

    assert progress["hypothesis_confirmed"] is True
    assert progress["minimum_backtest_complete"] is True
    assert progress["robustness"] == "未实现"
    assert progress["experiments"][0]["state"] == "formal"


def test_progress_includes_failed_exploratory_and_eliminated_records(tmp_path):
    service = RecordService(tmp_path)
    line = service.create("strategy_line", {"name": "trend"})
    version = service.create(
        "strategy_version", {"hypothesis": "trend"},
        links={"line_id": line["id"]}, version=1, reason="initial",
    )
    for state in ("failed", "exploratory"):
        service.create(
            "experiment", {"state": state},
            links={"strategy_line_id": line["id"], "strategy_version_id": version["id"]},
            status="作废" if state == "failed" else "草稿",
        )
    service.decide_strategy(version["id"], "淘汰", reason="证据不足", evidence="失败实验没有形成可复现结果")

    progress = strategy_line_progress(service, line["id"])

    assert progress["hypothesis_confirmed"] is False
    assert progress["minimum_backtest_complete"] is False
    assert progress["versions"][0]["status"] == "已淘汰"
    assert {item["state"] for item in progress["experiments"]} == {"failed", "exploratory"}
