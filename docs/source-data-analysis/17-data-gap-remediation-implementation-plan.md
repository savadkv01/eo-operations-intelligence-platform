# 17 — Pre-ML Data Gap Remediation Implementation Plan

## 1. Purpose and release decision

This plan closes the data gaps identified in the
[2026-11-21 full serving data analysis](../validation/2026-11-21-full-data-analysis.md)
before Phase 14b (climate machine learning) begins. Each gap was re-verified
against the live platform on **2026-11-21 between 21:20 and 21:45 +04**
(serving DuckDB, MinIO Bronze, PostgreSQL run metadata, Airflow metadata, the
Feast API, and the OpenAQ v3 locations API). The plan converts the findings into
file-level work packages with tests and exit gates.

**Decision:** Phase 14b training stays gated. Training for each use case may
start only after its work packages in Section 6 pass their exit gates:

| Phase 14b use case | Required work packages | Current status |
|---|---|---|
| AOD → PM2.5 regression | DG-0, DG-1, DG-2, DG-6 | **Blocked:** two pairable sites, one using low-cost sensors only |
| Dust event forecast (6–48 h) | DG-0, DG-1, DG-3, DG-6 | **Blocked:** no approved independent labels; 4 product-derived positives |
| Heatwave / LST-anomaly forecast | DG-0, DG-5, DG-6 | **Blocked:** no verified operational LST/SST and independent baseline |
| Vegetation features (EVI) | DG-4, DG-6 | **Restricted:** EVI backfilled for IN-PB-HR with sparse coverage |
| AOD → PM10 regression | DG-2 | **Blocked for UAE:** no PM10 source; India only after DG-2 |

This document authorizes no Phase 14 model work. Each work package must be
implemented under its owning phase (ingestion, transformation, quality, feature
store, or orchestration). Existing readiness gates remain in force.

## 2. Live verification of reported gaps

| Gap (reported) | Live evidence (2026-11-21) | Verdict | Root cause |
|---|---|---|---|
| **Stale Indian AOD** | Serving and **Bronze** `MODIS_AOD` both end at **2026-11-15** for IN-DEL-NCR, IN-GUJ-COAST, IN-PB-HR, and IN-THAR. All six UAE-Gulf AOIs reach 2026-11-18. `ingest_modis_aod` ran successfully on 11-19 and 11-20. | **Confirmed — ingestion gap** | [`modis_aod_ingest_dag.py`](../../ingestion/batch/dags/modis_aod_ingest_dag.py) selects only `region_sources["UAE-GULF"]["aod"]`; India relies on the manually triggered regional driver. |
| *(new)* Automated refresh does not reach serving | `transformation_medallion_batch` and `feature_store_materialization` are **paused** in Airflow. | **Accepted interim limitation** | Scheduled refresh is not available for the current phase. The on-demand `platform_batch_pipeline` is the verified refresh path from Bronze through serving. |
| *(new)* GEE transient failures | In run `manual__2026-11-20_e2e_backfill`, `MODIS_AOD` failed for AOI-ARABIA-E, AOI-IRAN, and AOI-IRAQ, and `SENTINELHUB_STATS` failed for AOI-DXB NDVI/NDWI, with `oauth2.googleapis.com` / `earthengine.googleapis.com` connection errors. | **New gap** | [`gee.py`](../../ingestion/api/gee.py) and [`gee_aod.py`](../../ingestion/api/gee_aod.py) call `getInfo()` without retry/backoff. |
| **Batch reports success despite source failures** | The same run records **8 FAILED units** (GEE, OAuth, and GFW AOI-GULF) and 1 zero-row unit (`OPENAQ:AOI-AUH`), but `metadata.batch_run` is `SUCCESS`. | **Confirmed** | [`batch_pipeline_dag.py`](../../pipelines/dags/batch_pipeline_dag.py) `_run_ingestion` always calls `logger.finish(status="SUCCESS")`. |
| **Dust labels not trainable** | 3,536 rows; **4 positives** (AOI-IRAN 1, IN-GUJ-COAST 3); IN-DEL-NCR never positive despite AOD up to 3.94. `uv_aerosol_index_mean` is populated in 1,008/3,536 rows. | **Confirmed** | `dust_flag` is a rule on the same AOD/aerosol-type inputs; no independent observation source exists. |
| *(new)* Divergent dust definitions | Python Gold uses `aod_mean ≥ 0.5` AND (`dust_fraction ≥ 0.5`, else `UV AI ≥ 1.0`). Legacy dbt uses `aod_mean ≥ 0.5 AND uv_aerosol_index_mean ≥ 1.0` only. | **Confirmed** | [`climate_silver_to_gold.py`](../../transformation/batch/climate_silver_to_gold.py) `dust_flag` vs [`fact_dust_event_daily.sql`](../../transformation/dbt/models/climate/fact_dust_event_daily.sql). Serving reads the Python Gold output. |
| **AOD → PM coverage** | Exact AOI/day joins: **AOI-DXB 344** PM2.5 / 0 PM10; **IN-DEL-NCR 293** PM2.5 / 293 PM10. | **Confirmed** | See the next four rows. |
| *(new)* IN-PB-HR not configured for OpenAQ | OpenAQ lists **185 locations**, including **49 CPCB reference PM2.5** and **47 CPCB PM10** sensors active in 2026. IN-PB-HR has 360 AOD days but 0 PM rows. | **New gap — configuration** | `INDIA.openaq` in [`settings.py`](../../ingestion/config/settings.py) is `("IN-DEL-NCR", "IN-MUM")`. |
| *(new)* PM AOIs without AOD | IN-MUM has 356 PM2.5 / 353 PM10 days, and AOI-NEM has 275 PM2.5 days; neither is in an AOD plan. | **New gap — configuration** | `aod` plans omit station AOIs. |
| *(new)* Dubai PM is low-cost only | All 13 active AOI-DXB PM2.5 sensors and 3 PM10 sensors are **AirGradient (non-monitor)**. Bronze DXB holds only `pm25` (137,762 records). | **New risk** | No sensor-grade lineage is carried. The current Dubai calibration target is low-cost sensor data. |
| *(new)* AOI-AUH source stale | OpenAQ AUH sensors were last active on 2024-05-20 (PM10) and 2023-06-07 (PM2.5). | **Source unavailable** | Zero-row ingestion is recorded as `SUCCESS`. |
| *(new)* OpenAQ pagination defect | In `fetch_raw`, measurement paging reassigns the location-page variable `page`. | **Latent bug** | It affects AOIs with more than 100 locations, such as IN-PB-HR. It must be fixed before IN-PB-HR is enabled. |
| **EVI missing** | 0/539 vegetation and 0/843 climate rows contain EVI. | **Confirmed** | [`gee_sentinel2.py`](../../ingestion/api/gee_sentinel2.py) supports only normalized-difference indices (NDVI/NDWI/NBR); EVI needs a three-band expression. Gold already accepts EVI. |
| **LST/SST missing** | 0/843 LST and SST values; all `warming_status` values are `not_evaluated`. | **Confirmed** | [`landsat.py`](../../ingestion/api/landsat.py) fetches `landsat-c2l2-sr` STAC metadata only; no LST or SST connector exists. 15 design/inventory documents reference thermal sources (MOD11A1, OISST, or Landsat thermal). |
| **Run lineage** | `manual__2026-11-21_full_12m_backfill__batch` is still `RUNNING`. `batch_finish` was `upstream_failed`. The 20:45 serving snapshot has no run record. The 11-15 master run was also `FAILED`, while its batch later finished as `SUCCESS`. | **Confirmed** | No `ALL_DONE` finalizer; manual backfill/refresh scripts do not write `metadata.*`; the serving DuckDB has no build manifest. |
| *(new)* Stale readiness text | `spectral_index_daily` says `silver_index` has zero rows, but serving has 539 NDVI and 488 NDWI rows. | **Documentation drift** | [`readiness.yaml`](../../feature_store/readiness.yaml) was not refreshed. |

## 3. Remediation principles

1. Never synthesize measurements, labels, or coverage. Missing remains missing.
2. Keep `not_evaluated`, `inconclusive`, `missing`, and measured negatives distinct.
3. Do not relax freshness, quality, or publication thresholds to pass a gate.
4. Require per-source and per-AOI evidence. A stage-level `SUCCESS` is not evidence.
5. Labels must be independent of model inputs. A rule on the same AOD/wind inputs cannot be a target.
6. Use only free/open sources within the 16 GB Docker constraint. Prefer server-side GEE reductions over raster downloads.
7. Carry sensor grade (reference vs low-cost), units, and source quality metadata from Bronze to serving.

## 4. Target lineage state

```mermaid
flowchart LR
    subgraph Sources
        GEE[GEE: MAIAC AOD, S2 EVI, MODIS LST, OISST]
        OAQ[OpenAQ v3: reference + low-cost PM]
        MET[IEM METAR archive: dust present-weather]
    end
    subgraph Orchestration
        RUN[(metadata.*_run / *_detail<br/>run_id, source outcome, coverage)]
    end
    GEE --> B[Bronze]
    OAQ --> B
    MET --> B
    B --> S[Silver<br/>natural-key dedupe, QA masks]
    S --> G[Gold<br/>fact_dust_event_daily, fact_air_quality_daily,<br/>fact_dust_observation_daily, dim_climate_baseline]
    G --> SV[serving.duckdb<br/>+ _build_manifest]
    SV --> FS[Feast views + label views]
    B -. batch_id .-> RUN
    S -. unit rows .-> RUN
    G -. unit rows .-> RUN
    SV -. run_id .-> RUN
    FS -. run_id .-> RUN
```

## 5. Work package dependency and sequence

```mermaid
flowchart TD
    DG0[DG-0 Run lineage + source-outcome gates] --> DG1[DG-1 On-demand AOD freshness + GEE retry]
    DG0 --> DG2[DG-2 OpenAQ coverage, sensor grade, PM pairs]
    DG1 --> DG2
    DG0 --> DG3[DG-3 Independent dust labels - METAR]
    DG1 --> DG3
    DG0 --> DG4[DG-4 EVI]
    DG0 --> DG5[DG-5 LST/SST + baselines]
    DG2 --> DG6[DG-6 Rebuild, readiness review, handoff]
    DG3 --> DG6
    DG4 --> DG6
    DG5 --> DG6
    DG6 --> P14[Phase 14b - per use case gate]
```

| Order | Package | Priority | Estimate (eng-days) | Blocks |
|---:|---|---|---:|---|
| 1 | DG-0 Run lineage and source-outcome gates | P0 | 3 | All |
| 2 | DG-1 On-demand AOD freshness and GEE resilience | P0 | 2 | PM2.5, dust |
| 3 | DG-2 OpenAQ coverage, sensor grade, and PM pairs | P0 | 4 | PM2.5 |
| 4 | DG-3 Independent dust labels | P0 | 6 | Dust forecast |
| 5 | DG-4 EVI acquisition | P1 | 2 | Vegetation features |
| 6 | DG-5 LST/SST ingestion and baselines | P2 | 5 | Heatwave/LST |
| 7 | DG-6 Rebuild, readiness review, and handoff | P0 | 2 | Phase 14b start |

DG-4 and DG-5 can run in parallel with DG-2 and DG-3. The PM2.5 track
(DG-0 → DG-1 → DG-2 → DG-6) is the shortest path to the first Phase 14b model.

## 6. Work packages

### DG-0 — Run lineage and source-outcome gates (P0)

**Objective:** Make every Bronze-to-Feast refresh traceable to a single run
identifier, and prevent per-source failures from appearing as full success.

| # | Task | Files | Change |
|---|---|---|---|
| 0.1 | Add a `PARTIAL` stage status | [`run_logger.py`](../../pipelines/common/run_logger.py) | Extend `_VALID_STATUSES` with `PARTIAL`. Add `StageRunLogger.summarize_units()`, returning counts of `FAILED`, `EMPTY`, and `SUCCESS` units. |
| 0.2 | Derive ingestion stage status from units | [`batch_pipeline_dag.py`](../../pipelines/dags/batch_pipeline_dag.py) `_run_ingestion` | Return `SUCCESS` only when no unit failed and no *expected* unit is empty. Return `PARTIAL` when some units fail or are unexpectedly empty, and include failed/empty unit names in `error_message`. Keep downstream execution tolerant, but propagate the status. |
| 0.3 | Classify zero-row outcomes | `_EMPTY_UNIT_DETAILS` in the same file | Classify each zero-row result as `empty_expected` (for example, FIRMS with no fires), `empty_source_stale` (for example, OpenAQ AUH), or `empty_unexpected`. Only `empty_unexpected` makes the stage `PARTIAL`. |
| 0.4 | Add a terminal finalizer | `batch_pipeline_dag.py`, [`master_pipeline_dag.py`](../../pipelines/dags/master_pipeline_dag.py) | Add a `batch_finalize` task with `trigger_rule=ALL_DONE`. It closes any `RUNNING` stage header as `FAILED` and records the failed task IDs. The master overall status must treat `PARTIAL` as non-success. |
| 0.5 | Set explicit timeouts | Both DAGs | Set `execution_timeout` for `ingestion_batch_ingest` and the `TriggerDagRunOperator` from the measured duration. The 11-20 batch took 68 minutes; use a 2× margin and record the value in [`OPERATIONS.md`](../../OPERATIONS.md). |
| 0.6 | Link manual runs | [`run_full_batch_ingest.py`](../../ingestion/scripts/run_full_batch_ingest.py), [`regional_ingest.py`](../../ingestion/scripts/regional_ingest.py), resumable backfill script, and Gold/serving refresh entry points | Add `--run-id` and `--parent-run-id` arguments. Write stage rows through `StageRunLogger`; store state-manifest paths, chunk coverage, `git rev-parse HEAD`, and a hash of `settings.climate.region_sources` in `details`. |
| 0.7 | Add a serving build manifest | Serving dbt `on-run-end` hook (`serving/dbt`) | Write `serving._build_manifest(run_id, git_sha, built_at, gold_snapshot_ts, model_count, test_pass, test_warn, test_error)`. |
| 0.8 | Record Feast lineage | [`gold_sync.py`](../../feature_store/materialize/gold_sync.py), [`runner.py`](../../feature_store/materialize/runner.py) | Read `_build_manifest.run_id` and persist it with each feature-view sync result. |
| 0.9 | Reconcile historical rows once | One-off SQL in `pipelines/sql/` | Update `manual__2026-11-21_full_12m_backfill__batch` to `FAILED` with `error_message='ingestion SIGTERM; closed by reconciliation'`, and insert a `manual__2026-11-21_12m_resumable_backfill` record that references the 29 state files and the 20:45 refresh. Run this only after confirming that no Airflow task is still active. |

**Tests:** extend [`test_run_logger.py`](../../pipelines/tests/test_run_logger.py)
for `PARTIAL` and unit summaries. Add DAG tests for (a) one failed unit →
`PARTIAL`, (b) only an expected-empty unit → `SUCCESS`, and (c) an upstream
failure → the finalizer closes the header as `FAILED`.

**Exit gate:**

- No `metadata.*_run` row remains `RUNNING` after its DAG run ends.
- Re-running the 11-20 unit mix yields `PARTIAL`, not `SUCCESS`.
- `serving._build_manifest.run_id` exists in the PostgreSQL run history and is
  recorded by Feast sync.

### DG-1 — On-demand AOD freshness and GEE resilience (P0)

**Objective:** Keep all ten AOD AOIs within the 96-hour dust target through
operator-triggered refresh, and propagate fresh data to serving and Feast
on demand. Scheduled automation is deferred for this platform phase.

| # | Task | Files | Change |
|---|---|---|---|
| 1.1 | Schedule all AOD AOIs | [`modis_aod_ingest_dag.py`](../../ingestion/batch/dags/modis_aod_ingest_dag.py) | Set `AOIS` to the ordered union of all regions' `aod` plans, plus the DG-2 station AOIs. Keep the 7-day late-arrival look-back and the MAIAC QA mask. |
| 1.2 | Add GEE retry and backoff | [`gee.py`](../../ingestion/api/gee.py), [`gee_aod.py`](../../ingestion/api/gee_aod.py) | Wrap `ee.Initialize` and `getInfo()` in bounded retries (for example, 4 attempts with exponential backoff and jitter) for `requests` connection errors, HTTP 429/5xx, and `ee.EEException` quota/transient messages. Do not retry authentication denials. |
| 1.3 | Add a per-AOI freshness check | [`feature_store/quality/climate.py`](../../feature_store/quality/climate.py), [`transformation/readiness.py`](../../transformation/readiness.py) | Calculate the latest qualifying `date_key` for each AOI. Emit `fresh`, `stale`, or `source_unavailable`, and store the result as a `metadata.ingestion_run_detail.details.freshness` entry. |
| 1.4 | Add an on-demand climate refresh | [`platform_batch_pipeline`](../../pipelines/dags/batch_pipeline_dag.py) and operator procedure | Run manually after Bronze ingestion: Silver `aerosol`, `wind`, `air_quality`, `index` → Gold climate marts → serving dbt build → optional Feast materialization. Propagate the DG-0 run ID and require an explicit operator trigger. No schedule or ExternalTaskSensor is configured. |
| 1.5 | Run a one-time India top-up | `regional_ingest.py --region INDIA --sources aod --run-id …` | Backfill 2026-11-16 through today, then rebuild through 1.4. |

**Decision — on-demand climate refresh (Task 1.4)**

| Option | Pros | Cons |
|---|---|---|
| **Chosen:** operator-triggered `platform_batch_pipeline` | Uses the verified full path and existing run lineage; no scheduler dependency | Full-domain run and operator timing |
| Add a dedicated `climate_daily_refresh` DAG | Bounded scope; independently pausable | Deferred until scheduling is enabled |
| Unpause `transformation_medallion_batch` | No new code | Rebuilds every domain; heavier resource use |
| Keep ad hoc scripts without lineage | Least change | Not acceptable for Bronze-to-serving evidence |

**Tests:** extend [`test_modis_aod.py`](../../ingestion/tests/test_modis_aod.py)
or [`test_gee_aod.py`](../../ingestion/tests/test_gee_aod.py) to assert that
India AOIs are in the DAG and that retries succeed after transient failures and
stop on authentication errors. Add a freshness classification test.

**Exit gate:**

- Before each on-demand operator run, every AOD AOI is measured as within 96
  hours or as evidence-backed `source_unavailable`.
- Three consecutive on-demand `platform_batch_pipeline` runs preserve the same
  gate decision and close with traceable run IDs.
- Feast materialization is performed only as an explicit manual follow-up.

### DG-2 — OpenAQ coverage, sensor grade, and AOD/PM pairs (P0 for PM2.5)

**Objective:** Produce a reference-grade, multi-site AOD/PM2.5 training
population with explicit sensor-grade lineage.

| # | Task | Files | Change |
|---|---|---|---|
| 2.1 | Fix location pagination | [`openaq.py`](../../ingestion/api/openaq.py) `fetch_raw` | Rename measurement paging to `meas_page`. Add a test with 2 location pages and more than 1 measurement page. |
| 2.2 | Carry sensor grade | `openaq.py` `_keep`; [`bronze_to_silver.py`](../../transformation/batch/bronze_to_silver.py) air-quality cleaner; Gold `fact_air_quality_daily`; serving `serving_air_quality_daily` | Stamp `is_monitor`, `provider`, and `sensor_grade` (`reference` / `low_cost`). Aggregate separate reference and low-cost means and counts (`pm25_ref_mean`, `pm25_lowcost_mean`, `reference_station_count`, `lowcost_station_count`). Do not blend sensor grades into one target. |
| 2.3 | Add a reference-monitor filter | `openaq.py` | Add a `monitors_only: bool` parameter that maps to the OpenAQ v3 `monitor=true` locations filter. Use it for dense AOIs to stay within request and rate-limit budgets. |
| 2.4 | Extend the source plan | [`settings.py`](../../ingestion/config/settings.py) `region_sources` | INDIA: add `IN-PB-HR` to `openaq` (with monitors only) and `IN-MUM` to `aod`. UAE-GULF: add `AOI-NEM` to `aod`. Record `AOI-AUH` OpenAQ as `source_stale` (last data 2024) in the coverage notes, not as a silent zero-row success. |
| 2.5 | Add station-collocated AOD (recommended) | New `GeeAodConnector.fetch_station_buffers()` in [`gee_aod.py`](../../ingestion/api/gee_aod.py) | Use one `reduceRegions` call per AOI/day over 10 km station buffers, with station IDs from OpenAQ metadata. Pairs are then station/day rather than AOI-mean/station-mean. |
| 2.6 | Backfill PM history | `regional_ingest.py` / resumable backfill (OpenAQ `resolution="hours"`) | Backfill 2025-11-20 through today for IN-PB-HR and AOD for IN-MUM and AOI-NEM under DG-0 run IDs. |
| 2.7 | Profile pairs and gate training | New `quality/profiling/climate/aod_pm_pairs.py` → versioned JSON in `docs/validation/` | Report pairs by site, month, sensor grade, and parameter; units; AOD valid fraction; and missingness. Calculate the gate in the next table. |

**Decision — PM target semantics:** train on **PM2.5 concentration (µg/m³)**
from reference monitors, not AQI. AQI is a piecewise, standard-specific
transform (`IN_CPCB_NAQI_2014` vs. `US_EPA_PRE2024`), so mixing standards would
corrupt the target. Low-cost (AirGradient) Dubai data is a separate, labeled
experiment, because it needs humidity correction before it can be compared with
reference data.

**Implementation caveat (2026-12-06):** OpenAQ describes `isMonitor` as
official-monitoring status, not instrument certification. Current
`reference`/`low_cost` values are provisional proxies for explicit true/false;
unknown metadata remains null. Instrument-grade validation and owner approval
are required before treating these proxies as a reference training population.
The 2026-12-06 manual Silver → Gold → serving rebuild exposed these fields;
historical rows with missing monitor metadata remain unclassified.

**Proposed PM2.5 readiness gate (domain-owner approval required before
measurement):**

| Criterion | Proposed threshold |
|---|---|
| Reference-grade sites with pairs | ≥ 3 (expected: IN-DEL-NCR, IN-MUM, IN-PB-HR) |
| Paired days per site | ≥ 250, spanning ≥ 9 calendar months including monsoon and winter |
| Evaluation design | Chronological holdout (last 2 months) and leave-one-site-out |
| Scope statement | India reference-grade PM2.5. UAE is low-cost only and limited to an exploratory experiment. UAE PM10 is out of scope. |

**Tests:** extend [`test_openaq.py`](../../ingestion/tests/test_openaq.py)
(pagination, `monitors_only`, grade stamping),
[`test_regional_ingest.py`](../../ingestion/tests/test_regional_ingest.py)
(new plan entries), and Silver/Gold air-quality tests (grade-separated
aggregates).

**Exit gate:** the pair profile is committed, the proposed gate is approved
and then met, and unsupported regions and parameters are explicitly marked
blocked in [`readiness.yaml`](../../feature_store/readiness.yaml).

### DG-3 — Independent dust-event labels (P0 for dust forecasting)

**Objective:** Replace the circular `dust_flag` target with observed dust
events from an independent instrument, with enough history to train and
evaluate a 6–48-hour forecast.

**Decision — label source:**

| Option | Independence | Coverage | Cost | Verdict |
|---|---|---|---|---|
| **METAR present-weather reports** (Iowa Environmental Mesonet ASOS/METAR archive; codes `DU`, `SA`, `BLDU`, `BLSA`, `DS`, `SS`, `PO` with visibility) | Surface human/automated observation; independent of satellite AOD | Hourly or half-hourly; airports in or near all ten dust AOIs; multi-year archive | Free CSV API | **Chosen** |
| TROPOMI UV Aerosol Index | Different satellite instrument, but still a column aerosol proxy | Daily; 1,008/3,536 rows populated | Already ingested | Use as a feature or corroborator, not as the label |
| PM10 exceedance at reference monitors | Independent ground measurement | India only; urban sources confound dust | Covered by DG-2 | Secondary corroborator for IN-DEL-NCR |
| Product `dust_flag` / `transport_flag` | **Not independent** (same AOD/wind inputs) | 4 positives | — | **Rejected as target** |
| CAMS/MERRA-2 dust reanalysis | Model output | Gridded | Large downloads; excluded by Phase 14b scope | Deferred |

| # | Task | Files | Change |
|---|---|---|---|
| 3.1 | Confirm source feasibility | `tools/datasource-preflight/sources.py` | Verify IEM station metadata, select stations by AOI bbox containment, and confirm report density and archive depth. Candidate airports must be verified, not assumed; examples include OMDB/OMDW (DXB), VIDP (DEL-NCR), VAAH/VABJ (GUJ), VIAR (PB-HR), VIJO/VIBK (THAR), and ORBI (IRAQ). |
| 3.2 | Build a METAR connector | New `ingestion/api/iem_metar.py`, new DAG `ingestion/batch/dags/metar_ingest_dag.py` | Use an operator-triggered bounded request per verified station list and land Bronze source `METAR`. Keep raw METAR text, `wxcodes`, `vsby`, `sknt`, and `drct`. Add a backfill mode for multi-year history. |
| 3.3 | Add a Silver observation table | `transformation/batch/climate_bronze_to_silver.py` | Create `silver_surface_obs` with the natural key `(station, obs_ts)`, parsed present-weather tokens, visibility in km, and a QC flag. |
| 3.4 | Add a Gold label mart | `transformation/batch/climate_silver_to_gold.py`, [`gold_lakehouse.py`](../../transformation/batch/gold_lakehouse.py) | Create `fact_dust_observation_daily(aoi_key, date_key, station_count, report_count, dust_report_count, min_visibility_km, dust_observed, label_source, label_version)`. Set `dust_observed` when at least *N* dust-code reports occur with visibility ≤ 5 km. Exclude `HZ` alone, and keep `N` and the visibility threshold configurable and versioned. |
| 3.5 | Reconcile dust rules | [`fact_dust_event_daily.sql`](../../transformation/dbt/models/climate/fact_dust_event_daily.sql) | Align it with the Python rule (`dust_fraction` first, UV AI fallback), or remove it from the dust path and label it `demonstrator`. Add a parity test in [`test_climate_rules.py`](../../transformation/tests/test_climate_rules.py). |
| 3.6 | Extend AOD history | `gee_aod.py` server-side time-series mode | For label AOIs, backfill MAIAC AOD for the METAR history window using `ImageCollection.map` + `reduceRegion` with one call per AOI-year instead of one call per day. Bound the backfill to the years needed to meet the label gate. |
| 3.7 | Build forecast labels | [`feature_store/training/dataset.py`](../../feature_store/training/dataset.py), new label view in `feature_store/feature_repo/climate/` | Align observed targets with leakage-safe feature availability. UTC day t+1 or t+2 alone does **not** prove a 6–48-hour horizon; event times or an approved alternative target definition are required. |
| 3.8 | Profile labels | Profiling script → `docs/validation/` | Report positives by AOI, season, and year; base rate; and agreement with `dust_flag` and UV AI. Agreement is diagnostic only and must not be used as a target. |

**Proposed dust readiness gate (owner approval required):**

- At least 30 positive label-days per region in the training window and at least
  10 in the chronological test window.
- At least 3 years of history.
- Labels and features pass a leakage test.

**Source check (2026-12-06):** Official IEM station coordinates place the
listed candidates inside their respective AOI bounding boxes. Sampled station
days show variable reporting density; these checks do not establish full
historical coverage or validate the experimental Silver/Gold label path. See
the [readiness report](../validation/2026-12-06-pre-ml-readiness.md). The METAR
DAG is on demand and should not be used for label production until those checks
are complete.

An experimental `surface_obs` Silver entry point now preserves raw METAR
fields, missing weather, visibility, and request AOI, and deduplicates by
station and UTC report time. It is not part of the standard batch. The
experimental observation helper emits positives or unknown, never negative
labels without an approved observation-completeness policy. The pure Gold
builder exposes a separate unapproved candidate mart only when surface
observations are supplied; it is not written by the standard Spark job.
Calendar-day alignment produces candidate labels, not a 6–48-hour training
target. The manual METAR DAG accepts bounded UTC historical windows, but does
not yet provide complete DG-0 lineage.

If the gate is not met, the dust forecast remains blocked or is formally
descoped. No synthetic positives are permitted.

**Tests:** METAR parser fixtures (dust, sand, blowing dust, haze-only,
missing visibility); natural-key deduplication; label thresholds; horizon
shift and leakage tests in
[`test_training_dataset.py`](../../feature_store/tests/test_training_dataset.py).

### DG-4 — EVI acquisition (P1)

| # | Task | Files | Change |
|---|---|---|---|
| 4.1 | Add expression-based indices | [`gee_sentinel2.py`](../../ingestion/api/gee_sentinel2.py) | Add `INDEX_EXPRESSIONS = {"EVI": "2.5*(NIR-RED)/(NIR+6*RED-7.5*BLUE+1)"}` using B8, B4, and B2 scaled by 1e-4. Use the existing SCL cloud mask and clamp output to [-1, 1]. Keep `INDEX_BANDS` for normalized differences. |
| 4.2 | Plan on-demand EVI | [`gee_sentinel2_ingest_dag.py`](../../ingestion/batch/dags/gee_sentinel2_ingest_dag.py), [`regional_ingest.py`](../../ingestion/scripts/regional_ingest.py) (`"SENTINELHUB_STATS:EVI": "evi"`), `settings.py` (`"evi": ("IN-PB-HR",)`) | Limit EVI to AOIs with a defined vegetation question; IN-PB-HR has crop stress. Trigger manually. |
| 4.3 | Backfill EVI | `regional_ingest.py --sources evi` | Backfill 2025-11-20 through today with a DG-0 run ID. Do not fill non-acquisition days. |

**Tests:** formula on known reflectances, scaling, clamping, masked-pixel
exclusion, and sparse-date behavior. Gold already routes EVI
(`climate_silver_to_gold.py` attributes `{"NDVI", "EVI"}`).

**Exit gate:** EVI is populated on every valid IN-PB-HR acquisition date, and
the valid-pixel fraction is reported. The vegetation product's
`evi_valid_pixel_fraction` is the mean of contributing EVI coverage values;
the existing `valid_pixel_fraction` also includes other vegetation indices and
must not be interpreted as EVI-only coverage. The new field is present in the
2026-12-06 rebuilt serving product.

### DG-5 — LST/SST ingestion and climatology baselines (P2)

**Decision — thermal sources** (all available through the existing GEE
credential, so no new authentication is needed):

| Measure | Source | Resolution | QA | Chosen because |
|---|---|---|---|---|
| LST | MODIS `MODIS/061/MOD11A1` `LST_Day_1km` (× 0.02 K → °C) | 1 km, daily, 2000–present | `QC_Day` bits 0–1 | Long record enables a climatology. Landsat thermal data is sparse (16-day revisit) and requires per-scene processing. |
| SST | NOAA `NOAA/CDR/OISST/V2_1` `sst` (× 0.01 °C) | 0.25°, daily, 1981–present | `ice` mask | Standard climate record with a 1991–2020 WMO-normal period. |

| # | Task | Files | Change |
|---|---|---|---|
| 5.1 | Add thermal connectors | New `ingestion/api/gee_thermal.py` (`GeeLstConnector`, `GeeSstConnector`) | Land Bronze sources `MODIS_LST` and `NOAA_OISST`, then emit Silver index rows (`index_name` = `LST` / `SST`) that the existing Gold path already consumes. |
| 5.2 | Define AOI scope | `settings.py` | LST: all land AOIs. SST: marine/coastal AOIs only (AOI-GULF, AOI-COAST, IN-GUJ-COAST, IN-MUM). |
| 5.3 | Version the baseline | New Gold `dim_climate_baseline(aoi_key, doy, measure, mean, std, n_years, period, version)` | Compute the baseline server-side once (LST 2003–2022; SST 1991–2020) using a ±7-day smoothing window. Calculate anomalies as observation minus baseline. Never derive the baseline from the evaluation window. |
| 5.4 | Reconcile documentation | The 15 design/inventory documents that reference thermal sources, starting with [`01-climate-dataset-inventory.md`](./climate/01-climate-dataset-inventory.md), [`01-dataset-inventory.md`](./01-dataset-inventory.md), and [`DATA-INVENTORY.md`](../../DATA-INVENTORY.md) | Mark `landsat.py` as scene metadata only and document LST/SST as *implemented* or *planned* to match the code. |

**Tests:** unit scaling, QC bit masking, SST land-mask exclusion, baseline
day-of-year wraparound, and anomaly sign.

**Implementation safety:** Offline baseline preparation and point-in-time
checks exist, but no real reviewed baseline or trusted artifact loading has
been established. The production Gold writer supplies no baseline and rejects
attributed LST/SST rather than deriving one from evaluation observations.
Live OISST ingestion remains disabled while its ice-band null semantics are
unverified. See the [thermal baseline contract](./dg5-thermal-baseline-contract.md).

**Exit gate:** LST and SST populate in-scope climate rows, `warming_status`
is evaluated against a versioned baseline, and `climate_indicator_aoi_daily`
quality passes.

### DG-6 — Rebuild, readiness review, and handoff (P0)

| # | Task | Output |
|---|---|---|
| 6.1 | Run one DG-0-linked rebuild from Bronze to Feast | Run ID present in all stage tables and `_build_manifest` |
| 6.2 | Re-run the full serving analysis queries | `docs/validation/<date>-pre-ml-readiness.md`, with the same queries as the 2026-11-21 analysis plus the DG-2 and DG-3 profiles |
| 6.3 | Update readiness from evidence only | [`readiness.yaml`](../../feature_store/readiness.yaml): update `dust_aoi_daily`, `air_quality_aoi_daily`, `vegetation_health_aoi_daily`, and `climate_indicator_aoi_daily`; correct the stale `spectral_index_daily` blocker; add label views |
| 6.4 | Run the focused test suites | `ingestion/tests`, `transformation/tests`, `pipelines/tests`, `feature_store/tests`, and `serving/tests` affected by DG-0 through DG-5 |
| 6.5 | Hand off | Per-use-case go/no-go entry in Section 1, signed off by the domain owner |

## 7. KPIs and exit metrics

| KPI | Baseline (2026-11-21) | Target |
|---|---:|---:|
| AOD AOIs within 96 h | 6/10 | 10/10, or explicit `source_unavailable` |
| Batch runs whose status matches unit outcomes | 0% (8 failed units → `SUCCESS`) | 100% |
| Stage headers left `RUNNING` after DAG end | 1 | 0 |
| Serving snapshots with a traceable run ID | 0 | 100% |
| Reference-grade PM2.5 sites with AOD pairs | 1 (IN-DEL-NCR) | ≥ 3 |
| AOD/PM2.5 paired days (all grades) | 637 | ≥ 1,300 (upper bound with IN-PB-HR, IN-MUM, and AOI-NEM added) |
| Independent dust positive label-days | 0 | Proposed gate (DG-3) |
| EVI coverage on valid IN-PB-HR acquisitions | 0% | 100% |
| LST/SST populated in in-scope climate rows | 0% | ≥ 80% of valid-QA days |
| GEE unit failure rate per run | 5/14 `MODIS_AOD` + `SENTINELHUB_STATS` units on 11-20 | < 2%, after retries |

## 8. Risks and trade-offs

| Risk | Impact | Mitigation |
|---|---|---|
| MAIAC publication lag and cloud or monsoon gaps | Freshness may breach 96 h even with scheduling | Separate `source_unavailable` from `stale`; keep the 7-day re-query. |
| GEE quotas from added AOIs, station buffers, EVI, and thermal data | Throttling and longer runs | Use server-side `reduceRegions` and time-series mapping; stagger DAG schedules; use the DG-0 timeout margin. |
| OpenAQ rate limits with 185 IN-PB-HR locations | Capped coverage | `monitors_only=True` (49 CPCB); keep existing backoff and log coverage notes. |
| METAR station sparsity or reporting bias (airports, daytime manning) | Missed events and spatial mismatch | Report per-station density; require multiple stations where available; document as a label limitation. |
| Low-cost sensor bias in Dubai | Biased calibration | Separate the grade column; keep the UAE experiment exploratory; do not pool it with reference data. |
| Rebuild load on a 16 GB laptop | OOM or slow Spark | Climate-only refresh DAG; bounded date windows; existing disk-backed Silver path. |
| Pressure to start ML early | Circular or ungeneralizable models | Per-use-case gates in Section 1; thresholds must be fixed before measurement. |

## 9. Assumptions

- The daily-grain approximation (labels on day t+1 or t+2) is acceptable for
  the Phase 14b 6–48-hour horizon. Sub-daily forecasting is deferred because
  AOD features are daily.
- The IEM METAR archive and the GEE MOD11A1 and OISST collections remain freely
  accessible under the existing project credentials. DG-3.1 and DG-5 begin with
  feasibility checks.
- Estimates assume one engineer and the current Docker stack, and exclude
  domain-owner review time.
- Proposed thresholds are planning defaults. Gates are binding only after
  approval and must not be changed after results are observed.

## 10. Out of scope

- Phase 14/14b training, inference, registry, and model monitoring.
- Flood `not_evaluated` coverage (179/488 rows), maritime unmatched SAR
  (53.4%), and vessel review backlog. These do not block Phase 14b climate use
  cases and are tracked under the full data analysis recommendations.
- UAE PM10 (no open source identified) and AOI-AUH ground PM (OpenAQ source
  stale since 2024).
- Paid or managed services, CAMS/ERA5 gridded downloads, and full-raster
  processing.

## 11. Selected PM/AOD backfill execution evidence (2026-12-05 UTC)

The selected historical remediation scope was OpenAQ reference-monitor data for
IN-PB-HR and MODIS AOD for IN-MUM and AOI-NEM. Each source/AOI was ingested in
30-day chunks over the requested window, **2025-11-20 through 2026-12-04**.
All three resumable states report **13/13 chunks successful**, with no failed
sources or partial chunks.

| Source / AOI | Bronze / serving evidence |
|---|---|
| OpenAQ / IN-PB-HR | 384,549 Bronze measurements. The refreshed serving product has 367 days with both PM2.5 and PM10 values out of the 380-day window; 13 days have no PM measurement. |
| MODIS AOD / IN-MUM | 261 non-null AOD AOI-days, from 2025-11-20 through 2026-11-29. |
| MODIS AOD / AOI-NEM | 364 non-null AOD AOI-days, from 2025-11-20 through 2026-11-30. |

Within the backfill window, the refreshed products contain 357 paired PM2.5/AOD
days and 357 paired PM10/AOD days for IN-PB-HR, plus 252 PM2.5/AOD days and
249 PM10/AOD days for IN-MUM. The requested end date is later than the latest
non-null AOD date served for either AOI; no daily values were synthesized to
fill absent source observations.

The full Bronze → Silver → Gold rebuild completed, including 992,757 rows in
`silver_air_quality`, 4,261 rows in `silver_aerosol`, and 2,247 / 4,261 rows
in `fact_air_quality_daily` / `fact_dust_event_daily`. The Gold dbt
demonstrator passed 10/10 tests; the refreshed serving project built 16/16
models and passed 128/128 tests. These results close the selected ingestion
gaps only; they do not complete DG-0 through DG-6 or lift the Phase 14b model
readiness gates.

## 12. Glossary

| Term | Definition |
|---|---|
| AOD | Aerosol Optical Depth; satellite column aerosol loading, not surface PM |
| MAIAC | Multi-Angle Implementation of Atmospheric Correction; MODIS AOD product (MCD19A2) |
| METAR | Routine aviation weather report that includes present-weather codes and visibility |
| Present-weather dust codes | `DU` widespread dust, `SA` sand, `BLDU`/`BLSA` blowing dust or sand, `DS`/`SS` duststorm or sandstorm, `PO` dust whirls |
| Reference monitor | Regulatory-grade station (for example, CPCB); OpenAQ `isMonitor = true` |
| Low-cost sensor | Optical particle sensor (for example, AirGradient); requires correction before comparison |
| `PARTIAL` | Stage status when some source units failed or were unexpectedly empty |
| Build manifest | Table in `serving.duckdb` linking the snapshot to its run ID, code version, and test results |
| Climatology baseline | Multi-year day-of-year mean and standard deviation used to compute anomalies |
| Independent label | Target derived from observations not used as model inputs |
| Point-in-time join | Feature retrieval limited to data available at prediction time |
