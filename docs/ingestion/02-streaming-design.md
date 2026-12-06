# 02 — Streaming Ingestion Design (FIRMS)

> **Phase 8 — Data Ingestion** · Document 02 of 17

## Purpose and operating limitation

The streaming demonstration uses NASA FIRMS active-fire detections, not
simulated satellite telemetry. FIRMS near-real-time availability is delayed by
hours and observations arrive in satellite-pass bursts. The path demonstrates
Kafka ingestion, schema validation/DLQ, deterministic Bronze replay, and
event-time processing; it is not a sub-minute fire-alert service.

Implementation: [`ingestion/streaming/`](../../ingestion/streaming/),
[`ingestion/common/kafka_io.py`](../../ingestion/common/kafka_io.py), and the
existing [`FirmsConnector`](../../ingestion/api/nasa_firms.py). The connector
and batch ingestion remain unchanged.

## 1. Topic strategy

| Topic | Purpose | Partitions | Producer | Consumer |
| --- | --- | ---: | --- | --- |
| `eo.fire.detections.raw` | Unvalidated FIRMS detections | 3 | live bridge or Bronze replay | Bronze writer; validator |
| `eo.fire.detections.cleaned` | Schema-valid detections | 3 | validation consumer | Spark Structured Streaming |
| `eo.fire.detections.dlq` | Rejected records and reasons | 1 | validation consumer | operator review/replay |

Topic definitions are centralized in
[`ingestion/config/settings.py`](../../ingestion/config/settings.py). The
existing Kafka topic-admin and Kafka/MinIO/logging helpers remain generic.

## 2. Producer and replay contract

Live mode pulls the existing FIRMS connector over a configured bounding area
and publishes records to the raw topic. Replay mode reads recent
`bronze/FIRMS/ingest_date=YYYY-MM-DD/` NDJSON objects, orders records by
original event timestamp and stable object/line tie-breakers, and republishes
the source payload. It preserves envelope `_event_ts`; if absent, acquisition
date/time supplies the same event-time field. Replay does not substitute the
current time.

```powershell
python -m ingestion.streaming.producers.api_bridge_producer --source firms --mode live
python -m ingestion.streaming.producers.api_bridge_producer --source firms --mode replay --replay-days 2
```

The live bridge uses a two-day FIRMS query by default, bounded by the existing
connector's configured record cap. Replay's selection is deterministic for
the same Bronze objects, ingest-date range, and run date.

## 3. Message and validation contract

Raw topic messages contain source FIRMS fields such as:

```json
{
  "_event_ts": "2026-06-01T10:42:00Z",
  "latitude": "25.1",
  "longitude": "55.2",
  "acq_date": "2026-06-01",
  "acq_time": "1042",
  "confidence": "nominal",
  "frp": "12.5",
  "instrument": "VIIRS"
}
```

The in-code `firms_fire` schema accepts FIRMS CSV numeric strings as well as
numeric values, checks latitude/longitude ranges, acquisition date/time,
confidence representation, and rejects negative FRP. Confidence and FRP may
be absent, matching the batch `clean_fire` behavior. Validation routes good
records unchanged to `cleaned`; invalid records carry the original record and
reasons on the DLQ. The raw writer stores an envelope in Bronze with
`_source=FIRMS` and the original `_event_ts`.

## 4. Delivery and failure handling

- Kafka auto-commit is disabled. The raw writer commits only after its Bronze
  object write; validation commits after clean or DLQ routing.
- Delivery is at-least-once. A retried Bronze replay may republish records;
  deterministic ordering and detection keys make the demo reproducible, while
  downstream batch natural keys remain the authoritative deduplication.
- Invalid source records are retained in the DLQ, not silently discarded.
- Existing generic Kafka/MinIO factories and quarantine/logging utilities are
  reused; no new infrastructure service is introduced.

## 5. End-to-end flow

```mermaid
flowchart LR
    API["FIRMS connector (hours latency)"] --> RAW["eo.fire.detections.raw"]
    BRONZE["Recent Bronze FIRMS replay<br/>original event time"] --> RAW
    RAW --> LAND["raw_ingest_consumer"] --> B["Bronze FIRMS NDJSON"]
    RAW --> VAL["validation_consumer"]
    VAL --> CLEAN["eo.fire.detections.cleaned"]
    VAL --> DLQ["eo.fire.detections.dlq"]
    CLEAN --> SPARK["AOI attribution<br/>1h event-time windows<br/>6h watermark"]
    SPARK --> SILVER["Silver stream_fire_aoi_1h"]
    SILVER -. "AOI/day check" .-> GOLD["Gold kpi_wildfire_aoi_daily"]
```

The manual `platform_streaming_pipeline` DAG starts Spark, replays recent
Bronze, runs the bounded consumers, and logs
`fire_replay_produce`, `raw_ingest_consumer`, `validation_consumer`, and
`stream_fire_aoi_1h` in `metadata.streaming_run_detail`.

## Cross references

- [Transformation streaming design](../transformation/05-streaming-processing.md)
- [Operations §9–§13](../../OPERATIONS.md)
- [Ingestion ADRs](16-adr.md)
