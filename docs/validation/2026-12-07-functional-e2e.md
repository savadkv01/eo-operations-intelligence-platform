# Functional End-to-End Run - 2026-12-07

## Run Summary

| Area | Result | Evidence |
|---|---|---|
| Offline repository suites | **PASS** | 494 tests collected; combined ingestion, transformation, serving, quality, feature-store, ML, pipelines, and BI suite exited successfully |
| Feature-store API suite | **PASS** | 54 passed, 3 skipped |
| ML training smoke | **PASS** | Accuracy 0.90, precision 0.80, recall 1.00, F1 0.89; acceptance gates passed |
| Batch inference smoke | **PASS** | 100 synthetic rows produced predictions |
| Serving database | **AVAILABLE** | 11 serving products and KPI aggregates present |
| Live batch DAG | **RUNNING** | Run `ft_e2e_20261207`; batch start succeeded and `ingestion_batch_ingest` was running at final capture |

The live run is not a successful end-to-end pass until the DAG reaches a terminal
`success` state and the downstream serving and BI tasks complete.

## Functional Use-Case Results

| Use case | FT IDs | Executable evidence | Result |
|---|---|---|---|
| Wildfire monitoring | FT-FIRE-01 to FT-FIRE-05 | 5,163 certified wildfire rows available | **PARTIAL**: data and contracts tested; polygon/domain sign-off remains external |
| Flood monitoring | FT-FLOOD-01 to FT-FLOOD-04 | 507 flood rows available | **PARTIAL**: product contract tested; permanent-water domain validation remains open |
| Maritime monitoring | FT-VESSEL-01 to FT-VESSEL-04 | 320 maritime activity rows; vessel demonstrator remains 140 rows | **PARTIAL**: area product executable; vessel heuristic is not certified event evidence |
| Disaster prioritization | FT-AOI-01 to FT-AOI-04 | 18 AOI validation rows | **PARTIAL**: evidence product available; EMS coverage/domain agreement remains release input |
| EO change detection | FT-CHANGE-01 to FT-CHANGE-03 | Serving change code and spectral unit tests | **NOT CERTIFIED**: no independent before/after acceptance window |
| Image catalog | FT-CAT-01 to FT-CAT-04 | 137 searchable scenes | **PARTIAL**: catalog contract executable; live query certification remains |
| Executive rollup | FT-EXEC-01 to FT-EXEC-03 | 879 platform KPI rows; 821 climate KPI rows | **PASS** (data shape and rollup availability) |
| Trust, freshness, access | FT-TRUST-01 to FT-TRUST-05 | Freshness and readiness endpoints, feature-store gates | **PARTIAL**: automated controls pass; RLS/DAG SLA evidence is environment-dependent |
| Climate/AQ/dust | FT-CLIM-01 to FT-CLIM-05 | 2,253 AQ, 4,293 dust, and 879 climate indicator rows | **PARTIAL/BLOCKED**: products are queryable; dust label and heatwave evidence gates remain open |

## Serving Data Evidence

| Data product | Row count |
|---|---:|
| `serving_wildfire_daily` | 5,163 |
| `serving_flood_daily` | 507 |
| `serving_maritime_activity_daily` | 320 |
| `serving_aoi_validation` | 18 |
| `serving_scene_catalog` | 137 |
| `serving_vessel_activity` | 140 |
| `serving_air_quality_daily` | 2,253 |
| `serving_dust_event_daily` | 4,293 |
| `serving_climate_indicator_daily` | 879 |
| `mv_kpi_platform_daily` | 879 |
| `mv_kpi_climate_daily` | 821 |

## Live Pipeline State

```text
Run ID: ft_e2e_20261207
DAG: platform_batch_pipeline
State at capture: running
batch_start: success
ingestion_batch_ingest: running
Downstream tasks: not started / pending
```

This run must be observed to `success` before it can be counted as a live
ingestion-through-BI functional pass.

## ML and Readiness Results

| Check | Result |
|---|---|
| Base temporal split | PASS |
| Acceptance gate rejection behavior | PASS |
| Batch inference contract | PASS |
| Local model registry SHA | PASS |
| Independent dust-label gate | BLOCKED |
| AOD-to-PM paired training data | BLOCKED |
| Heatwave/LST forecasting | DEFERRED |
| Dust/smoke CV | DEFERRED |

The dust and climate blockers match [feature_store/readiness.yaml](../../feature_store/readiness.yaml):
product-rule dust labels are not independent observations, and LST/SST evidence
is unavailable in the climate product.

## Release Decision

**Not fully release-ready.**

- PASS: offline code contracts, serving availability, ML smoke execution, and
  feature-store readiness behavior.
- HOLD: domain-certified P1 use-case outcomes, independent dust labels,
  LST/heatwave evidence, live DAG terminal success, and environment-dependent
  RLS/SLA certification.
