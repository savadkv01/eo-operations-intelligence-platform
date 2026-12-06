# Kafka Design (FIRMS Streaming)

Full narrative: [docs/ingestion/02-streaming-design.md](../../docs/ingestion/02-streaming-design.md).

## Code

- Kafka factories: [common/kafka_io.py](../common/kafka_io.py)
- FIRMS topics: [config/settings.py](../config/settings.py)
- Topic creation: [scripts/create_topics.py](../scripts/create_topics.py)
- Producer/replay: [producers/api_bridge_producer.py](producers/api_bridge_producer.py)

## Decisions

- Single-broker KRaft and replication factor 1 keep the local stack laptop-sized.
- The producer uses the shared Kafka factory (`acks=all`, retries, gzip, and
  bounded linger); keys are stable per detection and acquisition identity.
- The Bronze writer commits only after its object write. Validation commits
  after a valid record reaches `cleaned` or an invalid record reaches the DLQ.
- Three fire topics separate raw, validated, and rejected records.
- Kafka message ordering is not the event-time contract. `_event_ts` from FIRMS
  acquisition time drives downstream windows; replay retains it.

See [topic-architecture.md](topic-architecture.md) and
[producer-consumer-design.md](producer-consumer-design.md).
