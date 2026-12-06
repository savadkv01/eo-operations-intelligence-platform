# Topic Architecture

The FIRMS streaming topics are defined in
[config/settings.py](../config/settings.py) (`KafkaSettings`) and created
idempotently by `python -m ingestion.scripts.create_topics`.

| Topic | Partitions | Key | Purpose |
| --- | ---: | --- | --- |
| `eo.fire.detections.raw` | 3 | latitude/longitude/acquisition identity | Raw FIRMS detections from live pull or Bronze replay |
| `eo.fire.detections.cleaned` | 3 | latitude/longitude/acquisition identity | Schema-validated detections consumed by Spark |
| `eo.fire.detections.dlq` | 1 | latitude | Rejected detections with reasons |

## Partitioning and ordering

- The deterministic detection key co-locates repeated observations at a
  coordinate and acquisition time; it does not claim global event ordering.
- The raw and cleaned topics use three partitions to bound laptop-sized
  consumer parallelism. The low-volume DLQ is single-partition for simple
  inspection.
- Kafka keys affect partition placement, not Spark window correctness.
  Aggregation uses the original FIRMS acquisition event time.

The existing Kafka factories and topic-admin helper remain shared platform
utilities. The FIRMS DAG only consumes the three topics listed above.

Narrative: [docs/ingestion/02-streaming-design.md](../../docs/ingestion/02-streaming-design.md) ·
scaling: [docs/ingestion/13-scalability.md](../../docs/ingestion/13-scalability.md).
