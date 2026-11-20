"""Create a self-contained, redacted evidence bundle from immutable Bronze exports.

The command is intentionally local-first: it reconstructs source-native replay
snapshots from supplied legacy Bronze exports, runs offline code/schema/DQ
quality gates, and records command outcomes plus SHA-256 fingerprints. It does
not contact a live source or Databricks workspace and never reads credentials.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def run_gate(name: str, command: list[str], results: list[dict[str, Any]]) -> bool:
    completed = subprocess.run(command, cwd=ROOT, capture_output=True, text=True)
    results.append(
        {
            "name": name,
            "command": command,
            "exit_code": completed.returncode,
            # Command output is intentionally omitted: it may include paths or
            # third-party diagnostics and is not needed to verify the outcome.
        }
    )
    return completed.returncode == 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--wfp-export", required=True, type=Path, help="Legacy WFP Bronze JSONL export"
    )
    parser.add_argument(
        "--weather-export", required=True, type=Path, help="Legacy Open-Meteo Bronze JSONL export"
    )
    parser.add_argument(
        "--evidence-dir",
        required=True,
        type=Path,
        help="New, empty directory for the evidence bundle",
    )
    args = parser.parse_args()

    wfp_export = args.wfp_export.resolve()
    weather_export = args.weather_export.resolve()
    evidence_dir = args.evidence_dir.resolve()
    if not wfp_export.is_file() or not weather_export.is_file():
        parser.error("--wfp-export and --weather-export must be readable files")
    if evidence_dir.exists():
        parser.error("--evidence-dir must not exist; evidence bundles are immutable")
    evidence_dir.mkdir(parents=True)

    replay_dir = evidence_dir / "replay"
    results: list[dict[str, Any]] = []
    replay_ok = run_gate(
        "source-replay",
        [
            sys.executable,
            "scripts/reconstruct_legacy_bronze_snapshots.py",
            "--wfp-export",
            str(wfp_export),
            "--weather-export",
            str(weather_export),
            "--destination",
            str(replay_dir),
        ],
        results,
    )
    gates = [
        ("quality-contracts", [sys.executable, "scripts/validate_quality_contracts.py"]),
        ("secret-audit", [sys.executable, "scripts/audit_secrets.py"]),
        ("python-tests", [sys.executable, "-m", "pytest", "-q", "tests/unit", "databricks/tests"]),
    ]
    dbt = shutil.which("dbt")
    if dbt is None:
        results.append({"name": "dbt-parse", "command": ["dbt"], "exit_code": 127})
    else:
        gates.extend(
            [
                (
                    "dbt-deps",
                    [
                        dbt,
                        "deps",
                        "--project-dir",
                        "dbt/panganwatch",
                        "--profiles-dir",
                        "dbt/panganwatch",
                    ],
                ),
                (
                    "dbt-parse",
                    [
                        dbt,
                        "parse",
                        "--project-dir",
                        "dbt/panganwatch",
                        "--profiles-dir",
                        "dbt/panganwatch",
                        "--target-path",
                        str(evidence_dir / "dbt-target"),
                    ],
                ),
            ]
        )
    for name, command in gates:
        run_gate(name, command, results)

    input_hashes = {
        "wfp_export": {"path": wfp_export.name, "sha256": sha256(wfp_export)},
        "weather_export": {"path": weather_export.name, "sha256": sha256(weather_export)},
    }
    output_hashes = (
        {
            path.relative_to(evidence_dir).as_posix(): sha256(path)
            for path in replay_dir.rglob("*")
            if path.is_file()
        }
        if replay_dir.exists()
        else {}
    )
    passed = replay_ok and all(item["exit_code"] == 0 for item in results)
    summary = {
        "generated_at_utc": datetime.now(UTC).isoformat(),
        "status": "PASS" if passed else "FAIL",
        "scope": "local source replay and offline quality gates; not a Databricks execution claim",
        "inputs": input_hashes,
        "replay_outputs": output_hashes,
        "gates": results,
    }
    (evidence_dir / "evidence-summary.json").write_text(
        json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    markdown = ["# Reproducibility evidence summary", "", f"**Status:** {summary['status']}", ""]
    markdown.append(
        "This bundle verifies local source replay and offline quality gates. It does not claim a Databricks run."
    )
    markdown.extend(["", "## Inputs"])
    for label, value in input_hashes.items():
        markdown.append(f"- `{label}`: `{value['path']}` — SHA-256 `{value['sha256']}`")
    markdown.extend(["", "## Gates"])
    for result in results:
        markdown.append(f"- {'PASS' if result['exit_code'] == 0 else 'FAIL'} — `{result['name']}`")
    (evidence_dir / "evidence-summary.md").write_text("\n".join(markdown) + "\n", encoding="utf-8")
    print(f"Evidence summary: {evidence_dir / 'evidence-summary.md'}")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
