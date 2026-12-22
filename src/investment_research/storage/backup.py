import hashlib
import json
import os
import shutil
import tempfile
import zipfile
from pathlib import Path, PurePosixPath
from uuid import uuid4


class BackupError(ValueError):
    """Raised when a backup archive is unsafe or incomplete."""


_MANIFEST = "__backup_manifest__.json"
_SECRET_NAMES = {".env", "credentials", "credentials.json", "secrets", "secrets.json"}
_SECRET_SUFFIXES = {".pem", ".key"}


def create_backup(source: Path, archive: Path) -> Path:
    source = Path(source).resolve()
    archive = Path(archive).resolve()
    if not source.is_dir():
        raise BackupError(f"source directory not found: {source}")
    if archive == source or source in archive.parents:
        raise BackupError("archive must be outside the source directory")
    archive.parent.mkdir(parents=True, exist_ok=True)
    files = {}
    for path in sorted(p for p in source.rglob("*") if p.is_file() and not p.is_symlink() and not _is_secret(p)):
        relative = path.relative_to(source).as_posix()
        files[relative] = hashlib.sha256(path.read_bytes()).hexdigest()
    manifest = json.dumps({"schema_version": 1, "files": files}, sort_keys=True, indent=2).encode("utf-8")
    fd, temp_name = tempfile.mkstemp(prefix=f".{archive.name}.", suffix=".tmp", dir=archive.parent)
    os.close(fd)
    temp = Path(temp_name)
    try:
        with zipfile.ZipFile(temp, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for relative in files:
                zf.write(source / Path(*PurePosixPath(relative).parts), relative)
            zf.writestr(_MANIFEST, manifest)
        os.replace(temp, archive)
    finally:
        temp.unlink(missing_ok=True)
    return archive


def restore_backup(archive: Path, target: Path) -> Path | None:
    archive = Path(archive).resolve()
    target = Path(target).resolve()
    if not archive.is_file():
        raise BackupError(f"archive not found: {archive}")
    if target.exists() and not target.is_dir():
        raise BackupError("restore target must be a directory")
    target.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{target.name}.restore-", dir=target.parent))
    rollback = target.with_name(f"{target.name}.rollback-{uuid4().hex}")
    moved_target = False
    try:
        try:
            with zipfile.ZipFile(archive, "r") as zf:
                manifest = _read_manifest(zf)
                entries = {}
                for info in zf.infolist():
                    if info.filename == _MANIFEST:
                        continue
                    relative = _safe_path(info.filename)
                    name = relative.as_posix()
                    if info.is_dir() or name in entries:
                        raise BackupError(f"invalid archive entry: {info.filename}")
                    if _is_secret(Path(info.filename)):
                        raise BackupError("archive contains a credential file")
                    if (info.external_attr >> 16) & 0o170000 == 0o120000:
                        raise BackupError("archive contains a symbolic link")
                    entries[name] = info
                if set(entries) != set(manifest):
                    raise BackupError("archive file list does not match its manifest")
                for relative, info in entries.items():
                    content = zf.read(info)
                    if hashlib.sha256(content).hexdigest() != manifest[relative]:
                        raise BackupError(f"file hash mismatch: {relative}")
                    destination = staging / Path(*PurePosixPath(relative).parts)
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    destination.write_bytes(content)
        except (OSError, zipfile.BadZipFile, json.JSONDecodeError, KeyError) as exc:
            if isinstance(exc, BackupError):
                raise
            raise BackupError(f"invalid backup archive: {exc}") from exc
        _validate_restored_records(staging)
        if target.exists():
            os.replace(target, rollback)
            moved_target = True
        try:
            os.replace(staging, target)
        except OSError:
            if moved_target and rollback.exists():
                os.replace(rollback, target)
                moved_target = False
            raise
        return rollback if moved_target else None
    except BackupError:
        raise
    except OSError as exc:
        raise BackupError(f"restore failed: {exc}") from exc
    finally:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)


def _read_manifest(zf: zipfile.ZipFile) -> dict[str, str]:
    try:
        raw = json.loads(zf.read(_MANIFEST))
    except (KeyError, json.JSONDecodeError) as exc:
        raise BackupError("backup manifest is missing or invalid") from exc
    if not isinstance(raw, dict) or raw.get("schema_version") != 1 or not isinstance(raw.get("files"), dict):
        raise BackupError("backup manifest schema is invalid")
    files = raw["files"]
    for relative, digest in files.items():
        _safe_path(relative)
        if not isinstance(digest, str) or len(digest) != 64:
            raise BackupError("backup manifest hash is invalid")
    return files


def _safe_path(value: str) -> PurePosixPath:
    path = PurePosixPath(value)
    if not value or path.is_absolute() or ".." in path.parts or "\\" in value or ":" in value or _MANIFEST == value:
        raise BackupError(f"unsafe archive path: {value}")
    return path


def _is_secret(path: Path) -> bool:
    name = path.name.lower()
    return name == ".env" or name.startswith(".env.") or name in _SECRET_NAMES or path.suffix.lower() in _SECRET_SUFFIXES


def _validate_restored_records(root: Path) -> None:
    from investment_research.records import RecordService
    from investment_research.reports import build_line_report
    from investment_research.storage.json_store import RecordError

    service = RecordService(root)
    try:
        records = []
        for kind in service._PREFIX:
            if kind not in {"information", "information_package"}:
                records.extend(service.list(kind))
        by_id = {record["id"]: record for record in records}
        information_ids = {
            record["links"].get("information_id")
            for record in service.list("information_package")
        }
        for record in records:
            for key, target in record["links"].items():
                if key.endswith("_id") and target not in by_id and target not in information_ids:
                    raise RecordError(f"restored record link is missing: {record['id']} -> {target}")
        for line in service.list("strategy_line"):
            build_line_report(service, line["id"])
    except (RecordError, OSError, ValueError, KeyError) as exc:
        raise BackupError(f"restored records are invalid: {exc}") from exc
