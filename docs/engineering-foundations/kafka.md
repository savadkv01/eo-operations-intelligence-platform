# Apache Kafka: from an appended record to a trusted event stream

**Engineering field guide | Earth observation platform | Repository baseline: Apache Kafka 3.7.0 (KRaft), `kafka-python` 2.0.2, Spark Structured Streaming Kafka source**

Suppose the streaming DAG is green, Kafka UI shows zero consumer lag, and the hourly fire aggregate is still missing detections that Gold contains. What did Kafka actually guarantee? It accepted appends to partition logs, assigned offsets, retained the records for a configured time and served them to readers that asked for an offset. It did **not** know whether a consumer had durably processed a record, whether an offset commit happened before or after a side effect, or whether a record's event time was late. Those guarantees belong to producers, consumers and sinks. Operating Kafka well means knowing exactly which component owns each guarantee.

| Reading route | Outcome |
| --- | --- |
| [Log model](#1-the-log-model) and [delivery semantics](#2-delivery-semantics-are-decided-at-commit-points) | Explain partitions, offsets, replication, consumer groups and where duplicates or losses originate. |
| [Project walkthrough](#3-follow-one-replay-through-this-project) and [design choices](#4-design-choices-used-here-and-used-elsewhere) | Trace a FIRMS replay from Bronze through three topics into Spark; evaluate the options this repository did and did not choose. |
| [Capacity](#5-capacity-and-resource-management) and [hosting](#6-hosting-kafka-beyond-the-laptop) | Size brokers, partitions, disks and consumers; select a production topology. |
| [Operations](#7-operating-the-service), [incident playbook](#8-incident-playbook) and [field exercise](#9-field-exercise-account-for-every-record-in-one-replay) | Diagnose lag, loss, duplicates and stale outputs from independent evidence. |
| [Cloud choices](#10-cloud-services-and-alternatives) and [references](#11-glossary-and-further-reading) | Decide whether to run Kafka, buy managed Kafka or use a different event system. |

**Scope:** Sections marked as production patterns are alternatives, not claims about this installation. The [operations runbook](../../OPERATIONS.md) is the source for bringing up the platform. The companion [Airflow guide](airflow.md) covers the orchestration side of the same streaming DAG. No paid service, cluster, deployment change or live source request is required to study this guide.

## 1. The log model

A **topic** is a named stream divided into **partitions**. Each partition is an append-only, ordered log; every record receives a monotonically increasing **offset** within that partition. There is no global order across partitions. A record has a key, a value, headers and a timestamp; Kafka treats key and value as opaque bytes. The **producer** chooses the partition (by default, a hash of the key; for null keys, a sticky batch-oriented spread). A **consumer** reads from an offset it chooses and records progress by **committing** an offset, which is simply the position of the *next* record to read.

```mermaid
flowchart LR
    P[Producer] -->|key hash selects partition| L0
    P --> L1
    P --> L2
    subgraph Topic["Topic eo.fire.detections.raw"]
        L0[Partition 0 offsets 0..n]
        L1[Partition 1 offsets 0..m]
        L2[Partition 2 offsets 0..k]
    end
    L0 --> G1[Group bronze-fire-raw-writer]
    L1 --> G1
    L2 --> G1
    L0 --> G2[Group firms-fire-validator]
    L1 --> G2
    L2 --> G2
    G1 --> C1[(Committed offsets in __consumer_offsets)]
    G2 --> C1
```

**Read the diagram as two independent readers of one log.** Each consumer group receives every record; within a group, each partition is assigned to at most one member at a time. Group parallelism therefore cannot exceed the partition count. A third reader, such as Spark, may not use group commits at all (see [section 3](#3-follow-one-replay-through-this-project)).

| Concept | Production meaning | Common misconception |
| --- | --- | --- |
| Segment and retention | A partition is stored as segment files. Deletion happens per closed segment after `retention.ms` or `retention.bytes`. | Retention is not a delivery guarantee: an unconsumed record is deleted on schedule. |
| Log compaction | `cleanup.policy=compact` keeps at least the latest value per key; a null value (tombstone) eventually removes the key. | Compaction is not deduplication of a time series; it is a changelog/snapshot pattern. |
| Broker, leader, follower | Each partition replica lives on a broker. Producers write to the leader; followers fetch from it. | More brokers do not improve durability unless the replication factor (RF) is above 1. |
| In-sync replicas (ISR) | Replicas sufficiently caught up with the leader. With `acks=all`, the leader acknowledges after all **current** ISR members have the record; `min.insync.replicas` sets the lower bound for accepting such writes. | `acks=all` with RF=1 is effectively leader-only durability. |
| KRaft controller quorum | A Raft quorum of controllers stores cluster metadata (topics, partitions, leaders, configs) in the `__cluster_metadata` log. | It replaces ZooKeeper; it does not store application data. |
| Consumer group coordinator | A broker that manages membership, partition assignment and committed offsets in `__consumer_offsets`. | Lag is computed by comparing end offsets with committed offsets; a group that never commits has no meaningful lag. |
| Rebalance | Reassignment of partitions when members join, leave, time out or subscriptions change. | A slow `poll` loop can look like a broker problem; exceeding `max.poll.interval.ms` removes the member. |

**Version boundary.** This repository runs Kafka 3.7.0 in KRaft mode. Kafka 4.0 (March 2025) removed ZooKeeper entirely, made the KIP-848 consumer rebalance protocol generally available, and introduced early-access share groups (KIP-932) for queue-like cooperative consumption. Tiered storage (KIP-405) moves older segments to object storage; confirm its production status and limitations for the exact release you deploy. Broker version, client library version and the Spark connector's bundled client are three separate compatibility decisions.

## 2. Delivery semantics are decided at commit points

Kafka itself offers durable, ordered appends per partition. End-to-end semantics emerge from **when** each side commits relative to its side effects.

| Pattern | Order of operations | Result after a crash between steps |
| --- | --- | --- |
| At-most-once | Commit offset, then process. | Records processed after the commit may be lost. |
| At-least-once | Process (and durably write), then commit. | Records processed before the commit are reprocessed; the sink must tolerate duplicates. |
| Exactly-once within Kafka | Idempotent producer plus transactions that atomically write outputs **and** consumer offsets; downstream readers use `isolation.level=read_committed`. | Read-process-write between Kafka topics is atomic. This does not extend to an external system automatically. |
| Effectively-once to an external sink | At-least-once delivery plus an idempotent or transactional sink keyed by business identity or by stored offsets. | Duplicates are absorbed by the sink, for example by upserts or by committing offsets in the same transaction as the data. |

**Producer-side sources of duplicates and reordering.** Retries after a lost acknowledgment can append the same record twice. With more than one in-flight request per connection, a retried batch can land after a later batch. The **idempotent producer** (producer ID plus per-partition sequence numbers) removes both within a producer session; Java clients enable it by default since Kafka 3.0. `kafka-python` 2.0.2, pinned here, does not support it; idempotent and transactional producers were added in `kafka-python` 2.2.0. The runbook documents the earlier `enable_idempotence` failure in [OPERATIONS.md](../../OPERATIONS.md).

**Offset order is not event time.** Kafka orders records by append within a partition. Satellite detections arrive in pass bursts, hours after acquisition, and replay may publish older data today. This project uses the FIRMS acquisition timestamp `_event_ts` for windows ([design note](../../ingestion/streaming/kafka-design.md)); the Kafka record timestamp is the producer's create time unless a producer sets it explicitly. Do not use the Kafka timestamp as observation time.

## 3. Follow one replay through this project

The [streaming DAG](../../pipelines/dags/streaming_pipeline_dag.py) (`platform_streaming_pipeline`, manual, `max_active_runs=1`) runs a bounded replay rather than an always-on stream:

```mermaid
sequenceDiagram
    participant AF as Airflow tasks
    participant B as MinIO Bronze FIRMS
    participant K as Kafka
    participant S as Spark query
    participant SV as MinIO Silver
    AF->>K: ensure_topics (create if absent)
    AF->>SV: clear_stale_sink, clear_checkpoint
    AF->>S: start_spark_streaming (startingOffsets=latest), wait for ready
    AF->>B: fire_replay_produce reads window
    AF->>K: send to eo.fire.detections.raw
    AF->>K: raw_ingest_consumer group bronze-fire-raw-writer
    K-->>B: NDJSON batch written, then commit
    AF->>K: validation_consumer group firms-fire-validator
    K-->>K: valid to cleaned, invalid to dlq, commit per record
    K-->>S: cleaned records, offsets kept in checkpoint
    S->>SV: 1-hour windows per AOI, 6-hour watermark
    AF->>S: stream_fire_aoi_1h waits 60 s, stops query, reconciles with Gold
```

| Hop | Code | Commit point and guarantee | What to know as an operator |
| --- | --- | --- | --- |
| Topic creation | [create_topics.py](../../ingestion/scripts/create_topics.py), [settings.py](../../ingestion/config/settings.py) | Creates `raw` and `cleaned` with 3 partitions, `dlq` with 1, RF 1. Existing topics are skipped. | It does not reconcile partition counts or topic configs for existing topics. Broker auto-creation is not disabled in Compose, so a misspelled topic name in a producer can create a new topic silently. |
| Replay producer | [api_bridge_producer.py](../../ingestion/streaming/producers/api_bridge_producer.py), [kafka_io.py](../../ingestion/common/kafka_io.py) | `acks=all`, `retries=5`, gzip, `linger_ms=50`, key = lat\|lon\|date\|time\|satellite\|instrument. `flush()` then `close()`. | Records are sorted by event time **before** sending, but spread across 3 partitions by key, so cross-partition order is not preserved. The returned count is records handed to `send()`; the futures are not inspected. A delivery failure after retries is therefore not reflected in `sent`. |
| Bronze writer | [raw_ingest_consumer.py](../../ingestion/streaming/consumers/raw_ingest_consumer.py) | Manual commit after the MinIO `put_object` for each batch: **at-least-once**. | A crash after the write and before the commit re-delivers the batch, which lands again under a new `batch_id`. Replayed records are written back into `bronze/FIRMS/ingest_date=<today>/` (see the loop below). |
| Validator | [validation_consumer.py](../../ingestion/streaming/consumers/validation_consumer.py), [quarantine.py](../../ingestion/quality/quarantine.py) | Per record: `send()` to `cleaned` or `dlq`, then `commit()`. | `send()` is asynchronous; the offset commit can complete while the output is still buffered. A crash in that window loses the record, an **at-most-once** window, despite the design note. Exact-payload repeats are detected by an in-memory checksum set and routed to the DLQ as `duplicate`, so the DLQ mixes bad data with replay duplicates. |
| Spark query | [spark_streaming.py](../../transformation/streaming/spark_streaming.py) | Offsets are tracked in the Spark checkpoint, not committed to a Kafka group. File-sink commits are recorded in `_spark_metadata`. | The DAG deletes the checkpoint and sink every run and starts at `latest`, so only records produced after the query is ready are counted. Append mode with a 6-hour watermark emits a 1-hour window only after event time passes its end plus 6 hours: the trailing hours are still in state when the task stops the query. |

**Three subtleties worth rehearsing.**

1. **The validator counts records, not this run's records.** It stops after `max_records=sent` starting from the group's committed offset. If an earlier run left unprocessed records, this run validates part of the old backlog and leaves part of its own replay for the next run, while Spark sees whatever reaches `cleaned` after it started.
2. **Replay feeds Bronze.** Replay reads `bronze/FIRMS/ingest_date=...`; the Bronze writer lands the same payloads under today's partition. The next replay window, which overlaps three days, can read both copies. Batch Silver deduplicates by natural key and the validator routes exact repeats to the DLQ, so downstream counts are protected, but Bronze storage and DLQ volume grow with each replay. On the reference stack at the time of writing, the DLQ held 6,518 records and the sampled reason was `duplicate: checksum already seen in window`. In production, write replayed traffic to a separate prefix or tag it in headers and exclude it from replay input.
3. **A stopped query can leave uncommitted files.** The task stops Spark with `pkill`. Spark readers consult `_spark_metadata` and ignore files from an uncommitted micro-batch; a DuckDB `read_parquet('.../*.parquet')` glob does not. Reconciliation should read only committed files, or the query should be stopped gracefully after `processAllAvailable()`.

**Two evidence stores.** Kafka tells you offsets, lag and retained payloads. The platform's `metadata.streaming_run` and `metadata.streaming_run_detail` tables (written by the [run logger](../../pipelines/common/run_logger.py)) record replay window, sent count, Bronze rows written, valid/invalid counts and reconciliation results per `run_id`. Neither is complete alone.

## 4. Design choices used here and used elsewhere

| Decision | This repository | Production alternatives | Trade-off |
| --- | --- | --- | --- |
| Why Kafka at all | Durable, replayable log ([ADR-001](../../architecture/14-adr.md)); RabbitMQ and database eventing were rejected. | Queue (RabbitMQ, SQS) for task distribution; a database outbox for low volume; Kafka for many independent readers and replay. | A log buys replay and fan-out at the cost of JVM memory, partition management and offset reasoning. |
| Topic layout | One topic per quality stage: `raw`, `cleaned`, `dlq`. | Per-domain topics with versioned names (`domain.entity.v1`); a DLQ per consumer; retry topics with delays. | Stage topics make lineage visible; every stage adds storage and another commit boundary. |
| Keys and partitions | Detection identity key, 3 partitions; DLQ single-partition, keyed by latitude. | Key by the entity whose per-key order matters (for example AOI or satellite pass). Size partitions for target consumer parallelism and growth. | Increasing partitions later remaps keys to partitions and breaks per-key ordering across the change. Hot keys create skewed partitions. |
| Serialization and contracts | JSON, contract enforced by shared Python validators; Spark parses with a fixed schema. | Avro or Protobuf with a schema registry (Confluent Schema Registry, Apicurio, Karapace) and compatibility rules (backward, forward, full). | JSON is readable and flexible; it allows silent drift. Spark's `from_json` yields nulls for malformed records, which this job filters out without counting. |
| Client library | `kafka-python` 2.0.2 (pure Python). | `confluent-kafka` (librdkafka) for Python; Java clients; newer `kafka-python` releases for idempotence. | Pure Python is easy to install; librdkafka is faster and implements idempotence, transactions and current protocols. |
| Delivery semantics | At-least-once to Bronze, best-effort to `cleaned`. | Await send futures or `flush()` before committing; transactions for consume-transform-produce; idempotent sinks keyed by business identity. | Waiting per record lowers throughput; batch the acknowledgment boundary instead. |
| Source of replay truth | Bronze objects, not Kafka retention. | Long Kafka retention or tiered storage as the replay source; compacted topics for current state. | Bronze replay decouples recovery from broker disk but requires preserving original event time, which this producer does. |
| Ingestion connectors | Custom producer and consumers. | Kafka Connect source/sink connectors (for example an S3 sink), with converters, single-message transforms and DLQ settings. Check connector licenses: some are source-available, not Apache-licensed. | Connect standardizes offset handling and scaling; custom code is easier to embed in Airflow tasks. |
| Stream processing | Spark Structured Streaming, bounded run. | Kafka Streams (library, Kafka-native exactly-once), Apache Flink (low latency, rich state), ksqlDB, or always-on Spark. | Spark reuses the batch stack; Flink or Kafka Streams fit sub-second, long-running stateful work. |
| Topology and security | One combined broker+controller, `PLAINTEXT`, no ACLs, Kafka not published to the host. Kafka UI published on port 8088 without authentication. | Dedicated controllers, TLS/mTLS or SASL/SCRAM/OAUTHBEARER, ACLs, quotas, private networking. | Simplicity for a laptop; Kafka UI should be bound to localhost or authenticated on any shared network because it can browse and administer topics. |
| UI and tooling | `provectuslabs/kafka-ui:latest`, unpinned. | Pinned image of a maintained UI (for example the kafbat Kafka UI continuation, AKHQ), `kcat`, the bundled CLI tools. | An unpinned UI changes on every pull; pin it like the broker. |

**Configuration drift to notice.** [server.properties](../../infrastructure/configs/kafka/server.properties) documents `log.retention.hours=72`, but the file is **not mounted**; the broker is configured only by `KAFKA_*` environment variables in [docker-compose.ingestion.yml](../../infrastructure/docker/docker-compose.ingestion.yml). The effective retention is the broker default (168 hours) unless a topic overrides it. Check effective values with `kafka-configs.sh --describe --all`, as in [section 9](#9-field-exercise-account-for-every-record-in-one-replay).

## 5. Capacity and resource management

| Effective project setting | Value | What it controls |
| --- | --- | --- |
| Broker topology | One process with `broker,controller` roles, node ID 1 | No replica to fail over to; a restart makes all partitions unavailable until it returns. |
| Container memory / CPU | `mem_limit: 1g`, `mem_reservation: 512m`, `cpus: 1.0` | Cgroup ceiling for JVM heap, off-heap buffers, metaspace **and** page cache. |
| JVM heap | `-Xms256m -Xmx512m` | Broker heap. Kafka deliberately keeps data in the OS page cache rather than the heap. |
| Partitions / replication | `num.partitions=3`; internal topics RF 1, ISR 1 | Default partitions for auto-created topics; offsets and transaction state are single-copy. |
| Storage | Named volume `kafka-data` at `/var/lib/kafka/data` | Survives container recreation; it is not a backup. Effective retention is 168 hours. |
| Kafka UI | 256 MiB limit, 0.25 CPU | A JVM application with little headroom; check for OOM restarts if it becomes unavailable. |

**How Kafka uses resources.** Writes are sequential appends to the page cache; the OS flushes to disk. Durability in a cluster comes primarily from replication, not from `fsync` per message. Caught-up consumers read from page cache, often via zero-copy transfer for unencrypted traffic; TLS disables zero-copy and costs CPU. Lagging consumers that read old segments cause disk reads and evict the cache used by real-time readers. Heap is usually modest (often single-digit GB even on large brokers); the remaining RAM serves as page cache. Each partition replica costs open file handles, memory and controller metadata, so partition count is a cluster-wide resource.

**Production sizing method (example numbers are assumptions):**

- **Throughput.** Peak ingress 2,000 records/s x 1 KB = about 2 MB/s. With RF 3, the cluster writes about 6 MB/s to disk and moves about 4 MB/s over the network for replication. Three consumer groups add about 6 MB/s of egress. Size NICs and disks for the peak plus catch-up after an outage, not for the average.
- **Storage.** 2 MB/s x 604,800 s (7 days) is about 1.2 TB per copy and about 3.6 TB with RF 3. Add headroom for segment granularity, compression variance and reassignments (commonly 30 to 50 percent). Tiered storage changes the local-disk term, not the throughput term.
- **Partitions.** Measure per-partition throughput of the slowest consumer, for example 1 MB/s for a Python validator. Required partitions are at least peak MB/s divided by that rate, rounded up for growth and key skew. Partitions can be added but not removed, and adding them changes key placement.
- **Consumers.** Consumers per group should not exceed partitions. Keep processing time per poll batch below `max.poll.interval.ms`; reduce `max.poll.records` (200 here) before raising timeouts.
- **Laptop budget.** On the 16 GB host, Kafka's 1 GiB competes with Spark, Airflow, MinIO and PostgreSQL. Raising heap reduces page cache inside the same cgroup limit; for this workload, more heap is rarely the fix.

**Quotas and isolation.** In shared clusters, use client quotas (produce/fetch bytes per second, request percentage) so one backfill cannot starve real-time consumers. Isolate replay or backfill traffic with separate topics or consumer groups, and throttle replica reassignment traffic.

## 6. Hosting Kafka beyond the laptop

| Option | Select it when | Cost or failure mode you accept |
| --- | --- | --- |
| Self-managed on VMs or bare metal | Predictable load, a team with JVM/Linux/storage expertise, strict data residency. | You own rolling upgrades, disk failures, rebalancing (for example with Cruise Control), certificates, monitoring and capacity planning. |
| Kubernetes with an operator (for example Strimzi) | A platform team already runs Kubernetes and wants declarative topics, users and rolling updates. | Stateful workloads need dedicated nodes, persistent volumes, anti-affinity and rack awareness. Pod rescheduling moves storage only if volumes allow it. |
| Vendor platform (for example Confluent Platform) | Need for supported Connect, schema registry, RBAC and tooling on infrastructure you control. | License cost and coupling to vendor components. |
| Managed Kafka (cloud) | Operating brokers costs more than the service premium; workloads fit service limits. | Partition, throughput and configuration limits; cross-zone and egress charges; topic design and client correctness remain yours. |
| Kafka-compatible engines | Lower latency or simpler operations matter more than exact Apache Kafka behavior. | Protocol compatibility is not feature parity. Test transactions, compaction, quotas, admin APIs and the Spark/Flink connectors you depend on. |

**Reference production design (not installed here).** Three or more brokers spread across failure domains with `broker.rack` set; three (or five) dedicated KRaft controllers. Durable topics use RF 3, `min.insync.replicas=2`, producer `acks=all` with idempotence, and `unclean.leader.election.enable=false`. Disable broker auto-creation; manage topics as code (Terraform provider, operator CRDs or a reviewed script that reconciles configs). Use separate listeners for internal replication, controllers and clients; TLS everywhere, authentication and least-privilege ACLs per service principal. Deploy a schema registry with compatibility enforcement. Ship JMX metrics to Prometheus (for example via the JMX exporter) and alert on the signals in [section 7](#7-operating-the-service).

**Production acceptance checklist:**

| Before launch | Evidence required |
| --- | --- |
| Durability | Kill a broker during load: producers with `acks=all` continue, no acknowledged record is lost, under-replicated partitions recover. Verify `min.insync.replicas` rejects writes when too few replicas remain. |
| Upgrades | Rolling restart with one broker at a time, controlled leadership movement and client compatibility tested. Confirm metadata version/feature upgrade steps for the target release. |
| Contracts | Every topic has an owner, schema, compatibility mode, retention, key definition and DLQ policy. Consumers are tested against schema evolution. |
| Recovery | Define RPO/RTO. Decide whether recovery is from replicas, a second cluster (MirrorMaker 2 or vendor replication) or a replay from the lake. Note that mirrored offsets need translation for consumer failover. |
| Security | Encrypted and authenticated listeners, ACLs reviewed, administrative UIs behind SSO, secrets outside images. |

## 7. Operating the service

| Signal | How to measure | Owner response |
| --- | --- | --- |
| Cluster health | Active controller count (exactly one), offline partitions (zero), under-replicated and under-min-ISR partitions, ISR shrink/expand rate. | Platform: identify the broker, disk or network fault; do not enable unclean leader election to clear an alert. |
| Request performance | Produce/fetch request latency percentiles, request queue time, network and I/O thread idle ratio. | Platform: distinguish saturated disks, CPU (TLS, compression) and too many small requests (tune batching). |
| Storage | Disk usage per broker and log directory, growth rate versus retention, partition size skew. | Platform: rebalance partitions, adjust retention or add capacity before disks fill; a full disk takes the broker offline. |
| Consumer lag | Records behind and **time** behind per group and partition (end offset versus committed offset, translated using record timestamps). | Service owner: separate slow processing, stuck partitions (one partition with growing lag) and rebalance storms. |
| Data quality | DLQ rate by reason, schema parse failures, duplicate rate, event-time skew (now minus `_event_ts`). | Data owner: a rising DLQ is a contract change or source issue, not a broker incident. |
| Delivery | Expected versus delivered records per window, reconciliation against the batch path, freshness of the newest accepted observation. | Product owner: alert on delivery and freshness, not on transient lag spikes. |

In this project, lag for `bronze-fire-raw-writer` and `firms-fire-validator` is visible in Kafka UI. Spark's Kafka source does not commit group offsets by default, so its progress lives in the checkpoint and the query's progress events, not in group lag. Avoid partition or offset values as metric labels in high-volume clusters; aggregate by topic and group.

## 8. Incident playbook

| Symptom | First discriminating check | Next action / recovery evidence |
| --- | --- | --- |
| Client cannot connect, `NoBrokersAvailable` | Where is the client running? Kafka advertises only `kafka:9092` and has no host port. | Run clients on the platform network as in the [runbook](../../OPERATIONS.md). In production, check advertised listeners: a client connects to the bootstrap address, then to the advertised address returned in metadata. |
| `ModuleNotFoundError: kafka.vendor.six.moves` in Airflow | Python 3.12 in the Airflow image versus vendored `six` in `kafka-python` 2.0.2. | Confirm the [shim](../../pipelines/common/kafka_py312_shim.py) import precedes any `kafka` import, or upgrade the client after testing. |
| Lag grows on one partition only | Partition skew (hot key) or a poison record repeatedly failing. | Inspect the record at the committed offset. Route it to the DLQ with reasons; do not skip offsets manually without recording what was skipped. |
| Frequent rebalances | Member logs for poll-interval or session timeouts; deployment churn. | Reduce per-poll work, shorten processing, use static membership or the newer rebalance protocol where supported. |
| Records missing between `cleaned` and Spark output | Was the Spark query ready before replay? Were records late relative to the watermark? Was the query stopped before trailing windows were emitted? | Compare cleaned end offsets with the query's processed offsets; compare event-time distribution with window ends. Reconcile on committed sink files only. |
| `sent` exceeds Bronze rows written or valid + invalid | Producer delivery failures, a backlog from a prior run, or validator commits ahead of buffered sends. | Compare per-partition end offsets before and after the run with `metadata.streaming_run_detail`. Fix the commit ordering before replaying. |
| DLQ volume spikes | Group DLQ messages by `reasons`. | `duplicate` after replay is expected with the write-back loop; schema or range reasons point to a source change. |
| Disk full or broker offline | Disk usage and retention configuration; was a topic created with unexpected retention or a backlog replayed? | Free space by lowering retention on non-critical topics; add disk. Never delete segment files by hand on a running broker. |
| Need to reprocess from an offset | Is the target group inactive? | Stop consumers, then `kafka-consumer-groups.sh --reset-offsets ... --dry-run`, review, then `--execute`. Downstream sinks must tolerate the replay. |

## 9. Field exercise: account for every record in one replay

These checks are read-only and use an **existing** streaming run. Use the working directory, environment and PowerShell `@ALL` Compose file list from the [operations runbook](../../OPERATIONS.md). The console consumer below may register a temporary consumer group, but it does not change application groups or data. `kafka-consumer-groups.sh` prints "has no active members" to stderr for the bounded groups; Windows PowerShell may display it as an error even though the lag table follows. Offline, study the contracts with [test_firms_streaming.py](../../ingestion/tests/test_firms_streaming.py).

```powershell
$K = "/opt/kafka/bin"
# 1. Topic layout, leaders and ISR
docker compose @ALL exec -T kafka $K/kafka-topics.sh --bootstrap-server localhost:9092 --describe --topic eo.fire.detections.raw
# 2. Effective retention (compare with infrastructure/configs/kafka/server.properties)
docker compose @ALL exec -T kafka $K/kafka-configs.sh --bootstrap-server localhost:9092 --entity-type topics --entity-name eo.fire.detections.raw --describe --all | Select-String "retention"
# 3. End offsets per partition for each topic
foreach ($t in "eo.fire.detections.raw","eo.fire.detections.cleaned","eo.fire.detections.dlq") {
  docker compose @ALL exec -T kafka $K/kafka-get-offsets.sh --bootstrap-server localhost:9092 --topic $t
}
# 4. Committed offsets and lag per application group
foreach ($g in "bronze-fire-raw-writer","firms-fire-validator") {
  docker compose @ALL exec -T kafka $K/kafka-consumer-groups.sh --bootstrap-server localhost:9092 --describe --group $g
}
# 5. Sample DLQ reasons with partition, offset and key
docker compose @ALL exec -T kafka $K/kafka-console-consumer.sh --bootstrap-server localhost:9092 --topic eo.fire.detections.dlq --from-beginning --max-messages 5 --property print.partition=true --property print.offset=true --property print.key=true
```

1. **Establish identity.** Find the streaming `run_id` in Airflow and query the platform database:

   ```sql
   SELECT unit_name, status, rows, details
   FROM metadata.streaming_run_detail WHERE run_id = '<run_id>'
   ORDER BY started_at;
   ```

2. **Balance the books.** For the run: `sent` (from `fire_replay_produce`) should equal Bronze rows written (`raw_ingest_consumer`) and valid + invalid (`validation_consumer`). Topic end offsets are cumulative across runs, so compare **differences** between runs, not totals. Any gap points to a hop in [section 3](#3-follow-one-replay-through-this-project).
3. **Explain the stream output.** Compare `stream_fire_aoi_1h` rows and the reconciliation report with the replay window. Attribute differences to late records, the trailing watermark, records produced before the query was ready, or duplicates.
4. **Make the operational decision.** Report: run identity; records sent versus landed versus validated; DLQ reasons; whether consumer groups are drained; whether Spark output is complete for the replay window; the smallest safe recovery action. "Lag is zero" is not a substitute for these items.

**Tabletop extension:** Assume the validator crashed after committing offsets for 50 records whose `cleaned` sends were still buffered. Which evidence would reveal the loss (hint: `cleaned` end-offset delta versus `valid` count, and Spark versus Gold)? What change prevents it: `producer.flush()` or awaiting futures before `commit()`, or a transactional producer that commits offsets atomically with outputs? Which of these requires a client upgrade?

## 10. Cloud services and alternatives

Start with the requirement: **must existing Kafka clients and connectors run unchanged, or is the need durable event delivery?** These are production comparisons, not recommendations to move this open-source laptop project to the cloud.

| Choice | Good fit | What remains difficult |
| --- | --- | --- |
| [Amazon MSK](https://aws.amazon.com/msk/) (provisioned, serverless) | Apache Kafka on AWS with IAM integration, MSK Connect and AWS networking. | Broker sizing and partition limits (provisioned), throughput and partition quotas (serverless), cross-AZ data transfer cost, upgrade windows. |
| [Confluent Cloud](https://www.confluent.io/confluent-cloud/) | Fully managed Kafka plus schema registry, managed connectors, stream processing and governance across clouds. | Usage-based cost at scale, private networking setup, vendor-specific features. |
| [Google Cloud Managed Service for Apache Kafka](https://cloud.google.com/products/managed-service-for-apache-kafka) | Apache Kafka for teams on Google Cloud. | Compare feature availability, Connect support and quotas for your region and version. |
| [Azure Event Hubs Kafka endpoint](https://learn.microsoft.com/en-us/azure/event-hubs/azure-event-hubs-kafka-overview) | Kafka clients writing to an Azure-native event service. | It is Kafka-protocol compatible, not Apache Kafka: verify transactions, compaction, admin operations and client configurations used. |
| Amazon Kinesis Data Streams / Google Pub/Sub | Cloud-native streaming without Kafka clients. | Different APIs and semantics (shards and per-shard limits; acknowledgments instead of offsets). A rewrite, not a configuration change. |
| Redpanda, WarpStream, AutoMQ and other Kafka-compatible engines | Single-binary C++ broker (Redpanda) or object-storage-backed brokers that trade latency for cost (WarpStream, AutoMQ). | Licensing, ecosystem and behavior differences; test with your clients and connectors. |
| Apache Pulsar, RabbitMQ (with streams), NATS JetStream | Multi-tenancy and geo-replication (Pulsar); routing and work queues (RabbitMQ); lightweight messaging (NATS). | Different operational models and connectors; Spark and Flink integration varies. |

**Selection exercise:** For this repository, a single KRaft broker is appropriate: replay comes from Bronze, volumes are small and the laptop budget is fixed. For a production FIRMS-scale feed with several consumers, start with three managed brokers, RF 3 and a schema registry. Prefer self-managed Kafka when residency, cost at sustained high throughput, or custom configuration justify the operational staff. Compare total cost: broker hours or throughput units, storage and retention, cross-zone and egress traffic, connectors, schema registry and **on-call engineering time**.

## 11. Glossary and further reading

| Term | Meaning in an operational review |
| --- | --- |
| Topic / partition / offset | Named stream / ordered log shard / position of a record within one partition. |
| Consumer group / committed offset / lag | Set of cooperating readers / next position the group will read / end offset minus committed offset. |
| Replication factor / ISR / `min.insync.replicas` | Copies per partition / replicas caught up with the leader / minimum ISR size for `acks=all` writes. |
| KRaft | Kafka's Raft-based metadata quorum that replaced ZooKeeper. |
| Idempotent producer / transaction | Duplicate-free retries per producer session / atomic writes across partitions, including consumer offsets. |
| DLQ | Topic holding records a consumer could not process, with reasons, for inspection and replay. |
| Event time / watermark (Spark) | Time the observation occurred / threshold after which late events are dropped and window state is finalized. |
| Rebalance | Reassignment of partitions among group members. |

**Upstream references:** [Apache Kafka 3.7 documentation](https://kafka.apache.org/37/documentation.html) (design, configuration, operations), [KRaft operations](https://kafka.apache.org/37/documentation.html#kraft), [Kafka 4.0 release announcement](https://kafka.apache.org/blog/2025/03/18/apache-kafka-4.0.0-release-announcement/), [Spark Structured Streaming Kafka integration](https://spark.apache.org/docs/3.5.1/structured-streaming-kafka-integration.html), [kafka-python producer documentation](https://kafka-python.readthedocs.io/en/master/apidoc/KafkaProducer.html), and [Strimzi documentation](https://strimzi.io/documentation/). Use the pinned references to interpret this project and the target release's documentation to design a new deployment.
