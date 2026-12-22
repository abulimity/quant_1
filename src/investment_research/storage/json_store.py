import json
import os
import tempfile
from pathlib import Path, PurePosixPath
from typing import Any


class RecordError(ValueError):
    """Raised when a record path or record is invalid."""


class JsonStore:
    def __init__(self, root: Path):
        self.root = Path(root).resolve()

    def write(self, relative_path: str, record: dict[str, Any]) -> Path:
        target = self._path(relative_path)
        self._validate(record)
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(record, ensure_ascii=False, indent=2) + "\n"
        fd, temp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=target.parent)
        temp = Path(temp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            try:
                os.link(temp, target)
            except FileExistsError as exc:
                raise RecordError(f"record already exists: {relative_path}") from exc
            return target
        finally:
            temp.unlink(missing_ok=True)

    def read(self, relative_path: str) -> dict[str, Any]:
        path = self._path(relative_path)
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise RecordError(f"invalid JSON: {relative_path}") from exc
        except OSError as exc:
            raise RecordError(f"cannot read record: {relative_path}") from exc
        self._validate(record)
        return record

    def list(self, relative_dir: str) -> list[dict[str, Any]]:
        directory = self._path(relative_dir)
        if not directory.exists():
            return []
        return [self.read(path.relative_to(self.root).as_posix()) for path in sorted(directory.glob("*.json"))]

    def _path(self, relative_path: str) -> Path:
        pure = PurePosixPath(relative_path)
        if pure.is_absolute() or not pure.parts or ".." in pure.parts:
            raise RecordError("invalid record path")
        path = (self.root / Path(*pure.parts)).resolve()
        if path != self.root and self.root not in path.parents:
            raise RecordError("invalid record path")
        return path

    @staticmethod
    def _validate(record: Any) -> None:
        required = {"id", "kind", "schema_version", "created_at", "updated_at", "status", "links", "content"}
        if not isinstance(record, dict) or required - record.keys():
            raise RecordError("record missing required fields: " + ", ".join(sorted(required - record.keys())) if isinstance(record, dict) else "record must be an object")
        if not isinstance(record["id"], str) or not record["id"]:
            raise RecordError("id must be a non-empty string")
        if not isinstance(record["kind"], str) or not record["kind"]:
            raise RecordError("kind must be a non-empty string")
        if record["schema_version"] != 1:
            raise RecordError("schema_version must be 1")
        if record["status"] not in {"草稿", "正式", "作废"}:
            raise RecordError("invalid status")
        if not isinstance(record["links"], dict) or not isinstance(record["content"], dict):
            raise RecordError("links and content must be objects")
