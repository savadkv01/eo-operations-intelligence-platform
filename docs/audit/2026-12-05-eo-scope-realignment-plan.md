# EO Scope Realignment — Implementation Plan

| Attribute | Value |
|---|---|
| Plan date | 2026-12-05 |
| Type | Workspace cleanup, scope realignment, and documentation update plan |
| Baseline commit | `428b88f` (`pre-eo-realignment`, clean worktree before cleanup) |
| Target scope | **Earth Observation Operations Intelligence and data-engineering platform** |
| Status | In progress — WS-0/WS-7 complete; WS-1 code/history handover complete (runtime archive pending); WS-2 L1–L3 complete; WS-5 documentation realignment underway |
| Related | [2026-11-21 implementation audit](./2026-11-21-platform-implementation-audit.md) |

---

## 1. Objective

Narrow this repository to one coherent product: **Earth Observation (EO) Operations
Intelligence** — wildfire, flood, EO-supported maritime monitoring, disaster-impact
validation, EO change detection, imagery-catalog quality, and the EO-derived climate,
dust, and air-quality track.

All satellite-operations and space-situational-awareness (SSA) content — synthetic
telemetry, orbit simulation, launch analytics, space weather, CelesTrak, and the
Phase 26 orbital/galactic prompt — is handed over to a separate **Space Analytics / SSA
project** with its history preserved.

### 1.1 Decisions confirmed

| # | Decision | Chosen option |
|---|---|---|
| D1 | Satellite simulation track and space-ops assets | Remove from this repository; hand over to the new SSA project |
| D2 | Streaming capability after removal | Re-point Kafka → Spark Structured Streaming to an EO feed (NASA FIRMS active-fire detections) |
| D3 | Project naming | Rename to reflect EO scope; GitHub repository rename is a manual step |
| D4 | Plan location | This document (`docs/audit/`) |

### 1.2 Out of scope for this plan

- Building any SSA capability (conjunction screening, orbit propagation, etc.).
- Starting Phase 14+ work (ML, RAG, API). This plan only prepares those phases to run against an EO-only scope.
- Rewriting historical evidence (validation reports, prior audits, accepted ADRs).

---

## 2. Target Scope Definition

### 2.1 Asset classification

| Category | Disposition | Assets (representative) |
|---|---|---|
| **EO core (MVP)** | Keep | FIRMS/VIIRS, Sentinel-2 scenes + indices (GEE), GFW 4Wings maritime, Copernicus EMS AOIs, scene catalog; wildfire / flood / maritime / AOI-validation / catalog products |
| **EO-derived environmental track** | Keep | OpenAQ, TROPOMI, MODIS AOD, NASA POWER (wind/weather context), climate/vegetation/dust/air-quality marts and dashboards |
| **Platform foundation** | Keep | MinIO, PostgreSQL, Kafka, Spark, DuckDB/dbt, Airflow, Superset, Power BI, Feast, observability stack, run-logging metadata |
| **Streaming path** | Modify | Kafka producers/consumers and Spark streaming job — re-pointed from telemetry to FIRMS |
| **Space operations / SSA** | Move to SSA project | Telemetry/orbit/space-weather generators, NOAA SWPC + CelesTrak connectors, launch/sat-health/weather-impact marts and products, related feature views, Simulation-Track dashboard, Phase 26 prompt |
| **Historical evidence** | Preserve unchanged + banner | `docs/validation/*`, prior `docs/audit/*`, accepted ADRs |
| **Empty placeholders** | Delete locally | `api/`, `dashboards/`, `datasets/`, `feature-store/`, `lakehouse/`, `llm/`, `ml/`, `monitoring/`, `notebooks/`, `scripts/`, `tests/`, `vector-db/`, `warehouse/` (0 files; untracked by Git) |

### 2.2 Why NOAA SWPC moves even though it is real data

| Option | Assessment |
|---|---|
| **Move to SSA (chosen)** | Kp/geomagnetic indices serve satellite operations, GNSS, and HF-radio use cases — none of the EO use cases consume them. Its only Gold consumer is the synthetic `fact_weather_impact`. |
| Keep as EO context | No EO product, KPI, or dashboard depends on it; keeping it preserves an orphan feed. |

**Trade-off:** the EO repository loses one real, keyless feed; the SSA project gains a ready-made connector.

### 2.3 Target architecture

```mermaid
flowchart LR
    subgraph Sources["EO sources (real, open)"]
      FIRMS[NASA FIRMS / VIIRS]
      GEE[GEE: Sentinel-2, TROPOMI, MODIS AOD]
      GFW[GFW 4Wings]
      OAQ[OpenAQ]
      PWR[NASA POWER]
      EMS[Copernicus EMS seed]
    end
    subgraph Ingest["Ingestion"]
      BATCH[Airflow batch connectors]
      BRIDGE[FIRMS → Kafka bridge]
    end
    subgraph Lake["Medallion lakehouse (MinIO)"]
      B[Bronze] --> S[Silver] --> G[Gold]
    end
    STREAM[Spark Structured Streaming<br/>fire windows per AOI]
    SERVE[Serving products<br/>DuckDB/dbt]
    BI[Superset + Power BI]
    FS[Feast]

    FIRMS --> BATCH
    FIRMS --> BRIDGE --> STREAM --> S
    GEE & GFW & OAQ & PWR & EMS --> BATCH --> B
    G --> SERVE --> BI
    G --> FS
```

---

## 3. Workstreams

| ID | Workstream | Size | Depends on |
|---|---|---|---|
| WS-0 | Baseline and safeguards | S | — |
| WS-1 | SSA handover package | S | WS-0 |
| WS-2 | Remove non-EO batch code (consumer-first) | L | WS-1 |
| WS-3 | Re-point streaming to FIRMS | M | WS-1 |
| WS-4 | Runtime and data-state cleanup | S | WS-2, WS-3 |
| WS-5 | Documentation realignment | L | WS-2, WS-3 |
| WS-6 | Rename and rebrand | M | WS-5 |
| WS-7 | Workspace hygiene | S | WS-0 |
| WS-8 | Validation and sign-off | M | All |

```mermaid
flowchart LR
    WS0[WS-0 Baseline] --> WS1[WS-1 SSA handover]
    WS0 --> WS7[WS-7 Hygiene]
    WS1 --> WS2[WS-2 Remove batch code]
    WS1 --> WS3[WS-3 FIRMS streaming]
    WS2 --> WS4[WS-4 Data-state cleanup]
    WS3 --> WS4
    WS2 --> WS5[WS-5 Docs]
    WS3 --> WS5
    WS5 --> WS6[WS-6 Rename]
    WS4 --> WS8[WS-8 Validation]
    WS6 --> WS8
    WS7 --> WS8
```

### Suggested pull-request breakdown

| PR | Content | Rationale |
|---|---|---|
| PR-1 | WS-0 + WS-1 + WS-7 | Safe, non-functional; establishes rollback point |
| PR-2 | WS-2 layers L1–L3 (BI, serving, feature store) | Removes consumers before producers so no dashboard/product points at a deleted mart |
| PR-3 | WS-2 layers L4–L6 (pipelines, transformation, ingestion batch) | Producers removed after consumers |
| PR-4 | WS-3 (telemetry streaming removed **and** FIRMS streaming added together) | Avoids a window where the streaming DAG is broken |
| PR-5 | WS-5 documentation | Reviewable separately from code |
| PR-6 | WS-6 rename | Cosmetic but wide; isolated to simplify review and rollback |
| — | WS-4 + WS-8 | Operational steps, recorded in a new validation report |

---

## 4. WS-0 — Baseline and Safeguards

| Step | Action | Evidence produced |
|---|---|---|
| 0.1 | Confirm a clean worktree before changes. The proposed pending edits were not present in the current checkout. | Clean `git status` at `428b88f` |
| 0.2 | Verify the pre-change tag `pre-eo-realignment`; use it as the SSA extraction source. | Existing annotated tag at `428b88f` |
| 0.3 | Create branch `chore/eo-scope-realignment`. | Created from `main` at `428b88f` |
| 0.4 | Run and record baseline tests per module: `ingestion`, `transformation`, `serving` (pytest + `dbt build`), `pipelines`, `feature_store` (unit), `bi/powerbi`. | Pass/fail counts per module (the 2026-11-21 audit recorded 1 failing Power BI test — record, don't fix here) |
| 0.5 | Record a residual-reference baseline: count of files matching the non-EO term list in §11, excluding `.venv`, `dbt_packages`, `target`, `logs`, and `validation`. | 260 files |

### 4.1 Baseline results (2026-12-05)

| Module / check | Result |
|---|---|
| `ingestion` pytest | 80 passed |
| `transformation` pytest | 177 passed |
| `transformation` dbt build | Blocked: configured DuckDB path resolves to a duplicated `transformation\dbt\transformation\dbt\space.duckdb` path |
| `serving` pytest | 49 passed |
| `serving` dbt build | Blocked: configured DuckDB path resolves to a duplicated `serving\dbt\serving\dbt\serving.duckdb` path |
| `pipelines` pytest | 19 passed |
| `feature_store` pytest | Blocked at collection: the available environment lacks `pandas`, `feast`, and `psycopg` |
| `bi/powerbi` pytest | 13 passed, 1 failed (`test_all_checked_in_metrics_and_chart_types_translate`); retain as a pre-existing failure per the prior audit |

The local Python environments were created for the former `space-data-ai-platform` path.
WS-7's 13 named top-level placeholders were confirmed to contain no files and removed
locally; they were untracked and ignored, so this cleanup creates no tracked-file diff.

---

## 5. WS-1 — SSA Handover Package

### 5.1 Approach

| Option | Assessment |
|---|---|
| **History-preserving extraction (chosen)** | On a fresh clone at tag `pre-eo-realignment`, run `git filter-repo --paths-from-file ssa-paths.txt` to create the SSA repository with full commit history for the moved files. |
| Copy files | Simple, but loses authorship and evolution history. |
| Keep both domains with folders/flags | Avoids moving files but preserves the scope ambiguity this plan is meant to remove. |

### 5.2 Handover manifest (`ssa-paths.txt`)

| Area | Paths |
|---|---|
| Ingestion | `ingestion/api/celestrak.py`, `ingestion/api/noaa_swpc.py`, `ingestion/api/noaa-ingestion.md`, `ingestion/batch/dags/celestrak_tle_ingest_dag.py`, `ingestion/batch/dags/noaa_swpc_ingest_dag.py`, `ingestion/simulation/` (all), `ingestion/streaming/producers/telemetry_producer.py`, `ingestion/tests/test_simulation.py` |
| Transformation | `transformation/dbt/models/gold/fact_sat_health.sql`, `fact_weather_impact.sql`, `transformation/dbt/models/staging/stg_telemetry.sql`, `transformation/streaming/spark_streaming.py` (telemetry version), `transformation/scripts/gen_stream_messages.py`, `query_stream.py`, `run_stream.py`, `transformation/tests/test_streaming_contract.py` |
| Serving | `serving/products/launch-products.md`, `mission-products.md`, `satellite-products.md`, `weather-products.md` |
| Quality | `quality/rules/launch-quality-rules.md`, `orbit-quality-rules.md`, `satellite-quality-rules.md`, `weather-quality-rules.md` |
| BI | `bi/dashboards/launch-dashboard.md`, `satellite-dashboard.md`, `bi/datasets/sql/launch_monthly.sql`, `sat_health.sql`, `weather_impact.sql`, `bi/superset/dashboards/simulation-track-dashboard.yaml`, `bi/superset/charts/sim_*.yaml` (5), `bi/superset/datasets/serving_duckdb/launch_monthly.yaml`, `sat_health.yaml`, `weather_impact.yaml` |
| Pipelines | `pipelines/dags/streaming_pipeline_dag.py`, `pipelines/tests/test_streaming_pipeline_dag.py` (telemetry versions) |
| Docs | `docs/source-data-analysis/source-guides/08-noaa-swpc-kp-index.md`, `09-celestrak-orbital-elements.md`, `13-simulation-sources.md`, `docs/ingestion/06-simulation.md` |
| Prompts | `.github/prompts/26-space-galactic-3d-analytics.prompt.md` |

Functions embedded in shared EO files (e.g. `gold_satellite_health` in `silver_to_gold.py`, `serve_satellite_health` in `serving_marts.py`) cannot be extracted by path. Record their names and the tag in a `HANDOVER.md` in the SSA repository so they can be re-created from `pre-eo-realignment`.

### 5.3 Data archive

CelesTrak serves only current element sets; landed Bronze history cannot be re-downloaded.
Before WS-4 deletes it, export `s3://bronze/CELESTRAK/` and `s3://bronze/SWPC/` to a local
archive and hand it to the SSA project. Do not commit the archive to Git.

**Execution record (2026-12-05):** The existing local SSA workspace was confirmed as the
handover destination and initialized on `main` with the filtered history. The fresh-clone
extraction transferred 50 tracked paths and preserved 10 relevant commits; the filtered
tip is `ddbbdd5e114ea57e6a1ceef18d7feddd166acc71`. The target `HANDOVER.md` records
shared-file symbols that cannot be extracted by path. No original source assets were
deleted and no GitHub remote or new commit was created. The Bronze archive remains
pending because the Docker Desktop engine was unavailable; do not delete the source data
until that archive is verified.

---

## 6. WS-2 — Remove Non-EO Batch Code

Remove **consumers before producers** so no layer references a missing upstream object.

### L1 — BI

| File / asset | Action |
|---|---|
| `bi/superset/dashboards/simulation-track-dashboard.yaml`, `charts/sim_*.yaml`, datasets `launch_monthly`, `sat_health`, `weather_impact` | Delete (handed over) |
| `bi/datasets/sql/{launch_monthly,sat_health,weather_impact}.sql` | Delete |
| `bi/powerbi/source-manifest.json`, `coverage.json` | Remove sim datasets, then regenerate `SpaceMission.*` with `bi/powerbi/build_report.py` — do not hand-edit generated `visual.json` / `model.bim` |
| `bi/superset/README.md`, `bi/README.md`, `bi/datasets/certified-datasets.md`, `bi/kpis/kpi-catalog.md`, `bi/alerts/alert-strategy.md`, `bi/dashboards/executive-dashboard.md`, `weather-dashboard.md` | Remove sim rows and the "retained on the Simulation-Track dashboard" note |

### L2 — Serving

| File | Action |
|---|---|
| `serving/marts/serving_marts.py` | Remove `serve_satellite_health`, `launch_monthly_availability`, `serve_launch_monthly`, `serve_weather_impact` |
| `serving/marts/semantic.py` | Remove sim metrics from `METRICS` |
| `serving/dbt/models/staging/_gold_sources.yml` | Remove `fact_sat_health`, `kpi_launch_monthly`, `fact_weather_impact` sources |
| `serving/tests/test_serving_marts.py` | Remove the matching tests only |
| `serving/README.md`, `serving-models.md`, `ai-data-serving.md`, `api/endpoint-catalog.md`, `bi/*.md`, `semantic/*.md`, `access-strategy.md` | Remove sim product references |

### L3 — Feature store

| File | Action |
|---|---|
| `feature_store/feature_repo/feature_views.py` | Remove `satellite_health`, `mission_operations`, `orbit_stability`, `launch_performance_monthly`, `space_weather` views and the `launch_provider` / satellite entities if unused |
| `feature_store/readiness.yaml`, `sql/01-feature-sources.sql`, `materialize/runner.py` | Remove matching entries |
| `feature_store/tests/test_feast_integration.py` | **Coupling risk:** the integration test uses `satellite_health_daily`, the only demo view that is materialized today. Re-point it to the restricted `scene_catalog` view, or a small fixture-backed EO view, before deleting satellite health. |

### L4 — Pipelines

| File | Action |
|---|---|
| `pipelines/dags/batch_pipeline_dag.py` | Remove `telemetry`, `orbit`, `space_weather` from `SILVER_ENTITIES`; remove the three sim Gold marts and serving notes |
| `pipelines/common/run_logger.py` | Remove telemetry-specific unit names only; keep the generic schema |
| `pipelines/tests/test_batch_pipeline_dag.py`, `test_run_logger.py` | Update expectations |
| `pipelines/dags/streaming_pipeline_dag.py` | Replaced in WS-3, not here |

### L5 — Transformation

| File | Action |
|---|---|
| `transformation/batch/bronze_to_silver.py` | Remove telemetry / orbit / space-weather cleaners |
| `transformation/batch/silver_to_gold.py` | Remove `gold_satellite_health`, `gold_launch_performance`, `gold_space_weather_impact` |
| `transformation/batch/gold_lakehouse.py` | Remove the three marts, schemas, and Silver entity reads |
| `transformation/dbt/models/gold/_gold.yml`, `staging/_sources.yml` | Remove sim entries; delete handed-over `.sql` models |
| `transformation/orchestration/dags/transformation_pipeline_dag.py` | Remove sim Silver entities |
| `transformation/readiness.py` | Remove `CATALOG_PATHS` 14 (SWPC), 20 (CelesTrak), 44 (telemetry) and `silver_telemetry` / `silver_space_weather` from `GOLD_PATHS`. **Do not delete catalog rows 14/20/44 from the dataset inventory:** `catalog_entries()` requires exactly IDs 1–45. Re-label those rows instead (see WS-5). |
| `transformation/features/feature_engineering.py`, `timeseries/time_series.py` | Remove telemetry-specific functions; keep the generic time-series primitives that `climate_indicators.py` reuses |
| `transformation/scripts/run_local_demo.py`, `run_silver.py`, `seed_bronze_lake.py`, `query_gold.py`, `run_pipeline.sh`, `Makefile`, `config/settings.py` | Remove sim steps and settings |
| `transformation/tests/test_bronze_to_silver.py`, `test_silver_to_gold.py`, `test_features.py`, `test_demo.py`, `conftest.py` | Remove sim cases and fixtures only |

### L6 — Ingestion and tools

| File | Action |
|---|---|
| `ingestion/config/settings.py` | Remove telemetry, space-weather, launch, and orbit Kafka topics; add the FIRMS topics in WS-3 |
| `ingestion/scripts/run_full_batch_ingest.py`, `run_local_demo.py` | Remove SWPC and CelesTrak steps |
| `ingestion/common/schemas.py` | Remove telemetry schemas once WS-3 adds the fire schema |
| `ingestion/__init__.py`, `Makefile`, `README.md` | Update package description and targets |
| `ingestion/tests/test_api_connectors.py`, `test_validators.py` | Remove SWPC/CelesTrak/telemetry cases only |
| `tools/datasource-preflight/sources.py`, `README.md` | Remove SWPC and CelesTrak checks |
| `infrastructure/docker/docker-compose.processing.yml`, `docker-compose.observability.yml`, `configs/postgres/init/02-pipeline-run-logging.sql` | Remove sim-specific env vars/comments; keep run-logging tables (historical rows stay valid) |

**Execution record — WS-2 L1–L3:** Removed the BI simulation-track assets and
serving/Feast consumers, repointed the Feast integration fixture to the restricted
scene-catalog view, removed the unused feature demo-seed path, and updated the
related serving/BI catalogs. Power BI was regenerated from current Superset assets:
6 dashboards, 41 charts, 43 placements, 13 datasets, and 13 report pages including
DataStatus. The generator's existing flood-rate translation gap was fixed with
SQL NULL semantics preserved so regeneration could complete. Serving, feature-store,
and Power BI tests pass; 2 database-backed Feast integration tests are skipped
without configured PostgreSQL. The offline Power BI validator passes. WS-2 L4–L6
and WS-3 remain pending; WS-4 runtime cleanup remains blocked until its archive
prerequisite is met.

---

## 7. WS-3 — Re-point Streaming to FIRMS

### 7.1 Design decision

| Option | Assessment |
|---|---|
| **FIRMS active-fire detections (chosen)** | Highest-value MVP use case; real, open, already connected; supports an alerting narrative; batch `kpi_wildfire_aoi_daily` gives a reconciliation target. |
| OpenAQ hourly readings | Real and frequent, but sparse UAE coverage and weaker link to MVP use cases. |
| GFW 4Wings | Daily publication with provisional days — poor fit for streaming. |
| Drop streaming | Removes a documented architecture principle (batch + streaming hybrid). |

**Honest limitation.** FIRMS near-real-time latency is roughly hours and arrives in satellite-pass bursts.
The streaming path demonstrates event-driven ingestion, validation/DLQ, and event-time windowing with
watermarks — not sub-minute operational latency. This must be stated in the docs and ADR.

### 7.2 Target flow

```mermaid
flowchart LR
    API[FIRMS connector] --> BR[api_bridge_producer<br/>--source firms]
    REPLAY[Replay mode:<br/>recent Bronze FIRMS<br/>with original event times] --> RAW
    BR --> RAW[(eo.fire.detections.raw)]
    RAW --> RIC[raw_ingest_consumer] --> BRZ[Bronze]
    RAW --> VAL[validation_consumer] --> CLN[(eo.fire.detections.cleaned)]
    VAL --> DLQ[(eo.fire.detections.dlq)]
    CLN --> SSS[Spark Structured Streaming<br/>event-time window + watermark<br/>per AOI] --> SIL[Silver stream_fire_aoi_1h]
    SIL -. reconcile .- GOLD[Gold kpi_wildfire_aoi_daily]
```

### 7.3 Tasks

| Step | Change |
|---|---|
| 3.1 | Author a short ADR (next free ID in [ingestion ADRs](../ingestion/16-adr.md)): streaming source = FIRMS, replay mode, latency limitation. |
| 3.2 | `ingestion/config/settings.py`: add `eo.fire.detections.raw` / `.cleaned` / `.dlq`. |
| 3.3 | `ingestion/streaming/producers/api_bridge_producer.py`: replace `swpc` / `celestrak` bridges with `firms`; add a deterministic replay mode for orchestrated demos (replaces the synthetic two-wave approach). |
| 3.4 | `ingestion/common/schemas.py` + `validation_consumer.py`: add a fire-detection schema (lat/lon ranges, acquisition time, confidence, FRP ≥ 0) consistent with the batch `clean_fire` rules. |
| 3.5 | `transformation/streaming/spark_streaming.py`: rewrite to read the cleaned fire topic, assign AOI (reuse the shared AOI seed), and write event-time windowed counts / FRP stats to `s3://silver/stream_fire_aoi_1h/`. |
| 3.6 | `pipelines/dags/streaming_pipeline_dag.py`: replace telemetry units with `fire_replay_produce`, `raw_ingest_consumer`, `validation_consumer`, `stream_fire_aoi_1h`; keep `metadata.streaming_run*` logging. |
| 3.7 | Add a reconciliation check: streaming window totals per AOI/day vs `kpi_wildfire_aoi_daily` within a documented tolerance (late data and overlapping AOIs explain differences). |
| 3.8 | Tests: replace `test_streaming_contract.py` and `test_streaming_pipeline_dag.py` with FIRMS equivalents; add schema/validator tests. |
| 3.9 | Update `ingestion/streaming/*.md`, `transformation/streaming/spark-streaming-design.md`, `docs/ingestion/02-streaming-design.md`, `docs/transformation/05-streaming-processing.md`, `OPERATIONS.md` §9–§13. |

---

## 8. WS-4 — Runtime and Data-State Cleanup

Code removal does not remove deployed state. Each item below must be cleaned explicitly.

| System | Action | Why it is needed |
|---|---|---|
| MinIO | After the WS-1 archive: delete Bronze `CELESTRAK`, `SWPC`, telemetry; Silver telemetry / orbit / space-weather / `stream_sat_health_1m`; Gold `fact_sat_health`, `kpi_launch_monthly`, `fact_weather_impact` (confirm exact prefixes before deleting) | Stale objects would otherwise be discoverable and profiled |
| DuckDB | Drop removed tables/views from `serving/dbt/serving.duckdb` and `transformation/dbt/space.duckdb`, or rebuild the files | dbt does not drop models deleted from the project |
| Kafka | Delete the six legacy topics; create the FIRMS topics | Old topics retain messages and confuse operators |
| Superset | Delete the Simulation-Track dashboard, its charts, and datasets through the UI/API, then re-import the bundle | Asset import is additive and does not delete removed assets |
| Feast | Run `feast apply` after view removal; drop orphaned online/offline tables | Registry and tables persist otherwise |
| PostgreSQL `metadata` | **Keep** historical run rows | They are audit evidence, not scope |
| Airflow | Confirm removed DAGs disappear; clear paused/stale DAG records | DAG-file removal leaves stale metadata |

---

## 9. WS-5 — Documentation Realignment

### 9.1 Principles

1. **Rewrite scope-defining documents**; **edit sections** in design documents.
2. **Never rewrite historical evidence.** Add a dated banner to validation reports and prior audits instead.
3. **Supersede, do not edit, accepted ADRs.** Add a new ADR that supersedes ADR-09 (simulation track) and records the EO-only scope.
4. Keep the Phase 1 use-case **analysis** (it documents why choices were made) and add a disposition column: *EO platform* / *SSA project* / *Out of scope*.

### 9.2 Document actions

| Tier | Documents | Action |
|---|---|---|
| **Rewrite** | `README.md`, `DATA-INVENTORY.md`, `OPERATIONS.md`, `FUNCTIONAL-TEST-CASES.md`, `.github/copilot-instructions.md` | New EO scope statement; remove sim/Phase 26 rows; README phase table drops Phase 26 and references the SSA project; FTC removes Suite 9 and fixes stale Suite 10 status ("authored, not built" is no longer true); also correct README "✅ Complete" claims flagged by the 2026-11-21 audit |
| **Business** | `docs/business/02`–`07`, `10`, `11`, `README` | Disposition column on UC-01..UC-30; MVP and roadmap reframe Versions 4–5 as SSA-project scope; add the regional model and climate crosswalk the audit flagged as missing |
| **Domain / source analysis** | `docs/domain-research/*`, `docs/source-data-analysis/*`, `source-guides/README.md` | Re-label orbital/space-weather/simulation catalog entries (incl. IDs 14, 20, 44) as *Transferred to SSA project* — **do not delete** (45-entry contract); close SG-07 as transferred; move guides 08, 09, 13 |
| **Architecture / infrastructure** | `architecture/01`, `03`, `04`, `06`, `07`, `11`, `14`; `docs/infrastructure/02`, `06` | Update system purpose, containers, data architecture, AI/ML use cases; add supersession ADR |
| **Layer design docs** | `docs/data-modeling/*`, `docs/ingestion/*`, `docs/transformation/*`, `docs/data-quality/*`, `docs/feature-store/*`, `docs/bi/*`, plus module READMEs in `ingestion/`, `transformation/`, `serving/`, `quality/`, `bi/`, `feature_store/` | Remove sim entities/marts/products; mark sim star schemas as transferred; update glossaries |
| **Phase prompts** | `.github/prompts/14`–`25` (future) | Update scope references to EO-only so future phases do not reintroduce sim/SSA work |
| **Phase prompts** | `.github/prompts/01`–`13`, `05b`–`16b` (completed or EO-scoped) | Name/header change only (WS-6); content stays as the historical specification |
| **Phase prompts** | `26-space-galactic-3d-analytics.prompt.md` | Removed (handed over) |
| **Historical** | `docs/validation/*`, `docs/audit/2026-11-21-*` | Add banner: "Pre-realignment evidence (2026-12-05). Simulation/SSA items referenced here moved to the SSA project." |

### 9.3 Progress

- Business, architecture, infrastructure, data-modeling, ingestion,
  transformation, data-quality, feature-store, and BI documentation has been
  realigned in stages; transferred SSA material remains identified as transferred.
- The current pass removed residual active simulation claims from BI governance,
  transformation guidance, and data-quality rules, and added BI-08 to supersede
  the former simulation-dashboard decision.
- WS-5 remains in progress pending the full planned-document and link/reference
  validation pass. Runtime archive verification is tracked separately under WS-4.

---

## 10. WS-6 — Rename and Rebrand

**Proposed name:** *Earth Observation Operations Intelligence Platform* (short: *EO Intelligence Platform*).
**Proposed repository name:** `eo-operations-intelligence-platform` (manual GitHub rename; GitHub redirects the old URL).

| Tier | Items | Recommendation |
|---|---|---|
| Display names | README title, module READMEs, prompt headers, `copilot-instructions.md`, `.gitignore` header, compose header comment, `bi/superset/metadata.yaml`, preflight banner | Change in PR-6 |
| Generated BI identifiers | `bi/powerbi/SpaceMission.*` | Rename through `build_report.py` constants and regenerate; never rename generated folders by hand |
| Technical identifiers | Feast project `space_mission_features` (prefixes table names), `transformation/dbt/space.duckdb`, local folder name | **Defer** to a separate change: renaming the Feast project renames tables and requires re-materialization; renaming the DuckDB file touches compose, profiles, scripts, and runbook. Low value, real breakage risk. |

---

## 11. WS-7 — Workspace Hygiene

| Item | Action |
|---|---|
| Empty top-level folders (13 listed in §2.1) | **Complete locally (2026-12-05):** removed; they held no files. Recreate only when a phase actually adds content; note the confusing `feature-store/` vs `feature_store/` pair. |
| `secrets/`, `.bronze_seed/` | Leave in place; both are git-ignored |
| Residual-reference allowlist | Create the check below and record its allowlist (historical docs, the supersession ADR, disposition tables, this plan) |

Residual-reference check (PowerShell, run from the repo root):

```powershell
$terms = 'sat_health|telemetry|launch_monthly|kpi_launch|weather_impact|SWPC|CelesTrak|CELESTRAK|orbit_simulator|orbit_stability|space_weather|Simulation Track|Phase 26'
Get-ChildItem -Recurse -File -Include *.py,*.md,*.yml,*.yaml,*.sql,*.json |
  Where-Object { $_.FullName -notmatch '\\(\.venv|dbt_packages|target|logs|validation)\\' } |
  Select-String -Pattern $terms -List | Select-Object -ExpandProperty Path
```

---

## 12. WS-8 — Validation and Sign-off

| Check | Pass criterion |
|---|---|
| Module tests | All remaining tests pass in `ingestion`, `transformation`, `serving`, `pipelines`, `feature_store`, `bi/powerbi`; any pre-existing failure from WS-0.4 is documented, not newly introduced |
| dbt | `dbt build --no-partial-parse` passes in `transformation/dbt` and `serving/dbt` |
| Batch E2E | One orchestrated `platform_batch_pipeline` run succeeds and is linked in `metadata.batch_run` (also closes audit risk R-01 if successful) |
| Streaming E2E | `platform_streaming_pipeline` produces non-empty `stream_fire_aoi_1h` and the reconciliation check is within tolerance |
| BI | Superset bundle imports; exactly the EO/environment dashboards exist; Power BI build test passes |
| Feature store | `feast apply` succeeds; integration test passes on the re-pointed view |
| Residual references | Only allowlisted files match the WS-7 check |
| Documentation | No broken relative links in changed Markdown; README, DATA-INVENTORY, OPERATIONS, and FUNCTIONAL-TEST-CASES agree on the product list |
| Evidence | New report `docs/validation/<date>-eo-scope-realignment.md` records the above |

---

## 13. KPIs

| KPI | Baseline | Target |
|---|---|---|
| Files with non-EO references outside allowlist | ~280 (WS-0.5) | 0 |
| Superset dashboards | 7 (incl. Simulation-Track) | 6 EO/environment dashboards |
| Gold marts with synthetic inputs | 3 | 0 |
| Streaming pipeline input | Synthetic telemetry | Real FIRMS detections (live or replayed) |
| Test regressions introduced | — | 0 |
| Broken documentation links | Unmeasured | 0 in changed files |
| Orchestrated batch run linked to serving snapshot | No (audit R-01) | Yes |

---

## 14. Risks and Mitigations

| ID | Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|---|
| R-1 | Hidden coupling breaks an EO path (e.g. 45-entry catalog contract, shared time-series helpers, generated Power BI) | Medium | High | Consumer-first removal; re-label instead of deleting catalog rows; regenerate generated assets; run full module tests per PR |
| R-2 | Feature-store integration test loses its only materialized demo view | High | Medium | Re-point to `scene_catalog` or a fixture-backed EO view **before** deleting satellite health |
| R-3 | Irrecoverable loss of CelesTrak/SWPC Bronze history | Medium | Medium | WS-1 archive before WS-4 deletion |
| R-4 | Deployed state (DuckDB tables, Superset assets, Kafka topics, Feast tables) survives code removal | High | Medium | Explicit WS-4 checklist |
| R-5 | FIRMS streaming is presented as real-time alerting | Medium | Medium | ADR and docs state hour-scale latency and replay mode |
| R-6 | Rewriting history erodes evidence quality | Low | High | Banners on historical docs; supersession ADR; no edits to past validation figures |
| R-7 | Rename breaks paths or table names | Medium | Medium | Rename display names only; defer technical identifiers |
| R-8 | Scope creep into SSA build or Phase 14 work | Medium | Medium | Out-of-scope list in §1.2; stop after WS-8 sign-off |

---

## 15. Trade-offs

| Decision | Benefit | Cost |
|---|---|---|
| Separate SSA project | Clear product identity, users, and KPIs for both projects | Two repositories to maintain; some duplicated platform setup |
| History-preserving extraction | Authorship and decision history retained | Requires `git filter-repo` on a separate clone |
| FIRMS streaming vs dropping streaming | Keeps the batch + streaming architecture principle with real data | FIRMS latency is hours; replay mode needed for deterministic demos |
| Display rename now, technical identifiers later | Low-risk, visible rebrand | Internal names (`space.duckdb`, `space_mission_features`) temporarily inconsistent |
| Banner instead of rewriting history | Evidence integrity | Readers see old terminology in historical reports |

---

## 16. Assumptions

- The existing local SSA workspace is the confirmed history-preserving handover destination; its filtered repository has no remote configured yet.
- `git filter-repo` is available, or will be installed, on the machine performing the extraction.
- The existing FIRMS connector can be reused unchanged by the bridge producer; exact module/function names are confirmed during WS-3.
- Exact MinIO prefixes for simulation entities are confirmed by listing buckets before deletion.
- Phase numbering for 14–25 is unchanged; only Phase 26 leaves this repository.

---

## 17. Glossary

| Term | Definition |
|---|---|
| EO | Earth Observation — satellite-derived measurements of the Earth's surface and atmosphere |
| SSA | Space Situational Awareness — tracking and assessing objects in Earth orbit |
| Simulation track | Synthetic satellite telemetry, orbit, launch, and space-weather demonstrator (ADR-09) |
| Handover manifest | The list of paths extracted into the SSA repository with history |
| Consumer-first removal | Deleting downstream users (BI, serving) before upstream producers (Gold, Silver, ingestion) |
| Replay mode | Re-publishing recent Bronze FIRMS records to Kafka with their original event times for deterministic streaming demos |
| Supersession ADR | A new decision record that replaces an earlier one without editing it |
| Allowlist | Files permitted to keep non-EO terms (historical evidence, disposition tables, this plan) |
