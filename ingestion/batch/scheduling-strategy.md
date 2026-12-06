# Scheduling and On-Demand Backfill

All data-processing DAGs are manual-trigger only (`schedule=None`, `catchup=False`):

| Track | DAGs | Run behavior |
| --- | --- | --- |
| Batch ingestion | FIRMS, OpenAQ, NASA POWER, TROPOMI, MODIS AOD, Sentinel-2 | Resolve one inclusive date window per source/AOI/product |
| Batch processing | `platform_batch_pipeline`, `transformation_medallion_batch` | Process the Bronze state available at trigger time |
| Streaming | `platform_streaming_pipeline` | Replay FIRMS Bronze ingest-date partitions |
| Feature store | `feature_store_materialization` | Run readiness-gated incremental materialization |

## Watermark policy

`metadata.pipeline_watermark` stores the last successfully completed requested
window for each `(pipeline_name, unit_name)`. A failed request does not advance
its watermark. The next run starts within a source-specific overlap of the last
successful window end, then advances the watermark only after landing/replay
succeeds. Bronze remains append-only; downstream Silver deduplication handles
overlapping records.

Successful requests marked `coverage=capped` also leave the watermark unchanged;
operators can increase the bounded request budget or run a smaller explicit
date range before advancing past incomplete coverage.

| Source | Late-arrival overlap |
| --- | ---: |
| FIRMS | 2 days |
| NASA POWER | 7 days |
| OpenAQ | 3 days |
| TROPOMI | 7 days |
| MODIS AOD | 7 days |
| Sentinel-2 scenes and indices | 14 days |
| GFW 4Wings | 7 days |
| FIRMS streaming replay | 3 days |

The first successful run preserves that entrypoint's existing recent-window
default (for example, 14 days in the full batch driver); it does not attempt an
unbounded historical load. Date-based APIs are backfilled at UTC date
granularity, not exact timestamp precision. The streaming replay selects
Bronze `ingest_date` partitions and preserves each detection's event timestamp.

Manual DAG runs accept optional `start` and `end` ISO dates in `dag_run.conf` to
request an explicit range. A successful historical run does not move a newer
watermark backwards.

The watermark table is declared in
[`02-pipeline-run-logging.sql`](../../infrastructure/configs/postgres/init/02-pipeline-run-logging.sql).
`infrastructure/scripts/start-platform.sh` applies the idempotent DDL on every
startup; apply the same SQL to an existing database if services are launched
without that script.

Retry defaults: [dags/_defaults.py](dags/_defaults.py) · batch design:
[docs/ingestion/03-batch-design.md](../../docs/ingestion/03-batch-design.md).
