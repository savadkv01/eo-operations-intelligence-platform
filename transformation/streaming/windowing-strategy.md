# FIRMS Windowing Strategy

> Specification: [docs/transformation/05-streaming-processing.md](../../docs/transformation/05-streaming-processing.md)

| Parameter | Value | Rationale |
| --- | --- | --- |
| Window | 1 hour, tumbling | Non-overlapping AOI counts and FRP statistics reconcile to daily batch grain |
| Watermark | 6 hours | Bounds state while allowing for hour-scale FIRMS publication delays |
| Output | Append | Emit a completed window once the watermark passes its end |
| Checkpoint | `SPARK_CHECKPOINT_DIR/stream_fire_aoi_1h` | Recover offsets and bounded aggregation state |

Watermark is based on the maximum observed FIRMS acquisition event time, not the
wall clock. Events beyond the watermark are excluded from streaming state but
remain in Bronze for batch reprocessing. Replay sorts detections by their
original event time; it does not retimestamp old observations to make windows
appear fresher.

Gold `kpi_wildfire_aoi_daily` remains the authoritative daily result.
