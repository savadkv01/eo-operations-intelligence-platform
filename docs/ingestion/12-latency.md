# 12 - Latency Strategy

> **Phase 8 - Data Ingestion** · Document 12 of 17

## Purpose

Define ingestion latency targets and the trade-offs between latency, cost, and complexity.

## Targets

| Path | Target | Driver |
| --- | --- | --- |
| FIRMS event processing | Event-driven producer/consumer path | Demonstration latency; source publication may lag by hours |
| Batch API (FIRMS) | Source-dependent | FIRMS NRT publication cadence |
| Batch weather (POWER) | daily | daily product |

## How Targets Are Met

- Low `linger_ms` (50 ms) + gzip balances batching vs latency on the producer.
- Separate raw writer commits quickly; validation runs in parallel.
- Bronze write batches sized to keep p95 within target without tiny-file blowup.

## Trade-offs

| Lower latency | Higher latency |
| --- | --- |
| smaller batches, more requests | larger batches, fewer requests |
| more CPU/network | cheaper, simpler |
| better for alerts | fine for archives |

On a 16 GB laptop, FIRMS events use bounded Kafka messages while imagery and environmental sources use larger, cheaper batch pulls.

## Cross References

- [11-observability.md](11-observability.md) · [13-scalability.md](13-scalability.md) · [15-trade-offs.md](15-trade-offs.md)
