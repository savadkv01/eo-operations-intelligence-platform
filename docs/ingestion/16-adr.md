# 16 - Architecture Decision Records (Ingestion)

> **Phase 8 - Data Ingestion** · Document 16 of 17

Format: Context · Decision · Consequences. Status: Accepted unless noted.

## ADR-08-01: Kafka for Streaming Ingestion

- **Context:** Need replayable, partitioned, low-latency intake for telemetry/events.
- **Decision:** Use Apache Kafka (single-broker KRaft) as the streaming backbone.
- **Consequences:** + replay, parallelism, DLQ, ecosystem; − heavier than a simple queue (mitigated by single-node sizing).

## ADR-08-02: Airflow for Batch Ingestion

- **Context:** Scheduled, retryable pulls from external APIs/files.
- **Decision:** Use Airflow (standalone LocalExecutor) with thin DAGs calling a shared ingest task.
- **Consequences:** + mature scheduling/retries, reuse Phase 7 infra; − memory footprint (mitigated by standalone mode).

## ADR-08-03: Synthetic Telemetry Is Required

- **Context:** Real public telemetry is sparse, unlabelled, rate-limited.
- **Decision:** Build seeded generators (telemetry/orbit/weather) with injectable, labelled anomalies.
- **Consequences:** + volume, reproducibility, ML labels, offline demos; − synthetic ≠ real distribution (documented; real feeds supplement).

## ADR-08-04: MinIO as the Landing Zone

- **Context:** Need S3-compatible, local, open object storage for Bronze.
- **Decision:** Land Bronze as NDJSON under `s3://bronze/<source>/ingest_date=.../`.
- **Consequences:** + S3 API parity, cheap, Hive-style partitions; − object store (not a DB) — querying needs Spark/DuckDB downstream.

## ADR-08-05: Hybrid (Streaming + Batch) Ingestion Model

- **Context:** Sources differ in cadence and volume.
- **Decision:** Route each source to streaming or batch; both converge on Bronze.
- **Consequences:** + right tool per source, single source of truth; − two code paths to maintain.

## ADR-08-06: At-Least-Once + Checksum Dedup

- **Context:** Must not lose data; must avoid duplicates.
- **Decision:** Manual offset commit after durable write; idempotent producers; `_checksum` dedup.
- **Consequences:** + no loss, effectively-once at Bronze; − possible transient duplicates before dedup.

## ADR-08-07: Lightweight In-code Schema Registry

- **Context:** Avoid running a registry service on a laptop.
- **Decision:** Declarative `Schema`/`FieldSpec` in code; schema-on-read at Bronze.
- **Consequences:** + simple, testable; − less central governance than a managed registry (acceptable for MVP).

## Cross References

- [15-trade-offs.md](15-trade-offs.md) · [architecture/14-adr.md](../../architecture/14-adr.md)

## ADR-08-08: Area-based GFW 4Wings Reports for Maritime Activity

Status: Accepted (2026-11-15). Context: the original GFW connector searched vessel identities by name (`query="Maria"`), so maritime KPIs described 20 arbitrary vessels worldwide, not Gulf or Indian traffic (SG-05). Decision: add a `GFW_4WINGS` source that posts each maritime AOI polygon to the 4Wings report API with **server-side spatial aggregation**, daily, grouped by flag, for apparent fishing effort, AIS vessel presence, and Sentinel-1 SAR detections. The grain is AOI × day × flag. The same free, non-commercial GFW token is reused, and the identity product stays as a labelled demonstrator. Alt A: grid-cell reports — rejected (≈ 180k rows per 30 days for the Gulf alone; exceeds the laptop budget for no Gold benefit). Alt B: AIS track/position downloads — rejected (not offered by the free API for arbitrary vessels; far larger volume). Alt C: other free AIS feeds (MarineCadastre, Danish Maritime Authority, AISHub) — rejected (national coverage only, or require contributing a receiver). Trade-offs: no cell-level map; GFW publication latency (fishing ~96 h, SAR ~5 days) means recent days are `not_published`; Cloudflare in front of GFW requires an explicit `User-Agent`; data use is restricted to non-commercial purposes.
## ADR-08-09: FIRMS Fire-Detection Streaming

Status: Accepted (2026-12-05).

- **Context:** The simulated telemetry stream does not support the EO platform's
  fire-monitoring use case. FIRMS is already an open batch source and supports
  AOI-level reconciliation with `kpi_wildfire_aoi_daily`.
- **Decision:** Route streaming ingestion to FIRMS detections using
  `eo.fire.detections.raw`, `.cleaned`, and `.dlq`. Support both live connector
  pulls and deterministic replay from recent Bronze FIRMS records. Retain the
  original acquisition event timestamp, validate using the fire schema, and
  produce one-hour AOI-keyed windows with a six-hour watermark.
- **Supersession:** This decision replaces the simulated telemetry streaming
  route from ADR-08-03; it does not change any separate simulation artifacts.
- **Alternatives considered:** OpenAQ was rejected because of sparse regional
  coverage and weaker alignment to the MVP; GFW 4Wings was rejected because
  daily publication is not a streaming fit; dropping streaming was rejected
  because it removes the documented batch/stream hybrid demonstration.
- **Trade-offs and limitation:** FIRMS near-real-time availability is delayed
  by hours and arrives in satellite-pass bursts. The pipeline demonstrates
  event-driven ingestion, validation/DLQ, replay, and event-time processing;
  it is not a sub-minute alerting service. Reconciliation permits
  `max(5 detections, 25% of Gold detections)` per AOI/day because late
  observations, persistent-heat filtering, and event-overlay attribution can
  differ between the stream approximation and authoritative batch Gold.
