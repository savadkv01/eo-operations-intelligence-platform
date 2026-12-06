# Transformation Layer (Phase 9)

Bronze → Silver → Gold lakehouse processing for the Space Mission Data & AI Platform.

The **pure-Python transformation rules** (cleaning, Silver conformance, Gold aggregation, features, geospatial, time-series) are infra-free and fully unit-tested — they run on any laptop with **no Java/Spark/Kafka/MinIO**. Thin **PySpark**, **dbt**, and **Airflow** entrypoints apply the same rules at scale once infrastructure is provisioned.

> Status: design + reference implementation complete. Infrastructure not yet provisioned — `make test` and `make demo` work today; Spark/dbt/Airflow jobs activate when infra lands.

> **Scope boundary.** Batch processing covers Earth-observation, maritime and
> climate data (`obs_fire`, `obs_vessel`, `obs_scene`, `obs_index`, `ref_aoi`
> and their Gold marts). The existing streaming path awaits replacement in WS-3.

## Quick Start (offline, no infra)

```bash
# from transformation/
make install     # installs python-dotenv + pytest only
make test        # offline unit tests

# the demo runs from the repo root so packages resolve without an install:
cd .. && python -m transformation.scripts.run_local_demo --records 60
#   -> synthetic EO fire Bronze -> Silver -> Gold, writes transformation/output/
# (or `make demo`, which cds to the repo root for you)
```

## Layout

```text
transformation/
├── config/            settings (env-driven, no secrets)
├── common/            spark session, io, lineage, metrics, logging
├── cleaning/          cleaning_rules.py, validation_framework.py   (Task 7, 12)
├── batch/             bronze_to_silver.py, silver_to_gold.py, aggregation_jobs.py  (Task 3, 4, 9)
├── streaming/         spark_streaming.py  (Task 5)
├── features/          feature documentation
├── geospatial/        spatial_transform.py  (Task 10)
├── timeseries/        time_series.py  (Task 11)
├── orchestration/     dags/transformation_pipeline_dag.py  (Task 6)
├── dbt/               Gold marts + tests (DuckDB)  (Task 2, 4)
├── scripts/           run_local_demo.py
└── tests/             offline unit tests
```

## Engine Boundaries

| Engine | Owns | Code |
| --- | --- | --- |
| Spark | Bronze→Silver and Gold lakehouse; streaming | `batch/`, `streaming/` |
| dbt (DuckDB) | Climate Silver→Gold models + tests | `dbt/` |
| Pure-Python rules | EO and climate transformation logic | `cleaning/`, `batch/`, `geospatial/`, `timeseries/` |

## Running With Infrastructure (later)

```bash
make install-spark              # PySpark + dbt-duckdb + Airflow (needs Java)
make silver                     # Spark Bronze->Silver
make dbt-deps && make dbt-run   # Gold marts + tests
make stream                     # structured streaming (needs Kafka)
```

## Documentation

Full design spec: [docs/transformation/](../docs/transformation/README.md) (documents 01–19).

## Live readiness verification (WP0 / WP1 / WP6)

From the repository root, with MinIO reachable and the serving DuckDB refreshed:

```powershell
python -m transformation.scripts.readiness_snapshot --output docs\source-data-analysis\live-readiness-snapshot.json
```

The live command additionally uses `boto3` and `duckdb`, already declared in
the ingestion and serving dependency manifests. It inventories all documented
sources and observed Bronze/Silver/Gold families, profiles serving products,
and checks the persisted fire attribution ledger against actual Silver, Gold,
and serving data. It exits non-zero on a failed technical/freshness gate;
unknown upstream access and pending domain approval remain explicit.
It does not ingest, modify lake data, or certify a product.

See the [live readiness and fire contract](../docs/source-data-analysis/16-live-readiness-and-fire-contract.md)
for rebuild commands, budgets, matching rules, and release limitations.
