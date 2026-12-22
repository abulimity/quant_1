"""Research-line progress derived from saved records."""

from investment_research.storage import RecordError


def strategy_line_progress(service, strategy_line_id: str) -> dict:
    line = service.get(strategy_line_id)
    if line["kind"] != "strategy_line":
        raise RecordError("progress target must be a strategy_line")

    versions = [item for item in service.list("strategy_version") if item["links"].get("line_id") == strategy_line_id]
    versions = sorted(versions, key=lambda item: (item.get("version", 0), item["created_at"]))
    version_ids = {item["id"] for item in versions}
    decisions = [item for item in service.list("decision") if item["links"].get("strategy_version_id") in version_ids]
    experiments = [
        item for item in service.list("experiment")
        if item["links"].get("strategy_line_id") == strategy_line_id
        or item["links"].get("strategy_version_id") in version_ids
    ]
    version_status = {item["id"]: service.strategy_status(item["id"]) for item in versions}
    formal_backtest = any(item["content"].get("state") == "formal" for item in experiments)
    return {
        "strategy_line_id": strategy_line_id,
        "hypothesis_confirmed": any(item["status"] == "正式" for item in versions),
        "minimum_backtest_complete": formal_backtest,
        "robustness": "未实现",
        "versions": [
            {"id": item["id"], "version": item.get("version"), "status": version_status[item["id"]], "record_status": item["status"]}
            for item in versions
        ],
        "experiments": [
            {"id": item["id"], "state": item["content"].get("state", "unknown"), "status": item["status"], "version_id": item["links"].get("strategy_version_id")}
            for item in experiments
        ],
        "decisions": [
            {"id": item["id"], "decision": item["content"].get("decision"), "reason": item["content"].get("reason"), "version_id": item["links"].get("strategy_version_id")}
            for item in decisions
        ],
    }
