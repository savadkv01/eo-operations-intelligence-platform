# Design — FIRMS Structured Streaming

> Code: [spark_streaming.py](spark_streaming.py) · Operator specification:
> [docs/transformation/05-streaming-processing.md](../../docs/transformation/05-streaming-processing.md)

## Pipeline

`eo.fire.detections.cleaned` → parse FIRMS acquisition event time and numeric
fields → attribute the point to the shared AOI reference (one reporting AOI
plus any event overlays) → six-hour watermark → one-hour tumbling window per
AOI → append Parquet at `s3://silver/stream_fire_aoi_1h/`.

Each row contains `window_start`, `window_end`, `aoi_key`, `detections`,
`mean_frp`, and `max_frp`. FRP aggregates ignore null values; detections with no
FRP still contribute to `detections`.

## Event-time contract

- `_event_ts` is derived from FIRMS acquisition date/time and survives Bronze
  replay unchanged. Ingestion time never replaces it.
- The six-hour watermark bounds state and delays append output until a window
  is complete. Events later than the watermark remain in Bronze for batch
  recovery but do not alter streaming windows.
- FIRMS NRT availability is typically delayed by hours and arrives in bursts.
  The flow demonstrates event-time processing, not sub-minute alerting.

## Reconciliation

The manual `platform_streaming_pipeline` DAG sums hourly detections to AOI/day
and compares them with Gold `kpi_wildfire_aoi_daily`. A key passes when the
absolute difference is no more than `max(5 detections, 25% of Gold detections)`.
This is a sanity check, not an assertion of equivalence: source publication
latency, Gold's persistent-heat filtering, and event-overlay attribution can
explain differences. Gold remains authoritative.

PySpark is imported in the runtime entrypoint only. AOI geometry is loaded from
the shared `transformation/seeds/aoi_reference.geojson` through the existing
reference loader.
