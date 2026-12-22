from pathlib import Path

from investment_research.records import RecordService
from investment_research.reports import build_line_report


def test_line_report_cites_related_records_and_is_reproducible(tmp_path: Path):
    service = RecordService(tmp_path)
    line = service.create("strategy_line", {"name": "趋势", "hypothesis": "趋势持续"})
    version = service.create("strategy_version", {"rules": "月度趋势"}, links={"line_id": line["id"]}, version=1, reason="初始")
    source = service.create("data_source", {"name": "本地样例"})
    data = service.create("data_version", {"fields": ["close"]}, links={"source_id": source["id"]}, version=1, reason="导入")
    code = service.create("code_package", {"name": "样例代码"}, links={"strategy_line_id": line["id"]})
    experiment = service.create("experiment", {"state": "failed", "error": {"message": "测试错误"}, "paths": {"errors": "experiments/e1/errors"}}, links={"code_id": code["id"], "data_version_id": data["id"]}, status="作废")
    material = tmp_path / "paper.md"
    material.write_text("研究来源与证据", encoding="utf-8")
    info = service.import_information("info_report", material, stage="source")
    assertion = service.create(
        "assertion", {"claim": "趋势会持续", "verification": "回测", "uncertainty": "样本有限", "evidence_location": "第 1 页"},
        links={"information_id": "info_report"}, status="正式",
    )
    service.decide_strategy(version["id"], "淘汰", reason="验证失败", evidence="失败实验未产生有效结果")

    first = build_line_report(service, line["id"])
    saved = (tmp_path / first["path"]).read_text(encoding="utf-8")
    second = build_line_report(service, line["id"])
    second_saved = (tmp_path / second["path"]).read_text(encoding="utf-8")

    assert line["id"] in saved and version["id"] in saved
    assert experiment["id"] in saved and data["id"] in saved and code["id"] in saved
    assert info["id"] in saved and assertion["id"] in saved
    assert "测试错误" in saved and "错误产物" in saved
    assert first["fingerprint"] == second["fingerprint"]
    assert first["record"]["id"] != second["record"]["id"]
    assert first["path"] != second["path"]
    assert (tmp_path / first["path"]).read_text(encoding="utf-8") == saved
    assert "生成时间" in saved and first["fingerprint"] in saved
    assert first["generated_at"] in saved
    assert "信息材料" in second_saved and "断言" in second_saved
    assert second_saved.count("报告指纹") == 1
    assert service.get(first["record"]["id"]) == first["record"]
