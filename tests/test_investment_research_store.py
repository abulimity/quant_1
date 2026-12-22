from pathlib import Path

import pytest

from investment_research.storage import JsonStore, RecordError


def make_record(record_id="policy_123"):
    return {
        "id": record_id,
        "kind": "policy_version",
        "schema_version": 1,
        "created_at": "2026-12-20T00:00:00+00:00",
        "updated_at": "2026-12-20T00:00:00+00:00",
        "status": "草稿",
        "links": {},
        "content": {"amount": 100000},
    }


def test_store_writes_and_reads_a_valid_record(tmp_path: Path):
    store = JsonStore(tmp_path)
    store.write("policy/versions/policy_123.json", make_record())

    assert store.read("policy/versions/policy_123.json") == make_record()


def test_store_does_not_overwrite_existing_record(tmp_path: Path):
    store = JsonStore(tmp_path)
    path = "policy/versions/policy_123.json"
    store.write(path, make_record())

    with pytest.raises(RecordError, match="already exists"):
        store.write(path, make_record().copy())

    assert store.read(path)["content"] == {"amount": 100000}


def test_store_rejects_invalid_schema_and_path_escape(tmp_path: Path):
    store = JsonStore(tmp_path)
    invalid = make_record()
    del invalid["content"]

    with pytest.raises(RecordError, match="content"):
        store.write("policy/versions/bad.json", invalid)
    with pytest.raises(RecordError, match="path"):
        store.read("../outside.json")


def test_store_lists_records_and_reports_corrupt_json(tmp_path: Path):
    store = JsonStore(tmp_path)
    store.write("policy/versions/policy_123.json", make_record())
    assert [r["id"] for r in store.list("policy/versions")] == ["policy_123"]

    broken = tmp_path / "policy/versions/broken.json"
    broken.write_text("{", encoding="utf-8")
    with pytest.raises(RecordError, match="invalid JSON"):
        store.read("policy/versions/broken.json")
