"""Validate versioned data contracts and static quality-gate configuration.

This gate deliberately does not require a running database or any live source.
Database-backed dbt tests run separately in CI and in the local verification
procedure. Keeping this check offline makes schema and rule regressions visible
before credentials or infrastructure are involved.
"""

from __future__ import annotations

import csv
import json
import sys
from pathlib import Path
from typing import Any

import yaml

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from panganwatch.dq.engine import DQRule
from panganwatch.stream.models import WeatherAlertV1, WeatherCurrentV1


def load_yaml(path: Path) -> dict[str, Any]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path} must contain a YAML mapping")
    return data


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def validate_dq_rules() -> int:
    rules_path = PROJECT_ROOT / "config" / "dq_rules.yml"
    data = load_yaml(rules_path)
    entries = data.get("rules")
    require(isinstance(entries, list) and entries, "DQ rules must be a non-empty list")
    rules = [DQRule.model_validate(item) for item in entries]
    ids = [rule.rule_id for rule in rules]
    require(len(ids) == len(set(ids)), "DQ rule IDs must be unique")
    require({rule.severity for rule in rules} <= {"error", "warn"}, "Invalid DQ severity")
    require(
        all(rule.owner and rule.description for rule in rules),
        "DQ rules need owner and description",
    )

    coverage = next((rule for rule in rules if rule.rule_id == "HP-014"), None)
    require(coverage is not None, "HP-014 province coverage rule is required")
    require(coverage.severity == "warn", "HP-014 must remain warn-level, not hidden or blocking")
    require(coverage.params.get("expected_distinct") == 38, "HP-014 must check all 38 provinces")
    require(coverage.params.get("min_ratio") == 1.0, "HP-014 must not weaken the coverage gate")
    require("34/38" in coverage.description, "HP-014 must disclose the 34/38 coverage gap")
    return len(rules)


def validate_contracts() -> int:
    expected = {
        "weather_current_v1.json": WeatherCurrentV1.model_json_schema(),
        "weather_alert_v1.json": WeatherAlertV1.model_json_schema(),
    }
    for filename, generated in expected.items():
        path = PROJECT_ROOT / "contracts" / filename
        committed = json.loads(path.read_text(encoding="utf-8"))
        require(committed == generated, f"{filename} is stale; run `make contracts`")
        require(committed.get("type") == "object", f"{filename} must be an object schema")
        require(committed.get("required"), f"{filename} must define required fields")
    return len(expected)


def validate_dbt_metadata() -> tuple[int, int]:
    project = load_yaml(PROJECT_ROOT / "dbt" / "panganwatch" / "dbt_project.yml")
    require(project.get("name") == "panganwatch", "dbt project name must be panganwatch")
    schema_paths = [
        PROJECT_ROOT / "dbt" / "panganwatch" / "models" / "staging" / "schema.yml",
        PROJECT_ROOT / "dbt" / "panganwatch" / "models" / "marts" / "schema.yml",
        PROJECT_ROOT / "dbt" / "panganwatch" / "seeds" / "schema.yml",
    ]
    documented_models = 0
    documented_seeds = 0
    for path in schema_paths:
        data = load_yaml(path)
        require(data.get("version") == 2, f"{path} must use dbt schema version 2")
        for model in data.get("models", []):
            require(
                model.get("name") and model.get("description"), f"Invalid model metadata in {path}"
            )
            documented_models += 1
        for seed in data.get("seeds", []):
            require(
                seed.get("name") and seed.get("description"), f"Invalid seed metadata in {path}"
            )
            documented_seeds += 1

    province_path = PROJECT_ROOT / "dbt" / "panganwatch" / "seeds" / "ref_provinsi.csv"
    with province_path.open(encoding="utf-8", newline="") as handle:
        provinces = list(csv.DictReader(handle))
    require(len(provinces) == 38, "ref_provinsi.csv must contain exactly 38 provinces")
    require(len({row["kode_bps"] for row in provinces}) == 38, "Province codes must be unique")
    return documented_models, documented_seeds


def main() -> int:
    try:
        rules = validate_dq_rules()
        contracts = validate_contracts()
        models, seeds = validate_dbt_metadata()
    except (OSError, ValueError, yaml.YAMLError, json.JSONDecodeError) as exc:
        print(f"QUALITY CONTRACTS: FAIL — {exc}", file=sys.stderr)
        return 1
    print(
        "QUALITY CONTRACTS: PASS "
        f"({rules} DQ rules, {contracts} Kafka schemas, {models} dbt models, {seeds} dbt seeds)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
