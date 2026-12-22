import re
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from investment_research.storage import JsonStore, RecordError


class RecordService:
    _PREFIX = {
        "policy_version": "policy",
        "information_package": "info",
        "information": "info",
        "assertion": "assertion",
        "strategy_line": "strategy",
        "strategy_version": "version",
        "data_source": "source",
        "data_version": "data",
        "decision": "decision",
        "code_package": "code",
        "experiment": "experiment",
        "report": "report",
    }
    _VERSIONED = {"policy_version", "strategy_version", "data_version"}
    _STAGES = {"source", "draft", "edited", "confirmed"}
    _FORMAL_FIELDS = {
        "policy_version": ("capital", "purpose", "horizon", "max_drawdown"),
        "information_package": ("stage", "file"),
        "assertion": ("claim", "verification", "uncertainty", "evidence_location"),
        "strategy_line": ("name", "hypothesis"),
        "strategy_version": ("rules",),
        "data_source": ("name", "purpose"),
        "data_version": ("assets", "open_columns", "frequency", "timezone", "available_at", "fields", "files"),
        "decision": ("decision", "reason"),
        "code_package": ("package_path", "manifest_hash"),
        "experiment": ("state", "inputs", "paths"),
        "report": ("path", "fingerprint", "generated_at"),
    }

    def __init__(self, root: Path):
        self.root = Path(root).resolve()
        self.store = JsonStore(self.root)

    def new_id(self, kind: str) -> str:
        try:
            prefix = self._PREFIX[kind]
        except KeyError as exc:
            raise RecordError(f"unknown record kind: {kind}") from exc
        return f"{prefix}_{uuid.uuid4().hex}"

    def create(
        self,
        kind: str,
        content: dict[str, Any],
        *,
        links: dict[str, str] | None = None,
        status: str = "草稿",
        record_id: str | None = None,
        version: int | None = None,
        previous: str | None = None,
        reason: str | None = None,
    ) -> dict[str, Any]:
        if kind not in self._PREFIX:
            raise RecordError(f"unknown record kind: {kind}")
        if not isinstance(content, dict) or not content:
            raise RecordError("content must be a non-empty object")
        links = links or {}
        if not isinstance(links, dict) or any(not isinstance(v, str) or not v for v in links.values()):
            raise RecordError("links must map names to record IDs")
        if kind == "strategy_version" and not links.get("line_id"):
            raise RecordError("strategy_version requires line_id")
        if kind == "strategy_version" and self.get(links["line_id"])["kind"] != "strategy_line":
            raise RecordError("line_id must reference a strategy_line")
        if kind == "data_version" and not links.get("source_id"):
            raise RecordError("data_version requires source_id")
        if kind == "data_version" and self.get(links["source_id"])["kind"] != "data_source":
            raise RecordError("source_id must reference a data_source")
        if kind == "code_package" and not links.get("strategy_line_id"):
            raise RecordError("code_package requires strategy_line_id")
        if kind == "code_package" and self.get(links["strategy_line_id"])["kind"] != "strategy_line":
            raise RecordError("strategy_line_id must reference a strategy_line")
        if kind == "assertion" and not links.get("information_id"):
            raise RecordError("assertion requires information_id")
        if kind == "assertion" and not any(item["links"].get("information_id") == links["information_id"] for item in self.list("information_package")):
            raise RecordError("assertion requires an imported information package")
        if kind == "report":
            if not links.get("strategy_line_id") or self.get(links["strategy_line_id"])["kind"] != "strategy_line":
                raise RecordError("report requires a strategy_line link")
        if kind in self._VERSIONED:
            if not isinstance(version, int) or version < 1:
                raise RecordError("version must be a positive integer")
            if not reason or not reason.strip():
                raise RecordError("version reason is required")
        elif any(value is not None for value in (version, previous, reason)):
            raise RecordError("version fields are only valid for versioned records")
        if status == "正式":
            if kind == "decision" and content.get("decision") not in {"继续研究", "淘汰"}:
                raise RecordError("formal decision must be 继续研究 or 淘汰")
            self._validate_formal(kind, content)
        record_id = record_id or self.new_id(kind)
        if not re.fullmatch(rf"{self._PREFIX[kind]}_[A-Za-z0-9-]+", record_id):
            raise RecordError(f"record ID prefix must be {self._PREFIX[kind]}_")
        now = datetime.now(timezone.utc).isoformat(timespec="microseconds")
        record = {
            "id": record_id,
            "kind": kind,
            "schema_version": 1,
            "created_at": now,
            "updated_at": now,
            "status": status,
            "links": links,
            "content": content,
        }
        if kind in self._VERSIONED:
            record.update(version=version, previous=previous, reason=reason.strip())
        self.store.write(self._record_path(kind, record_id, links), record)
        return record

    def get(self, record_id: str) -> dict[str, Any]:
        for path in self._record_paths():
            record = self.store.read(path.relative_to(self.root).as_posix())
            if record["id"] == record_id:
                return record
        raise RecordError(f"record not found: {record_id}")

    def list(self, kind: str) -> list[dict[str, Any]]:
        if kind not in self._PREFIX:
            raise RecordError(f"unknown record kind: {kind}")
        patterns = {
            "policy_version": "policy/versions/*.json",
            "information_package": "information/*/*/records/*.json",
            "assertion": "information/*/assertions/*.json",
            "strategy_line": "strategies/*/line.json",
            "strategy_version": "strategies/*/versions/*.json",
            "data_source": "data_sources/*/source.json",
            "data_version": "data_sources/*/versions/*.json",
            "decision": "decisions/*.json",
            "code_package": "strategies/*/code/*/record.json",
            "experiment": "experiments/*/record.json",
            "report": "reports/records/*.json",
        }
        records = (self.store.read(path.relative_to(self.root).as_posix()) for path in self.root.glob(patterns[kind]))
        return sorted(records, key=lambda r: (r.get("version", 0), r["id"]))

    def _record_paths(self):
        patterns = (
            "policy/versions/*.json", "information/*/*/records/*.json", "information/*/assertions/*.json",
            "strategies/*/line.json", "strategies/*/versions/*.json", "data_sources/*/source.json",
            "data_sources/*/versions/*.json", "decisions/*.json", "strategies/*/code/*/record.json",
            "experiments/*/record.json", "reports/records/*.json",
        )
        return (path for pattern in patterns for path in self.root.glob(pattern))

    def revise(self, record_id: str, content: dict[str, Any], *, reason: str) -> dict[str, Any]:
        previous = self.get(record_id)
        if previous["kind"] not in self._VERSIONED:
            raise RecordError("record is not versioned")
        return self.create(
            previous["kind"], content, links=previous["links"], status=previous["status"],
            version=previous["version"] + 1, previous=record_id, reason=reason,
        )

    def import_information(self, information_id: str, source_file: Path, *, stage: str) -> dict[str, Any]:
        if stage == "confirmed":
            raise RecordError("use confirm_information to create a confirmed package")
        if stage not in {"source", "draft", "edited"}:
            raise RecordError(f"invalid information stage: {stage}")
        return self._store_information(information_id, source_file, stage)

    def confirm_information(self, information_id: str, source_file: Path | None = None) -> dict[str, Any]:
        if source_file is None:
            records = [
                item for item in self.list("information_package")
                if item["links"].get("information_id") == information_id and item["content"].get("stage") == "edited"
            ]
            if not records:
                raise RecordError("information requires an edited package before confirmation")
            source_file = self.root / records[-1]["content"]["file"]
        return self._store_information(information_id, Path(source_file), "confirmed")

    def _store_information(self, information_id: str, source_file: Path, stage: str) -> dict[str, Any]:
        source_file = Path(source_file)
        if not source_file.is_file():
            raise RecordError(f"source file not found: {source_file}")
        suffix = source_file.suffix.lower()
        if suffix not in {".md", ".json", ".csv"}:
            raise RecordError("information package must be Markdown, JSON, or CSV")
        file_id = self.new_id("information_package")
        target = self.root / "information" / information_id / stage / f"{file_id}{suffix}"
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source_file, target)
        record = self.create(
            "information_package", {"stage": stage, "file": target.relative_to(self.root).as_posix()},
            status="正式" if stage in {"source", "confirmed"} else "草稿",
            record_id=file_id, links={"information_id": information_id},
        )
        return record

    def read_information_file(self, information_id: str, stage: str) -> Path:
        if stage not in self._STAGES:
            raise RecordError(f"invalid information stage: {stage}")
        records = [r for r in self.list("information_package") if r["links"].get("information_id") == information_id and r["content"]["stage"] == stage]
        if not records:
            raise RecordError(f"information stage not found: {stage}")
        return self.root / records[-1]["content"]["file"]

    def decide_strategy(self, version_id: str, decision: str, *, reason: str, evidence: str | None = None) -> dict[str, Any]:
        if decision not in {"继续研究", "淘汰"}:
            raise RecordError("decision must be 继续研究 or 淘汰")
        if not reason.strip():
            raise RecordError("decision reason is required")
        if decision == "淘汰" and (not isinstance(evidence, str) or not evidence.strip()):
            raise RecordError("elimination evidence is required")
        version = self.get(version_id)
        if version["kind"] != "strategy_version":
            raise RecordError("decision target must be a strategy version")
        if self.strategy_status(version_id) == "已淘汰":
            raise RecordError("create a new version to reopen an eliminated strategy")
        content = {"decision": decision, "reason": reason.strip()}
        if evidence is not None:
            content["evidence"] = evidence.strip()
        return self.create("decision", content, links={"strategy_version_id": version_id}, status="正式")

    def strategy_status(self, version_id: str) -> str:
        version = self.get(version_id)
        if version["kind"] != "strategy_version":
            raise RecordError("status target must be a strategy version")
        decisions = [
            item for item in self.list("decision")
            if item["links"].get("strategy_version_id") == version_id and item["status"] == "正式"
        ]
        if not decisions:
            return "候选"
        latest = max(decisions, key=lambda item: item["created_at"])
        return "研究中" if latest["content"]["decision"] == "继续研究" else "已淘汰"

    @staticmethod
    def _record_path(kind: str, record_id: str, links: dict[str, str]) -> str:
        if kind == "policy_version":
            return f"policy/versions/{record_id}.json"
        if kind == "information_package":
            info_id = links["information_id"]
            return f"information/{info_id}/{links.get('stage', 'source')}/records/{record_id}.json"
        if kind == "assertion":
            return f"information/{links['information_id']}/assertions/{record_id}.json"
        if kind == "strategy_line":
            return f"strategies/{record_id}/line.json"
        if kind == "strategy_version":
            return f"strategies/{links['line_id']}/versions/{record_id}.json"
        if kind == "data_source":
            return f"data_sources/{record_id}/source.json"
        if kind == "data_version":
            return f"data_sources/{links['source_id']}/versions/{record_id}.json"
        if kind == "code_package":
            return f"strategies/{links['strategy_line_id']}/code/{record_id}/record.json"
        if kind == "experiment":
            return f"experiments/{record_id}/record.json"
        if kind == "report":
            return f"reports/records/{record_id}.json"
        return f"decisions/{record_id}.json"

    @classmethod
    def _validate_formal(cls, kind: str, content: dict[str, Any]) -> None:
        missing = []
        for field in cls._FORMAL_FIELDS[kind]:
            value = content.get(field)
            if value is None or (isinstance(value, str) and not value.strip()) or (isinstance(value, (list, dict)) and not value):
                missing.append(field)
        if missing:
            raise RecordError(f"formal {kind} missing required fields: " + ", ".join(missing))
        if kind == "decision" and content.get("decision") == "淘汰":
            evidence = content.get("evidence")
            if not isinstance(evidence, str) or not evidence.strip():
                raise RecordError("elimination evidence is required")

