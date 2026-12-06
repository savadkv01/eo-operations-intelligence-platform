# EO Scope Realignment — End-to-End Validation (2026-12-05)

> **Result: DATA-PIPELINE RUN PASSED WITH AN ORCHESTRATION CAVEAT; WS-8 NOT
> SIGNED OFF.** The recovered batch and streaming child runs completed through
> BI and AOI/day reconciliation. The original master trigger chain did not
> complete normally, several source pre-flight checks still fail, and Feast
> checks were not run.

## 1. Scope

Validation of the repository after the EO scope realignment, following the
WS-8 criteria in the [scope-realignment plan](../audit/2026-12-05-eo-scope-realignment-plan.md).
The user authorized the `platform_master_pipeline` despite the pre-flight
failures. The initial batch attempt OOM-failed at Gold. After increasing Spark
memory, only the failed Gold task and its blocked downstream tasks were cleared;
Bronze and Silver were not re-ingested. Once the batch completed, the streaming
child was started with the original linked run ID because the master trigger
task had already failed.

## 2. Environment Checks

| Check | Result | Evidence |
|---|---|---|
| Docker Compose configuration | Pass | All seven compose files validated with the local `infrastructure/env/.env`. |
| Runtime services | Started | PostgreSQL, MinIO, Kafka, Spark master/worker, Iceberg REST, Airflow, Superset, and Kafka UI were running. |
| Docker memory | Pass for configured laptop envelope | Docker reports 16,655,601,664 bytes (about 15.5 GiB) and 8 CPUs. |
| Airflow | Healthy after recovery restart | The initial webserver health check failed; the container was restarted to stop the stalled consumer, then became healthy. |
| Spark memory | Increased for recovery | Spark master container limit/reservation raised to 4/2 GiB; driver heap raised from 1 to 2 GiB. |
| Runtime data | Changed | Batch and streaming runs wrote Bronze, Silver, Gold, serving, and BI data. Do not treat runtime storage as unchanged. |

## 3. Offline Test Results

| Suite | Result |
|---|---:|
| `ingestion/tests` | 82 passed |
| `transformation/tests` | 167 passed |
| `pipelines/tests` | 20 passed |
| `serving/tests` | 45 passed |
| `feature_store/tests` | 22 passed, 2 skipped |
| `bi/powerbi/tests` | 16 passed |
| **Total** | **352 passed, 2 skipped** |
| Post-fix streaming regression tests | **14 passed** | `ingestion/tests/test_firms_streaming.py` and `pipelines/tests/test_streaming_pipeline_dag.py` |

The two skipped feature-store cases require the PostgreSQL-backed integration
environment. The full offline suite preceded the streaming recovery fix; the
two affected streaming test files were rerun afterward. A Starlette deprecation
warning about the `httpx` test client did not fail tests.

## 4. Live Data-Source Pre-flight

The shared-credentials pre-flight produced **9 PASS, 5 FAIL, 0 WARN, 0 SKIP**
across 14 checks.

| Source/check | Result | Observation |
|---|---|---|
| NASA POWER | Pass | Daily point series retrieved. |
| NASA FIRMS / VIIRS | Pass, with a data caveat | Request succeeded but returned **0 detections**. This does not establish that the streaming replay acceptance dataset is non-empty. |
| Copernicus Sentinel-1/2 | Fail | Catalog reachable; credentials rejected with HTTP 401. |
| Sentinel Hub OAuth | Pass | OAuth client validated and token acquired. |
| Sentinel Hub Statistical | Fail | Request rejected with HTTP 403. |
| Landsat STAC | Pass | Collection reachable. |
| NASA Earthdata CMR | Pass | Three collections found. |
| Copernicus EMS | Pass | Portal reachable. |
| Global Fishing Watch | Pass | Token authenticated. |
| NASA api.nasa.gov | Fail | HTTP 503. |
| OpenAQ | Pass | Three stations found in the AOI. |
| TROPOMI | Fail | Statistical request rejected with HTTP 403. |
| MODIS/VIIRS AOD | Pass with limitation | OAuth validated; AOD collection access is account-dependent. |
| Google Earth Engine | Fail | Configured service-account key file was not found. |

## 5. Live End-to-End Run

The user-authorized run used parent ID
`manual__2026-12-05_eo_scope_realign_live` and batch ID
`manual__2026-12-05_eo_scope_realign_live__batch`.

| Stage | Result | Evidence |
|---|---|---|
| Bronze ingestion | Pass | `ingestion_batch_ingest` succeeded at 11:29:40 UTC. Its return value included 23,563 OpenAQ Delhi records and 24,201 OpenAQ Mumbai records, alongside batches from other sources. |
| Silver transformations | Pass | Fire, vessel, maritime, scene, index, air quality, aerosol, atmospheric-column, and wind transformations all succeeded. |
| Gold lakehouse | Pass after recovery | Initial attempts exited 137 when Docker OOM-killed the 2 GiB Spark master. After raising the master limit to 4 GiB and driver heap to 2 GiB, `transformation.gold_lakehouse` succeeded on attempt 3. |
| Serving and BI | Pass | Gold dbt, serving models, BI refresh, and `batch_finish` succeeded. `metadata.batch_run` is `SUCCESS`, `total_rows=1,335,823`. |
| FIRMS replay | Pass | The linked streaming child replayed 8,853 Bronze records with source event times preserved. |
| Raw consumer | Pass after targeted recovery | The original consumer committed 8,800 records and stalled on 53. After the Airflow restart, it resumed from the existing Kafka offsets, wrote the remaining 53, and left zero lag; no offset reset or full replay was performed. |
| Validation consumer | Pass | Processed 8,853 records: 2,335 valid and 6,518 rejected/quarantined. The task log includes duplicate-checksum quarantine warnings; review this volume before treating it as domain acceptance. |
| Streaming transform and reconciliation | Pass | Produced 37 hourly AOI rows. All 14 compared AOI/day keys matched Gold exactly (zero differences; no mismatches; documented tolerance was 5 detections or 25%). |
| Feast | Not run | Feast integration/apply checks are not part of the recovered batch/stream DAG run. |

Final streaming metadata is `SUCCESS` with `total_rows=11,278`; the streaming
detail rows are replay 8,853, resumed raw write 53, validation valid 2,335, and
hourly stream output 37. The raw-consumer detail is only the resumed attempt:
the first attempt's 8,800 writes were committed but did not produce a final
stage record before termination. The Kafka offsets and task logs verify all
8,853 raw records landed; `streaming_run.total_rows` is the sum of recorded
stage rows, not a unique-record count across retries. Both raw-writer and
validator consumer groups finished with zero lag.

The original master run initially failed its `trigger_batch_pipeline` task
during the Gold OOM; `trigger_streaming_pipeline` consequently became
`upstream_failed`. The batch child was recovered by clearing only Gold and its
blocked downstream tasks, and the streaming child was then started manually
with the expected parent linkage. After both children succeeded, only
`master_finish` was rerun to refresh `metadata.master_run` to `SUCCESS`.
Airflow now reports the master run as `success`, but its original trigger task
states remain failed/upstream-failed. Therefore this is a successful recovered
data-plane run, not a clean execution of the master trigger chain.

## 6. Required Follow-up

1. Resolve the outstanding source pre-flight failures (Copernicus credentials,
   Sentinel Hub Statistical/TROPOMI HTTP 403 responses, NASA API HTTP 503, and
   the Google Earth Engine key path).
2. Review the 6,518 validation rejects/quarantines, including duplicate
   handling, before treating the replay as domain-certified.
3. Make streaming stage-row metrics retry-aware so records committed by an
   interrupted attempt are included in the eventual run detail.
4. Improve master-pipeline recovery/observability so a recovered child run does
   not require manual triggering and a successful `all_done` finalizer cannot
   obscure failed trigger tasks.
5. Run Feast integration/apply checks separately if they remain part of the
   WS-8 acceptance scope.

**Release decision:** The live batch data path through BI and the streaming
replay/reconciliation gates passed after recovery. Keep WS-8 sign-off on hold
until the source pre-flight issues, validation-reject review, orchestration
recovery caveat, and applicable Feast checks are resolved.
