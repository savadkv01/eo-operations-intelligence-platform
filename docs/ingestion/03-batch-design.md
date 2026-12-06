# 03 - Batch Ingestion Design (Airflow)

> **Phase 8 - Data Ingestion** · Document 03 of 17

## Purpose

Design the Airflow batch ingestion system: DAG categories, scheduling, retry/backoff, and incremental loads. Implemented in [`ingestion/batch/`](../../ingestion/batch/).

## DAG Categories

| DAG | Source | Trigger | File |
| --- | --- | --- | --- |
| `ingest_nasa_firms` | NASA FIRMS / VIIRS fire | manual | [nasa_firms_ingest_dag.py](../../ingestion/batch/dags/nasa_firms_ingest_dag.py) |
| `ingest_nasa_power` | NASA POWER weather | manual | [nasa_power_ingest_dag.py](../../ingestion/batch/dags/nasa_power_ingest_dag.py) |
| `ingest_openaq` | OpenAQ measurements | manual | [openaq_ingest_dag.py](../../ingestion/batch/dags/openaq_ingest_dag.py) |
| `ingest_tropomi` | Sentinel-5P trace gases | manual | [tropomi_ingest_dag.py](../../ingestion/batch/dags/tropomi_ingest_dag.py) |
| `ingest_modis_aod` | MODIS aerosol optical depth | manual | [modis_aod_ingest_dag.py](../../ingestion/batch/dags/modis_aod_ingest_dag.py) |
| `ingest_gee_sentinel2` | Sentinel-2 scenes and indices | manual | [gee_sentinel2_ingest_dag.py](../../ingestion/batch/dags/gee_sentinel2_ingest_dag.py) |

All ingestion DAGs use `schedule=None` and `catchup=False`; transformation,
feature-store, streaming, and master DAGs are also manual-trigger only.

Earth-observation imagery (Sentinel/Landsat) ingestion lands **metadata + object keys** (not pixels) — same pattern, deferred to expansion due to volume.

## DAG Design Rules

| Rule | Setting |
| --- | --- |
| Retries | 3 |
| Retry delay | 2 min, exponential backoff |
| Max retry delay | 30 min |
| Catchup | disabled (NRT sources) |
| Idempotency | each run writes a new `batch_id`; Bronze is append-only |

Defaults centralised in [_defaults.py](../../ingestion/batch/dags/_defaults.py).

## Shared Ingest Task

All DAGs call one connector-agnostic function, [`run_connector_to_bronze`](../../ingestion/batch/ingest_task.py), which runs an API connector and lands the resulting envelopes — keeping DAGs thin and unit-testable.

```mermaid
flowchart LR
    TRIGGER["Manual Airflow trigger"] --> TASK["PythonOperator"]
    TASK --> CONN["ApiConnector.ingest()"]
    CONN --> ENV["Bronze envelopes"]
    ENV --> WRITE["LandingZoneWriter -> MinIO Bronze"]
```

## Data Flow

```
External API → connector (staging in memory) → Bronze envelopes → MinIO bronze bucket
```

## Incremental Loads

| Source | Increment |
| --- | --- |
| FIRMS | Per-region/AOI successful watermark; 2-day overlap |
| POWER | Per-AOI successful watermark; 7-day overlap |
| OpenAQ | Per-AOI successful watermark; 3-day overlap |
| TROPOMI | Per-AOI/product successful watermark; 7-day overlap |
| MODIS AOD | Per-AOI successful watermark; 7-day overlap |
| Sentinel-2 | Per-unit successful watermark; 14-day overlap |
| GFW 4Wings | Per-AOI/dataset successful watermark; 7-day overlap |

The first run keeps the entrypoint's existing bounded lookback. Subsequent
runs start from the last successful requested end date with the source overlap.
Failures and explicitly capped coverage do not advance a watermark. An
operator may pass `start` and/or `end` ISO dates in the manual DAG-run
configuration for a targeted backfill.

## Cross References

- [04-api-ingestion.md](04-api-ingestion.md) · [10-error-handling.md](10-error-handling.md) · [12-latency.md](12-latency.md)
