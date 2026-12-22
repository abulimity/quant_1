from pathlib import Path

import pytest

from investment_research.records import RecordService
from investment_research.storage import RecordError


def test_service_creates_lists_and_versions_records(tmp_path: Path):
    service = RecordService(tmp_path)
    line = service.create("strategy_line", {"name": "Monthly trend", "hypothesis": "Trend persists"})
    first = service.create("strategy_version", {"rules": "Monthly close above average"}, links={"line_id": line["id"]}, version=1, reason="Initial rules")
    second = service.revise(first["id"], {"rules": "Add cash fallback"}, reason="Add risk control")

    assert second["version"] == 2
    assert second["previous"] == first["id"]
    assert service.get(first["id"])["content"] == {"rules": "Monthly close above average"}
    assert [item["id"] for item in service.list("strategy_version")] == [first["id"], second["id"]]


def test_service_validates_links_and_versions(tmp_path: Path):
    service = RecordService(tmp_path)
    with pytest.raises(RecordError, match="line_id"):
        service.create("strategy_version", {"rules": "x"}, version=1, reason="Initial")
    with pytest.raises(RecordError, match="reason"):
        service.create("policy_version", {"amount": 10}, version=1)


def test_information_import_keeps_each_stage_separate(tmp_path: Path):
    service = RecordService(tmp_path)
    source = tmp_path / "input.md"
    source.write_text("Source text", encoding="utf-8")
    info_id = service.new_id("information")

    source_record = service.import_information(info_id, source, stage="source")
    draft_record = service.import_information(info_id, source, stage="draft")

    assert source_record["status"] == "正式"
    assert draft_record["status"] == "草稿"
    assert service.read_information_file(info_id, "source").read_text(encoding="utf-8") == "Source text"
    assert service.read_information_file(info_id, "draft").exists()


def test_information_requires_supported_file_and_separate_confirmation(tmp_path: Path):
    service = RecordService(tmp_path)
    unsupported = tmp_path / "input.exe"
    unsupported.write_text("not accepted", encoding="utf-8")
    with pytest.raises(RecordError, match="Markdown, JSON, or CSV"):
        service.import_information("info_bad", unsupported, stage="draft")

    edited = tmp_path / "edited.md"
    edited.write_text("investor edited draft", encoding="utf-8")
    with pytest.raises(RecordError, match="edited package"):
        service.confirm_information("info_good")
    service.import_information("info_good", edited, stage="edited")
    confirmed = service.confirm_information("info_good")
    assert confirmed["content"]["stage"] == "confirmed"
    assert service.read_information_file("info_good", "edited").read_text(encoding="utf-8") == "investor edited draft"
    assert service.read_information_file("info_good", "confirmed").read_text(encoding="utf-8") == "investor edited draft"


def test_formal_record_requires_its_fields_and_keeps_no_partial_record(tmp_path: Path):
    service = RecordService(tmp_path)
    with pytest.raises(RecordError, match="missing required fields"):
        service.create(
            "policy_version", {"anything": "value"},
            version=1, reason="initial", status="正式", record_id="policy_invalid",
        )
    assert service.list("policy_version") == []


def test_decision_records_manual_strategy_disposition(tmp_path: Path):
    service = RecordService(tmp_path)
    line = service.create("strategy_line", {"name": "Trend", "hypothesis": "Persist"})
    version = service.create("strategy_version", {"rules": "Rule"}, links={"line_id": line["id"]}, version=1, reason="Initial")

    with pytest.raises(RecordError, match="evidence"):
        service.decide_strategy(version["id"], "淘汰", reason="Fails costs")
    assert service.strategy_status(version["id"]) == "候选"
    decision = service.decide_strategy(version["id"], "淘汰", reason="Fails costs", evidence="扣除成本后收益为负")

    assert decision["links"]["strategy_version_id"] == version["id"]
    assert decision["content"]["decision"] == "淘汰"
    assert decision["content"]["evidence"] == "扣除成本后收益为负"
    assert service.get(version["id"])["status"] == "草稿"


def test_direct_formal_elimination_requires_evidence_and_draft_does_not_change_status(tmp_path: Path):
    service = RecordService(tmp_path)
    line = service.create("strategy_line", {"name": "Trend", "hypothesis": "Persist"})
    version = service.create("strategy_version", {"rules": "Rule"}, links={"line_id": line["id"]}, version=1, reason="Initial")
    service.create(
        "decision", {"decision": "淘汰", "reason": "Fails costs"},
        links={"strategy_version_id": version["id"]}, status="草稿",
    )

    assert service.strategy_status(version["id"]) == "候选"
    with pytest.raises(RecordError, match="evidence"):
        service.create(
            "decision", {"decision": "淘汰", "reason": "Fails costs"},
            links={"strategy_version_id": version["id"]}, status="正式",
        )
from pathlib import Path

import pytest

from investment_research.records import RecordService
from investment_research.storage import RecordError


def test_version_cannot_link_to_a_missing_strategy_line(tmp_path: Path):
    service = RecordService(tmp_path)

    with pytest.raises(RecordError, match="record not found"):
        service.create("strategy_version", {"rules": "Rule"}, links={"line_id": "strategy_missing"}, version=1, reason="Initial")


def test_data_version_requires_an_existing_data_source(tmp_path: Path):
    service = RecordService(tmp_path)

    with pytest.raises(RecordError, match="record not found"):
        service.create("data_version", {"fingerprint": "abc"}, links={"source_id": "source_missing"}, version=1, reason="Initial")
from pathlib import Path

import pytest

from investment_research.records import RecordService
from investment_research.storage import JsonStore, RecordError


def test_record_ids_must_match_the_kind_prefix(tmp_path: Path):
    service = RecordService(tmp_path)

    with pytest.raises(RecordError, match="ID prefix"):
        service.create("policy_version", {"amount": 1000}, record_id="wrong_123", version=1, reason="Initial")


def test_interrupted_store_write_leaves_no_partial_record_or_temp_file(tmp_path: Path, monkeypatch):
    store = JsonStore(tmp_path)

    def interrupt_link(source, target):
        raise OSError("simulated interruption")

    monkeypatch.setattr("investment_research.storage.json_store.os.link", interrupt_link)
    with pytest.raises(OSError, match="simulated interruption"):
        store.write("policy/versions/policy_123.json", {
            "id": "policy_123", "kind": "policy_version", "schema_version": 1,
            "created_at": "2026-12-20T00:00:00+00:00", "updated_at": "2026-12-20T00:00:00+00:00",
            "status": "草稿", "links": {}, "content": {"amount": 1000},
        })

    assert not (tmp_path / "policy/versions/policy_123.json").exists()
    assert list((tmp_path / "policy/versions").iterdir()) == []
from investment_research.records import RecordService


def test_imported_json_files_do_not_break_record_lookup(tmp_path):
    service = RecordService(tmp_path)
    policy = service.create("policy_version", {"amount": 1000}, version=1, reason="Initial")
    source = tmp_path / "source.json"
    source.write_text('{"headline": "Market update"}', encoding="utf-8")
    imported = service.import_information("info_123", source, stage="source")

    assert service.get(imported["id"]) == imported
    assert service.list("information_package") == [imported]


from investment_research.records import RecordService


def test_strategy_research_status_changes_only_after_a_manual_decision(tmp_path):
    service = RecordService(tmp_path)
    line = service.create("strategy_line", {"name": "Trend", "hypothesis": "Persist"})
    version = service.create("strategy_version", {"rules": "Rule"}, links={"line_id": line["id"]}, version=1, reason="Initial")

    assert service.strategy_status(version["id"]) == "候选"
    service.decide_strategy(version["id"], "继续研究", reason="Minimum run is useful")
    assert service.strategy_status(version["id"]) == "研究中"
    service.decide_strategy(version["id"], "淘汰", reason="Costs are too high", evidence="成本后的净收益低于现金")
    assert service.strategy_status(version["id"]) == "已淘汰"
    assert service.get(version["id"])["status"] == "草稿"
from pathlib import Path

import pytest

from investment_research.records import RecordService
from investment_research.storage import RecordError


def test_assertion_must_link_to_an_imported_information_package(tmp_path: Path):
    service = RecordService(tmp_path)
    with pytest.raises(RecordError, match="information package"):
        service.create("assertion", {"claim": "A claim"}, links={"information_id": "info_missing"})

    source = tmp_path / "source.md"
    source.write_text("Source", encoding="utf-8")
    service.import_information("info_123", source, stage="source")
    assertion = service.create("assertion", {"claim": "A claim"}, links={"information_id": "info_123"})
    assert assertion["links"]["information_id"] == "info_123"
from investment_research.records import RecordService


def test_service_stores_code_package_record_under_strategy_line(tmp_path):
    service = RecordService(tmp_path)
    line = service.create("strategy_line", {"name": "Trend", "hypothesis": "Persist"})
    code = service.create("code_package", {"package_path": "code/code_123"}, links={"strategy_line_id": line["id"]}, record_id="code_123")

    assert service.get(code["id"]) == code
    assert service.list("code_package") == [code]
