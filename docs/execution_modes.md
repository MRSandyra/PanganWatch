# Verifying local and Databricks execution

PanganWatch has two intentionally different execution paths. They share reference data, data contracts, and quality policy, but neither should be used as evidence that the other one ran.

| Concern | Local pipeline | Databricks batch pipeline |
|---|---|---|
| Purpose | Development and retained operational path | Reproducible Lakehouse migration/replay |
| Storage | MongoDB Bronze; PostgreSQL Silver, Gold, and governance | Unity Catalog Volume landing; Delta Bronze, Silver, Gold, and governance |
| Orchestration | Airflow for scheduled batch work; Kafka runs independently for current weather | Manual-only sequential `panganwatch_batch` job |
| Inputs | Configured source fetches and local retained Bronze data | Immutable, checksummed WFP CSV and Open-Meteo JSONL snapshots only |
| Quality gate | Python DQ engine records results/quarantine; dbt seed/model tests run against PostgreSQL | Databricks quality notebook blocks Gold only on `error` failures; warn findings remain visible |
| Evidence | `governance.pipeline_runs`, `governance.dq_results`, generated report and local evidence bundle | Job run ID, Delta reconciliation results, and sanitized migration evidence |
| What it does not prove | A cloud job or Delta table state | Local Docker services, Airflow, or Kafka state |

## Local verification

Start the local services and run the pipeline checks with credentials in an untracked `.env` file:

```powershell
make up
make test-all
make quality-contracts
make secret-audit
make verify
```

`make verify` exercises infrastructure-dependent phases. `make test-all` and `make quality-contracts` are offline checks suitable for a workstation or CI. To run dbt against local PostgreSQL after the services are ready:

```powershell
uv run dbt deps --project-dir dbt/panganwatch --profiles-dir dbt/panganwatch
uv run dbt seed --full-refresh --project-dir dbt/panganwatch --profiles-dir dbt/panganwatch
uv run dbt test --project-dir dbt/panganwatch --profiles-dir dbt/panganwatch
```

The report must continue to state that price coverage is **34 of 38 provinces** and that **January 2026 has only 8 provinces**. `HP-014` is a deliberate warn-level finding; it must not be suppressed, imputed, or upgraded into a claim of nationwide coverage.

## One-command reproducibility bundle

With immutable legacy Mongo Bronze exports available locally, run this single command. It reconstructs source-native snapshots, runs the contract/DQ/secret and test gates, runs dbt dependency resolution and parsing, then writes a redacted evidence summary with input and replay-output SHA-256 hashes.

```powershell
uv run python scripts/reproduce_evidence.py --wfp-export <legacy-hdx-wfp.jsonl> --weather-export <legacy-open-meteo.jsonl> --evidence-dir artifacts/reproducibility/<run-id>
```

The evidence directory must be new and empty, so a run cannot overwrite prior evidence. The equivalent Make command is:

```powershell
make reproducibility WFP_EXPORT=<legacy-hdx-wfp.jsonl> WEATHER_EXPORT=<legacy-open-meteo.jsonl> EVIDENCE_DIR=artifacts/reproducibility/<run-id>
```

This verifies replay inputs and local code only. It intentionally does not claim a Databricks execution.

## Databricks verification

Before any owner-run cloud job, run the same offline migration tests:

```powershell
uv run pytest -q databricks/tests
uv run python scripts/validate_quality_contracts.py
uv run python scripts/audit_secrets.py
```

Upload only the snapshots and manifests that passed local validation, then run the manual `panganwatch_batch` job in the configured workspace. Verify its task sequence (`preflight → reference/Bronze → Silver → quality → Gold → reconciliation`) and retain a sanitized record of the job run ID, snapshot hashes, DQ result counts, and reconciliation counts. The full owner procedure is in [migration owner actions](migration/owner-actions.md); no workspace host, token, or dashboard URL belongs in this repository.

The cloud result is acceptable only when source-replay reconciliation has no missing or unexpected records and no `error` DQ failures. Warn-level coverage findings, including 34/38 provincial coverage and the January 2026 partial month, remain visible in Gold/dashboard outputs. Weather-price and inflation-price results remain descriptive correlations, never causal claims.
