from pathlib import Path

import pytest

from investment_research.storage.backup import BackupError, create_backup, restore_backup
from investment_research.records import RecordService


def test_backup_restore_replaces_directory_and_keeps_rollback(tmp_path: Path):
    source = tmp_path / "research"
    source.mkdir()
    (source / "policy.json").write_text('{"amount": 1000}', encoding="utf-8")
    (source / ".env").write_text("TOKEN=secret", encoding="utf-8")
    archive = tmp_path / "backup.zip"
    create_backup(source, archive)

    restored = tmp_path / "restored"
    restored.mkdir()
    (restored / "old.txt").write_text("old", encoding="utf-8")
    rollback = restore_backup(archive, restored)

    assert (restored / "policy.json").read_text(encoding="utf-8") == '{"amount": 1000}'
    assert not (restored / ".env").exists()
    assert not (restored / "old.txt").exists()
    assert rollback is not None and (rollback / "old.txt").is_file()


def test_corrupt_archive_does_not_change_current_directory(tmp_path: Path):
    target = tmp_path / "research"
    target.mkdir()
    (target / "keep.txt").write_text("current", encoding="utf-8")
    archive = tmp_path / "bad.zip"
    archive.write_bytes(b"not a zip")

    with pytest.raises(BackupError):
        restore_backup(archive, target)

    assert (target / "keep.txt").read_text(encoding="utf-8") == "current"


def test_restore_rejects_path_traversal_and_hash_mismatch(tmp_path: Path):
    source = tmp_path / "source"
    source.mkdir()
    archive = tmp_path / "backup.zip"
    create_backup(source, archive)

    # Replace the archive with a zip entry that tries to write outside the target.
    import zipfile
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("__backup_manifest__.json", '{"schema_version": 1, "files": {}}')
        zf.writestr("../escape.txt", "bad")
    target = tmp_path / "target"
    target.mkdir()
    with pytest.raises(BackupError, match="path"):
        restore_backup(archive, target)
    assert not (tmp_path / "escape.txt").exists()


def test_restore_rejects_content_hash_mismatch_without_changing_target(tmp_path: Path):
    source = tmp_path / "source"
    source.mkdir()
    (source / "record.json").write_text("original", encoding="utf-8")
    archive = tmp_path / "backup.zip"
    create_backup(source, archive)
    import zipfile
    damaged = tmp_path / "damaged.zip"
    with zipfile.ZipFile(archive, "r") as original, zipfile.ZipFile(damaged, "w") as zf:
        zf.writestr("__backup_manifest__.json", original.read("__backup_manifest__.json"))
        zf.writestr("record.json", "changed")

    target = tmp_path / "target"
    target.mkdir()
    (target / "keep.txt").write_text("current", encoding="utf-8")
    with pytest.raises(BackupError, match="hash mismatch"):
        restore_backup(damaged, target)
    assert (target / "keep.txt").read_text(encoding="utf-8") == "current"


def test_restore_rejects_broken_record_links_before_replacing_target(tmp_path: Path):
    source = tmp_path / "source"
    service = RecordService(source)
    line = service.create("strategy_line", {"name": "trend", "hypothesis": "persist"})
    version = service.create(
        "strategy_version", {"rules": "hold"},
        links={"line_id": line["id"]}, version=1, reason="initial",
    )
    record_path = source / "strategies" / line["id"] / "versions" / f"{version['id']}.json"
    record = __import__("json").loads(record_path.read_text(encoding="utf-8"))
    record["links"]["line_id"] = "strategy_missing"
    record_path.write_text(__import__("json").dumps(record, ensure_ascii=False), encoding="utf-8")
    archive = tmp_path / "broken-links.zip"
    create_backup(source, archive)

    target = tmp_path / "research"
    target.mkdir()
    (target / "keep.txt").write_text("current", encoding="utf-8")
    with pytest.raises(BackupError, match="restored record link is missing"):
        restore_backup(archive, target)

    assert (target / "keep.txt").read_text(encoding="utf-8") == "current"
    assert not (target / "strategies").exists()


def test_restore_rebuilds_reports_before_replacing_target(tmp_path: Path):
    source = tmp_path / "source"
    service = RecordService(source)
    line = service.create("strategy_line", {"name": "trend", "hypothesis": "persist"})
    archive = tmp_path / "report-restore.zip"
    create_backup(source, archive)

    target = tmp_path / "research"
    target.mkdir()
    restore_backup(archive, target)

    restored = RecordService(target)
    reports = restored.list("report")
    assert len(reports) == 1
    assert reports[0]["links"]["strategy_line_id"] == line["id"]
    assert (target / reports[0]["content"]["path"]).is_file()
