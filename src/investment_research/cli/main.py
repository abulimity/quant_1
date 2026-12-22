import argparse
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Sequence

import pandas as pd
from investment_research.records import RecordService
from investment_research.contracts.specs import build_code_brief, build_information_brief, build_rules_brief
from investment_research.contracts.validator import (
    CodePackageError,
    validate_code_package,
    validate_code_package_format,
)
from investment_research.evaluation import strategy_line_progress
from investment_research.execution.runner import run_experiment
from investment_research.reports import build_line_report
from investment_research.storage import BackupError, RecordError, create_backup, restore_backup


def _content(value: str) -> dict:
    path = Path(value)
    raw = path.read_text(encoding="utf-8") if path.is_file() else value
    parsed = json.loads(raw)
    if not isinstance(parsed, dict):
        raise RecordError("content must be a JSON object")
    return parsed


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="investment-research")
    parser.add_argument("--data-dir", type=Path, default=Path("data/research"))
    commands = parser.add_subparsers(dest="group", required=True)

    policy = commands.add_parser("policy")
    policy_commands = policy.add_subparsers(dest="action", required=True)
    pcreate = policy_commands.add_parser("create")
    pcreate.add_argument("--content", required=True)
    pcreate.add_argument("--reason", required=True)
    policy_commands.add_parser("list")

    info = commands.add_parser("info")
    info_commands = info.add_subparsers(dest="action", required=True)
    iimport = info_commands.add_parser("import")
    iimport.add_argument("--file", type=Path, required=True)
    iimport.add_argument("--stage", choices=["source", "draft", "edited"], required=True)
    iimport.add_argument("--id")
    iconfirm = info_commands.add_parser("confirm")
    iconfirm.add_argument("information_id")
    iconfirm.add_argument("--file", type=Path)
    iassertion = info_commands.add_parser("assertion")
    iassertion.add_argument("information_id")
    iassertion.add_argument("--content", required=True)
    info_commands.add_parser("list")

    strategy = commands.add_parser("strategy")
    strategy_commands = strategy.add_subparsers(dest="action", required=True)
    screate = strategy_commands.add_parser("create")
    screate.add_argument("--content", required=True)
    sversion = strategy_commands.add_parser("version")
    sversion.add_argument("line_id")
    sversion.add_argument("--content", required=True)
    sversion.add_argument("--reason", required=True)
    sversion.add_argument("--confirmed", action="store_true")
    strategy_commands.add_parser("list")
    progress = strategy_commands.add_parser("progress")
    progress.add_argument("line_id")
    report = strategy_commands.add_parser("report")
    report.add_argument("line_id")

    experiment = commands.add_parser("experiment")
    experiment_commands = experiment.add_subparsers(dest="action", required=True)
    run = experiment_commands.add_parser("run")
    run.add_argument("code_id")
    run.add_argument("data_version_id")
    run.add_argument("--start", required=True)
    run.add_argument("--end", required=True)
    run.add_argument("--params", required=True)
    run.add_argument("--cost-model", required=True)
    run.add_argument("--frequency", required=True)
    run.add_argument("--timezone", required=True)
    run.add_argument("--thresholds", default="{}")
    run.add_argument("--benchmark")
    run.add_argument("--random-seed", type=int)

    experiments = experiment_commands.add_parser("list")

    evaluation = commands.add_parser("evaluation")
    evaluation_commands = evaluation.add_subparsers(dest="action", required=True)
    evaluation_show = evaluation_commands.add_parser("show")
    evaluation_show.add_argument("experiment_id")

    report = commands.add_parser("report")
    report_commands = report.add_subparsers(dest="action", required=True)
    report_generate = report_commands.add_parser("generate")
    report_generate.add_argument("line_id")

    contract = commands.add_parser("contract")
    contract_commands = contract.add_subparsers(dest="action", required=True)
    contract_commands.add_parser("info")
    crules = contract_commands.add_parser("rules")
    crules.add_argument("version_id")
    ccode = contract_commands.add_parser("code")
    ccode.add_argument("code_id")
    ccode.add_argument("strategy_line_id")
    ccode.add_argument("strategy_version_id")
    ccode.add_argument("rules_version_id")

    code = commands.add_parser("code")
    code_commands = code.add_subparsers(dest="action", required=True)
    submit = code_commands.add_parser("submit")
    submit.add_argument("package_dir", type=Path)
    submit.add_argument("--confirmed", action="store_true")
    submit.add_argument("--data", type=Path)
    submit.add_argument("--params", default="{}")
    submit.add_argument("--context")
    validate = code_commands.add_parser("validate")
    validate.add_argument("code_id")
    validate.add_argument("--data", type=Path, required=True)
    validate.add_argument("--params", required=True)
    validate.add_argument("--context", required=True)

    data = commands.add_parser("data")
    data_commands = data.add_subparsers(dest="action", required=True)
    dregister = data_commands.add_parser("register")
    dregister.add_argument("--content", required=True)
    dregister.add_argument("--source-id")
    dregister.add_argument("--reason")
    dregister.add_argument("--confirmed", action="store_true")
    data_commands.add_parser("list")

    decision = commands.add_parser("decision")
    decision_commands = decision.add_subparsers(dest="action", required=True)
    drecord = decision_commands.add_parser("record")
    drecord.add_argument("version_id")
    drecord.add_argument("decision", choices=["继续研究", "淘汰"])
    drecord.add_argument("--reason", required=True)
    drecord.add_argument("--evidence")
    decision_commands.add_parser("list")

    backup = commands.add_parser("backup")
    backup_commands = backup.add_subparsers(dest="action", required=True)
    create = backup_commands.add_parser("create")
    create.add_argument("--archive", type=Path, required=True)
    restore = backup_commands.add_parser("restore")
    restore.add_argument("--archive", type=Path, required=True)
    restore.add_argument("--target", type=Path)

    record = commands.add_parser("record")
    record_commands = record.add_subparsers(dest="action", required=True)
    show = record_commands.add_parser("show")
    show.add_argument("record_id")
    listing = record_commands.add_parser("list")
    listing.add_argument("kind")
    revision = record_commands.add_parser("version")
    revision.add_argument("record_id")
    revision.add_argument("--content", required=True)
    revision.add_argument("--reason", required=True)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    service = RecordService(args.data_dir)
    try:
        if args.group == "policy" and args.action == "create":
            result = service.create("policy_version", _content(args.content), version=1, reason=args.reason)
        elif args.group == "policy":
            result = service.list("policy_version")
        elif args.group == "info" and args.action == "import":
            result = service.import_information(args.id or service.new_id("information"), args.file, stage=args.stage)
        elif args.group == "info" and args.action == "confirm":
            result = service.confirm_information(args.information_id, args.file)
        elif args.group == "info" and args.action == "assertion":
            result = service.create("assertion", _content(args.content), links={"information_id": args.information_id})
        elif args.group == "info":
            result = service.list("information_package")
        elif args.group == "strategy" and args.action == "create":
            result = service.create("strategy_line", _content(args.content))
        elif args.group == "strategy" and args.action == "version":
            prior = [item for item in service.list("strategy_version") if item["links"].get("line_id") == args.line_id]
            previous = max(prior, key=lambda item: item.get("version", 0), default=None)
            result = service.create(
                "strategy_version", _content(args.content), links={"line_id": args.line_id},
                version=previous["version"] + 1 if previous else 1, previous=previous["id"] if previous else None,
                reason=args.reason, status="正式" if args.confirmed else "草稿",
            )
        elif args.group == "strategy" and args.action == "progress":
            result = strategy_line_progress(service, args.line_id)
        elif args.group == "strategy" and args.action == "report":
            result = build_line_report(service, args.line_id)
        elif args.group == "strategy":
            result = service.list("strategy_version")
        elif args.group == "experiment" and args.action == "run":
            result = run_experiment(
                service, args.code_id, args.data_version_id,
                start=args.start, end=args.end, params=_content(args.params),
                cost_model=_content(args.cost_model), frequency=args.frequency, timezone=args.timezone,
                thresholds=_content(args.thresholds), benchmark=args.benchmark, random_seed=args.random_seed,
            )
        elif args.group == "experiment":
            result = service.list("experiment")
        elif args.group == "evaluation":
            experiment_record = service.get(args.experiment_id)
            if experiment_record["kind"] != "experiment":
                raise RecordError("evaluation target must be an experiment")
            outputs = service.root / experiment_record["content"]["paths"]["outputs"]
            result = {
                "experiment_id": args.experiment_id,
                "metrics": json.loads((outputs / "metrics.json").read_text(encoding="utf-8")),
                "evaluation": json.loads((outputs / "evaluation.json").read_text(encoding="utf-8")),
            }
        elif args.group == "report":
            result = build_line_report(service, args.line_id)
        elif args.group == "data" and args.action == "register" and args.source_id:
            result = service.create("data_version", _content(args.content), links={"source_id": args.source_id}, version=1, reason=args.reason or "Initial", status="正式" if args.confirmed else "草稿")
        elif args.group == "data" and args.action == "register":
            result = service.create("data_source", _content(args.content))
        elif args.group == "data":
            result = service.list("data_source") + service.list("data_version")
        elif args.group == "decision" and args.action == "record":
            result = service.decide_strategy(args.version_id, args.decision, reason=args.reason, evidence=args.evidence)
        elif args.group == "decision":
            result = service.list("decision")
        elif args.group == "backup" and args.action == "create":
            result = {"archive": str(create_backup(service.root, args.archive)), "status": "created"}
        elif args.group == "backup":
            target = (args.target or service.root).resolve()
            rollback = restore_backup(args.archive, target)
            result = {"target": str(target), "rollback": str(rollback) if rollback else None, "status": "restored"}
        elif args.group == "contract" and args.action == "info":
            print(build_information_brief())
            return 0
        elif args.group == "contract" and args.action == "rules":
            print(build_rules_brief(service, args.version_id))
            return 0
        elif args.group == "contract":
            print(build_code_brief(args.code_id, args.strategy_line_id, args.strategy_version_id, args.rules_version_id))
            return 0
        elif args.group == "code" and args.action == "submit":
            manifest = validate_code_package_format(args.package_dir)
            if args.confirmed:
                if args.data is None or args.context is None:
                    raise CodePackageError("confirmed code package requires --data and --context for interface validation")
                data_path = args.data
                data = pd.read_parquet(data_path) if data_path.suffix.lower() == ".parquet" else pd.read_csv(data_path, index_col=0, parse_dates=True)
                validate_code_package(args.package_dir, data=data, params=_content(args.params), context=_content(args.context))
            code_id = manifest.get("code_id", "")
            line_id = manifest.get("strategy_line_id", "")
            service.get(line_id)
            destination = service.root / "strategies" / line_id / "code" / code_id
            if destination.exists():
                raise RecordError(f"code package already exists: {code_id}")
            destination.parent.mkdir(parents=True, exist_ok=True)
            staging = Path(tempfile.mkdtemp(prefix=".code-", dir=destination.parent))
            try:
                shutil.copytree(args.package_dir, staging, dirs_exist_ok=True)
                os.rename(staging, destination)
            except Exception:
                shutil.rmtree(staging, ignore_errors=True)
                raise
            digest = hashlib.sha256((destination / "manifest.json").read_bytes()).hexdigest()
            result = service.create("code_package", {"package_path": destination.relative_to(service.root).as_posix(), "manifest_hash": digest}, links={"strategy_line_id": line_id, "strategy_version_id": manifest.get("strategy_version_id", "")}, record_id=code_id, status="正式" if args.confirmed else "草稿")
        elif args.group == "code":
            record = service.get(args.code_id)
            if record["kind"] != "code_package":
                raise RecordError("record is not a code package")
            data_path = args.data
            data = pd.read_parquet(data_path) if data_path.suffix.lower() == ".parquet" else pd.read_csv(data_path, index_col=0, parse_dates=True)
            manifest = validate_code_package(service.root / record["content"]["package_path"], data=data, params=_content(args.params), context=_content(args.context))
            result = {"validated_code_id": manifest["code_id"], "status": "valid"}
        elif args.group == "record" and args.action == "show":
            result = service.get(args.record_id)
        elif args.group == "record" and args.action == "list":
            result = service.list(args.kind)
        else:
            result = service.revise(args.record_id, _content(args.content), reason=args.reason)
        if isinstance(result, dict):
            result = {"record": result, "next_step": "使用 record show 查询记录，或继续创建关联记录。"}
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (RecordError, BackupError, CodePackageError, ValueError, OSError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
