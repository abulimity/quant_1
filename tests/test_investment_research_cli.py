import json

from investment_research.cli import main


def test_cli_creates_and_lists_policy_records(tmp_path, capsys):
    assert main(["--data-dir", str(tmp_path), "policy", "create", "--content", '{"amount": 1000}', "--reason", "Initial"]) == 0
    first = json.loads(capsys.readouterr().out)["record"]
    assert first["kind"] == "policy_version"

    assert main(["--data-dir", str(tmp_path), "policy", "list"]) == 0
    listed = json.loads(capsys.readouterr().out)
    assert [r["id"] for r in listed] == [first["id"]]


def test_cli_reports_invalid_content_and_nonzero_exit(tmp_path, capsys):
    assert main(["--data-dir", str(tmp_path), "policy", "create", "--content", "{}", "--reason", "Initial"]) != 0
    assert "content" in capsys.readouterr().err
import json

import numpy as np
import pandas as pd

from investment_research.cli import main
from investment_research.records import RecordService


def test_contract_info_command_prints_instructions(tmp_path, capsys):
    assert main(["--data-dir", str(tmp_path), "contract", "info"]) == 0
    assert "assertions" in capsys.readouterr().out


def test_code_submit_copies_package_and_registers_it(tmp_path, capsys):
    service = RecordService(tmp_path / "research")
    line = service.create("strategy_line", {"name": "Trend", "hypothesis": "Persist"})
    package = tmp_path / "submitted"
    package.mkdir()
    manifest = {
        "code_id": "code_123", "strategy_line_id": line["id"],
        "strategy_version_id": "version_123", "rules_version_id": "rules_123",
        "entry_point": "build_targets", "params": {}, "interface_version": 1,
        "input_output_version": 1,
    }
    (package / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    (package / "strategy.py").write_text("import pandas as pd\ndef build_targets(data, params, context): return pd.DataFrame({'AAA': 0.5}, index=data.index)", encoding="utf-8")
    (package / "requirements.txt").write_text("", encoding="utf-8")
    (package / "README.md").write_text("Test package", encoding="utf-8")

    assert main(["--data-dir", str(tmp_path / "research"), "code", "submit", str(package)]) == 0
    result = json.loads(capsys.readouterr().out)["record"]
    saved = tmp_path / "research" / result["content"]["package_path"]
    assert result["id"] == "code_123"
    assert (saved / "strategy.py").is_file()
    data = tmp_path / "prices.csv"
    data.write_text("date,AAA\n2024-01-02,10\n", encoding="utf-8")
    assert main(["--data-dir", str(tmp_path / "research"), "code", "validate", "code_123", "--data", str(data), "--params", "{}", "--context", '{"assets": ["AAA"]}']) == 0
    assert json.loads(capsys.readouterr().out)["record"]["status"] == "valid"


def test_confirmed_code_submit_rejects_invalid_strategy_before_saving(tmp_path, capsys):
    service = RecordService(tmp_path / "research")
    line = service.create("strategy_line", {"name": "Trend", "hypothesis": "Persist"})
    package = tmp_path / "bad-submitted"
    package.mkdir()
    manifest = {
        "code_id": "code_bad", "strategy_line_id": line["id"],
        "strategy_version_id": "version_123", "rules_version_id": "rules_123",
        "entry_point": "build_targets", "params": {}, "interface_version": 1,
        "input_output_version": 1,
    }
    (package / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    (package / "strategy.py").write_text(
        "import pandas as pd\ndef build_targets(data, params, context): return pd.DataFrame({'AAA': [2.0]}, index=data.index)",
        encoding="utf-8",
    )
    (package / "requirements.txt").write_text("pandas\n", encoding="utf-8")
    (package / "README.md").write_text("bad weights", encoding="utf-8")
    data = tmp_path / "prices.csv"
    data.write_text("date,AAA\n2024-01-02,10\n", encoding="utf-8")

    code = main([
        "--data-dir", str(tmp_path / "research"), "code", "submit", str(package),
        "--confirmed", "--data", str(data), "--context", '{"assets": ["AAA"]}',
    ])

    assert code == 2
    assert "sum" in capsys.readouterr().err
    assert service.list("code_package") == []
    assert not (tmp_path / "research" / "strategies" / line["id"] / "code" / "code_bad").exists()
import json

from investment_research.cli import main


def test_cli_creates_and_restores_a_backup(tmp_path, capsys):
    source = tmp_path / "research"
    source.mkdir()
    (source / "record.json").write_text('{"id": "p1"}', encoding="utf-8")
    archive = tmp_path / "backup.zip"

    assert main(["--data-dir", str(source), "backup", "create", "--archive", str(archive)]) == 0
    assert json.loads(capsys.readouterr().out)["record"]["status"] == "created"
    (source / "record.json").write_text("changed", encoding="utf-8")

    assert main(["--data-dir", str(source), "backup", "restore", "--archive", str(archive)]) == 0
    assert json.loads(capsys.readouterr().out)["record"]["status"] == "restored"
    assert (source / "record.json").read_text(encoding="utf-8") == '{"id": "p1"}'


def test_cli_completes_research_and_failure_lifecycle(tmp_path, capsys):
    root = tmp_path / "research"

    def run(*args):
        assert main(["--data-dir", str(root), *args]) == 0
        output = capsys.readouterr().out
        return json.loads(output) if output.lstrip().startswith(("{", "[")) else output

    run("policy", "create", "--content", '{"capital": 10000, "purpose": "长期增值", "horizon": "10 年", "max_drawdown": 0.2}', "--reason", "initial")
    source = tmp_path / "paper.md"
    source.write_text("research source", encoding="utf-8")
    run("info", "import", "--file", str(source), "--stage", "source", "--id", "info_001")
    run("info", "import", "--file", str(source), "--stage", "edited", "--id", "info_001")
    run("info", "confirm", "info_001")
    run("info", "assertion", "info_001", "--content", '{"claim":"trend persists"}')
    line = run("strategy", "create", "--content", '{"name":"trend","hypothesis":"trend persists"}') ["record"]
    rules = json.dumps({
        "rules": "hold above average", "assets": ["510300"], "frequency": "monthly",
        "available_at": "month end after close", "parameters": {"lookback": 2},
        "trading_rules": "hold on trend", "costs": "commission and slippage",
        "benchmark": "510300", "invalidation": "trend stops working",
    }, ensure_ascii=False)
    version = run("strategy", "version", line["id"], "--content", rules, "--reason", "initial", "--confirmed")["record"]
    run("contract", "rules", version["id"])
    run("contract", "code", "code_good", line["id"], version["id"], "rules_001")

    prices_dir = root / "datasets"
    prices_dir.mkdir(parents=True)
    prices = prices_dir / "prices.csv"
    dates = pd.bdate_range("2024-01-02", "2024-04-30")
    prices_frame = pd.DataFrame(
        {"510300": np.linspace(3.0, 3.8, len(dates)), "510300_open": np.linspace(3.0, 3.8, len(dates)) * 1.001},
        index=dates,
    )
    prices_frame.to_csv(prices, index_label="date")
    package = tmp_path / "good-package"
    package.mkdir()

    def write_package(folder, code_id, value):
        manifest = {"code_id": code_id, "strategy_line_id": line["id"], "strategy_version_id": version["id"], "rules_version_id": "rules_001", "entry_point": "build_targets", "params": {}, "interface_version": 1, "input_output_version": 1}
        (folder / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        if value == "monthly_trend":
            source = "import pandas as pd\ndef build_targets(data, params, context):\n monthly = data['510300'].resample('ME').last()\n signal = (monthly > monthly.rolling(2).mean()).shift(1).astype('boolean').fillna(False).astype(float)\n weights = signal.reindex(data.index, method='ffill').fillna(0.0)\n return pd.DataFrame({'510300': weights}, index=data.index)\n"
        else:
            source = f"import pandas as pd\ndef build_targets(data, params, context): return pd.DataFrame({{'510300': {value}}}, index=data.index)\n"
        (folder / "strategy.py").write_text(source, encoding="utf-8")
        (folder / "requirements.txt").write_text("", encoding="utf-8")
        (folder / "README.md").write_text("local test strategy", encoding="utf-8")

    write_package(package, "code_good", "monthly_trend")
    data_source = run("data", "register", "--content", '{"name":"local prices", "purpose":"backtest"}') ["record"]
    data_content = {"assets": ["510300"], "open_columns": {"510300": "510300_open"}, "frequency": "daily", "timezone": "UTC", "available_at": "2024-04-30T23:59:59+00:00", "fields": ["510300", "510300_open"], "files": ["datasets/prices.csv"]}
    data_version = run("data", "register", "--content", json.dumps(data_content), "--source-id", data_source["id"], "--reason", "initial", "--confirmed")["record"]
    run("code", "submit", str(package), "--confirmed", "--data", str(prices), "--context", '{"assets":["510300"]}')
    experiment = run("experiment", "run", "code_good", data_version["id"], "--start", "2024-01-02", "--end", "2024-04-30", "--params", "{}", "--cost-model", '{"commission_bps":1,"slippage_bps":1,"cash_rate":0,"gap_delay_pct":0.05}', "--frequency", "monthly", "--timezone", "UTC", "--thresholds", '{"max_drawdown":{"min":-1}}', "--benchmark", "510300")["record"]
    assert experiment["content"]["state"] == "formal"
    assert (root / experiment["content"]["paths"]["outputs"] / "equity.png").is_file()
    evaluation = run("evaluation", "show", experiment["id"])["record"]
    assert evaluation["evaluation"]["criteria"][0]["satisfied"] is True
    assert "decision" not in evaluation["evaluation"]
    progress = run("strategy", "progress", line["id"])
    assert progress["record"]["minimum_backtest_complete"] is True
    run("decision", "record", version["id"], "继续研究", "--reason", "样例完成")
    report = run("report", "generate", line["id"])
    report_text = (root / report["record"]["path"]).read_text(encoding="utf-8")
    assert experiment["id"] in report_text
    assert data_version["id"] in report_text

    failed_package = tmp_path / "failed-package"
    failed_package.mkdir()
    write_package(failed_package, "code_bad", "1.5")
    run("code", "submit", str(failed_package))
    failed = run("experiment", "run", "code_bad", data_version["id"], "--start", "2024-01-02", "--end", "2024-04-30", "--params", "{}", "--cost-model", '{"commission_bps":1,"slippage_bps":1,"cash_rate":0,"gap_delay_pct":0.05}', "--frequency", "monthly", "--timezone", "UTC")["record"]
    assert failed["content"]["state"] == "failed"
    assert (root / failed["content"]["paths"]["errors"] / "error.json").is_file()
    version2 = run("strategy", "version", line["id"], "--content", rules, "--reason", "failure check", "--confirmed")["record"]
    run("decision", "record", version2["id"], "淘汰", "--reason", "接口校验失败", "--evidence", failed["id"])

    archive = tmp_path / "research.zip"
    run("backup", "create", "--archive", str(archive))
    prices.write_text("changed", encoding="utf-8")
    run("backup", "restore", "--archive", str(archive))
    assert "2024-01-02" in prices.read_text(encoding="utf-8")
