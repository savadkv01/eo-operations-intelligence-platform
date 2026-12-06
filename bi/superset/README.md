# Superset Assets-as-Code

> Phase 12 — BI implementation. Superset dashboards, charts, datasets and the
> database connection are version-controlled here as YAML (the Superset
> import/export bundle format) so BI is reproducible from `git` + `docker compose`.

## Layout

```
superset/
├── databases/            connection definitions (no secrets — env-substituted)
│   └── serving_duckdb.yaml
├── datasets/             physical/virtual dataset definitions (certified SQL)
│   └── serving_duckdb/*.yaml
├── charts/               chart (slice) definitions
│   └── *.yaml
├── dashboards/           dashboard definitions + layout
│   └── *.yaml
└── metadata.yaml         bundle version marker
```

The certified SQL bodies are the single source in
[`../datasets/sql/`](../datasets/sql/); the dataset YAML embeds the same SQL so an
import is self-contained. Keep them in sync via the `make bi-export` workflow.

## Prerequisite — build the serving DuckDB file

Superset reads a **pre-built** DuckDB file produced by the serving dbt project
(it materialises the Gold parquet in `s3://gold` into the `semantic` / `serving`
/ `serving_agg` schemas). Build it before starting the BI stack:

```bash
cd serving/dbt
DBT_PROFILES_DIR=$PWD SERVING_DUCKDB_PATH=$PWD/serving.duckdb \
  DUCKDB_S3_ENDPOINT=minio:9000 \
  dbt deps && dbt run   # produces serving/dbt/serving.duckdb (git-ignored)
```

The [`macros/generate_schema_name.sql`](../../serving/dbt/macros/generate_schema_name.sql)
override forces **bare** schema names (`serving`, not the dbt-default
`main_serving`) so the dataset SQL resolves.

## Import (into a running Superset)

```bash
# 1. bring up storage + BI (Superset depends on postgres, which lives in the
#    storage profile — BOTH profiles are required or Compose errors)
docker compose --env-file infrastructure/env/.env \
  -f infrastructure/docker/docker-compose.yml \
  -f infrastructure/docker/docker-compose.bi.yml \
  --profile storage --profile bi up -d superset

# 2. first-boot init runs automatically (see the service `command:` in
#    docker-compose.bi.yml — db upgrade + create-admin + init)

# 3. import the assets bundle via the v1 REST API (NOT the `superset
#    import-dashboards` CLI — that dispatches to the legacy v0 JSON importer
#    and fails on these YAML assets). Log in for an access token + CSRF token,
#    then POST the zip to /api/v1/assets/import/ (field name `bundle`, NOT
#    `formData`) — this endpoint matches metadata.yaml's `type: assets` and
#    always overwrites existing entities in place. `/api/v1/dashboard/import/`
#    only accepts `type: Dashboard` bundles and will reject this one.
```

> **Bundle gotchas (verified):**
> - The zip must use **forward-slash** entry names under a **single root folder**
>   (e.g. `bundle/metadata.yaml`). Windows `Compress-Archive` writes backslash
>   separators, which the importer's POSIX path-stripping cannot handle — build
>   the zip with `System.IO.Compression` (forward slashes) or `zip` on Linux.
> - Every `CHART` node in a dashboard's `position` needs both `uuid` **and**
>   `chartId` (int) in its `meta`, or the importer raises `KeyError: 'chartId'`.
>   A placeholder `chartId` (e.g. `0`) is fine for brand-new charts as long as
>   the chart's YAML is in the SAME bundle — the importer remaps it by `uuid`.
> - `${...}` placeholders in `databases/serving_duckdb.yaml` (S3 endpoint/creds)
>   are substituted with real values at import time; secrets are never committed.
> - The endpoint MUST match `metadata.yaml`'s `type:`. This bundle is `type:
>   assets`, so it goes to `POST /api/v1/assets/import/` with multipart field
>   name **`bundle`** (not `formData`) and no `overwrite` field — it always
>   overwrites every entity in place. `POST /api/v1/dashboard/import/` is for
>   single-dashboard `type: Dashboard` exports only and rejects this bundle
>   with `metadata.yaml: {'type': ['Must be equal to Dashboard.']}`.

## Export (after editing in the UI)

```bash
docker compose ... exec superset \
  superset export-dashboards -f /tmp/bi_assets.zip
# unzip into bi/superset/ and commit — the UI is NEVER the source of truth
```

## Connection & Secrets

- `databases/serving_duckdb.yaml` references the read-only serving DuckDB file
  mounted into the Superset container at
  `duckdb:////opt/serving/serving_products.duckdb`. The file is bind-mounted
  read-only in `docker-compose.bi.yml` from `serving/dbt/serving.duckdb`. The
  container basename **deliberately differs** (`serving_products` vs `serving`):
  a DuckDB attached-database takes its catalog name from the file basename, so a
  file named `serving.duckdb` would create a catalog `serving` that collides with
  the `serving` *schema* ("Ambiguous reference to catalog or schema serving").
- RBAC roles (`exec`, `ops_eo`, `ops_maritime`, `steward`, `ai`, `demo`) and RLS
  filters are defined in [`../../serving/security.md`](../../serving/security.md)
  and applied post-import via `superset` CLI (documented in
  [`../docs/bi/10-security.md`](../docs/bi/10-security.md)).

## Coverage

This bundle imports live end-to-end via `POST /api/v1/assets/import/` (full
databases + datasets + charts + dashboards bundle, `type: assets` in
`metadata.yaml` — NOT the single-dashboard `/api/v1/dashboard/import/` endpoint,
which rejects `type: assets` bundles). The connection, all 13 certified
datasets, 41 charts, and 6 dashboards import and render: Executive + Earth
Observation (each with an Overview tab and a Details tab of raw drill-down
tables), Imagery & Catalog Quality (previously-uncharted `scene_catalog` /
`catalog_quality` datasets), and the **Phase 12b climate set**: Air Quality &
Dust, Climate Indicators, the Weather dashboard, and the Executive climate KPI tiles (datasets
`air_quality_daily` / `dust_event_daily` / `climate_indicator_daily` /
`vegetation_health_daily` / `climate_daily` over the certified 11b products).
Verified
via `POST /api/v1/chart/data` and live dashboard render — the baked
`serving_*` tables return rows. `flood_daily` currently has 0 rows in this
environment (no NDWI source ingested yet) but its charts and dataset are fully
wired and will populate once that data lands. Remaining dashboard ideas in
[`../dashboards/`](../dashboards/) (e.g. Platform Operations) need a metrics
source Superset can't reach via the DuckDB connection (Prometheus/Airflow) and
are intentionally left as markdown-only specs.
