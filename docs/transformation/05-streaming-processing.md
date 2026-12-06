# 05 — FIRMS Streaming Transformation Design

> **Phase 9 — Data Transformation** · Document 05 of 19

## Purpose and latency

The streaming transformation consumes validated NASA FIRMS active-fire
detections and demonstrates AOI attribution plus event-time aggregation. FIRMS
near-real-time availability is delayed by hours and arrives in satellite-pass
bursts; the system does not promise sub-minute fire alerts. Batch Gold remains
the authoritative reporting path.

Implementation: [`transformation/streaming/spark_streaming.py`](../../transformation/streaming/spark_streaming.py).

## Flow and output grain

```mermaid
flowchart LR
    K["Kafka: eo.fire.detections.cleaned"] --> P["Parse FIRMS event time / coordinates / FRP"]
    P --> AOI["Attribute with shared AOI reference"]
    AOI --> WM["6h event-time watermark"]
    WM --> W["1h tumbling window × aoi_key"]
    W --> A["detections, mean_frp, max_frp"]
    A --> S["Silver: stream_fire_aoi_1h"]
    S -. "daily count check" .-> G["Gold: kpi_wildfire_aoi_daily"]
```

Silver rows contain `window_start`, `window_end`, `aoi_key`, `detections`,
`mean_frp`, and `max_frp`. Attribution uses the shared
`transformation/seeds/aoi_reference.geojson`: each detection is assigned to
one reporting AOI plus any containing event overlays, matching the Gold
attribution convention.

## Window and watermark policy

| Parameter | Value | Rationale |
| --- | --- | --- |
| Window | 1 hour, tumbling | Non-overlapping AOI counts can be summed to day grain |
| Watermark | 6 hours | Bounds state while allowing for hour-scale source delay |
| Output | Append | Finalized windows emit after watermark passes window end |
| Checkpoint | `$SPARK_CHECKPOINT_DIR/stream_fire_aoi_1h` | Offset and state recovery |

Watermark time is computed as `max(event_time) - 6 hours`, not current wall
clock time. Events later than the watermark do not enter streaming output;
they remain available in Bronze for batch recovery. Historical replay retains
the original acquisition timestamps and is sorted deterministically; it does
not make old observations appear current.

## Reconciliation and interpretation

The manual `platform_streaming_pipeline` DAG aggregates hourly detections to
AOI/day and compares them with `gold/kpi_wildfire_aoi_daily`. A key is within
tolerance when its absolute difference is at most
`max(5 detections, 25% of the Gold count)`. The check fails if there are no
overlapping AOI/day keys or any key exceeds tolerance.

Differences are expected: FIRMS publication delay and late arrivals affect
which windows close; Gold excludes persistent heat sources from `detections`,
while the streaming approximation counts validated detections; event overlays
can include a point under more than one AOI. This comparison is an operational
sanity check, not parity certification. Gold is authoritative.

## Trade-offs

- Spark Structured Streaming is retained instead of introducing a second
  streaming engine; this shares the local Kafka/Spark/MinIO stack.
- Hourly tumbling windows are selected over overlapping sub-minute windows
  because FIRMS observations are not published at sub-minute cadence.
- Replay from Bronze makes demonstrations reproducible but does not reduce
  source latency.

See [ingestion streaming design](../ingestion/02-streaming-design.md) and
[windowing strategy](../../transformation/streaming/windowing-strategy.md).
