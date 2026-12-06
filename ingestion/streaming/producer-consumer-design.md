# Producer / Consumer Design — FIRMS

## Producers

| Mode | Source → Topic | Behavior |
| --- | --- | --- |
| Live | FIRMS API → `eo.fire.detections.raw` | Poll the existing FIRMS connector; acquisition time remains the event timestamp |
| Replay | recent Bronze FIRMS → `eo.fire.detections.raw` | Stable object/line ordering and original `_event_ts`; no wall-clock timestamp substitution |

Run either mode with `python -m ingestion.streaming.producers.api_bridge_producer
--source firms --mode live|replay`. Replay defaults to the two most recent
Bronze `ingest_date` partitions; `--replay-days` controls the lookback.
FIRMS is published in satellite-pass bursts and its near-real-time availability
is typically delayed by hours.

## Consumers

| Consumer | Role |
| --- | --- |
| `raw_ingest_consumer` | `eo.fire.detections.raw` → FIRMS Bronze NDJSON |
| `validation_consumer` | FIRMS fire schema → `eo.fire.detections.cleaned` or `eo.fire.detections.dlq` |

## Delivery and replay

- Kafka auto-commit is disabled. The Bronze writer commits offsets after its
  durable object write; validation commits after clean/DLQ routing.
- Replay republishes source payloads in deterministic event-time order and
  preserves Bronze `_event_ts` (or acquisition date/time when absent).
- Validation covers coordinate ranges, acquisition date/time, confidence
  representation, and non-negative FRP. Invalid records go to the DLQ with
  reasons; generic Kafka, MinIO, logging, and quarantine helpers are shared.

Narrative: [docs/ingestion/02-streaming-design.md](../../docs/ingestion/02-streaming-design.md).
