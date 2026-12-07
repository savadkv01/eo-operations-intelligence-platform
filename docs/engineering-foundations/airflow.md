# Apache Airflow: from a DAG run to a data delivery

**Engineering field guide | Earth observation platform | Repository baseline: Apache Airflow 2.9.2**

Suppose the master pipeline is green, but an analyst's weather dashboard is stale. What did Airflow actually guarantee? It evaluated task dependencies, dispatched attempts, recorded their states and computed a DAG-run state. It did **not** independently verify that NASA returned a complete observation window, that Gold contains that window, or that BI published it. Those guarantees belong to the pipeline. Understanding where one guarantee ends and the next begins is the key to operating Airflow.

| Reading route | Outcome |
| --- | --- |
| [Execution model](#1-execution-model) and [scheduling](#2-three-clocks-and-a-watermark) | Explain what executes, where it executes, and which data it should process. |
| [Project walkthrough](#3-follow-one-run-through-this-project) and [design choices](#4-designing-a-dag-that-can-be-replayed) | Trace a run from a button click to published data; reason about retries and replay. |
| [Capacity](#5-capacity-where-the-next-task-can-and-cannot-run) and [hosting](#6-hosting-airflow-beyond-the-laptop) | Choose an executor and deployment boundary based on workload and failure modes. |
| [Operations](#7-operating-the-service), [incident playbook](#8-incident-playbook) and [field exercise](#9-field-exercise-prove-what-one-run-delivered) | Diagnose a delayed or incomplete delivery using independent evidence. |
| [Cloud choices](#10-cloud-services-and-alternatives) and [references](#11-glossary-and-further-reading) | Decide whether to run Airflow, buy managed Airflow, or use a different orchestrator. |

**Scope:** Sections marked as production patterns are alternatives, not claims about this installation. The [operations runbook](../../OPERATIONS.md) is the source for bringing up the platform. No paid service, cluster, deployment change or live source request is required to study this guide.

## 1. Execution model

A **DAG** (directed acyclic graph) is a definition: the tasks, the dependencies between them, and the policy for creating runs. A **DAG run** is one invocation of that definition. A **task instance** is one task in that run (and one map index for a mapped task). An **attempt** is one try at executing the instance. Retrying an instance is not creating a new DAG run. This distinction determines which logs, external job and output partition to inspect.

```mermaid
flowchart LR
    Files[DAG files and imported code] --> Parser[DAG parsing processes]
    Parser --> DB[(Airflow metadata DB)]
    UI[Web UI or CLI] --> DB
    DB <--> Scheduler[Scheduler]
    Scheduler --> Executor[Executor]
    Executor --> Task[Task execution process]
    Task --> API[Source or service API]
    Task --> Job[External Spark or dbt job]
    Task --> Audit[(Platform run evidence)]
    API --> Lake[(Lakehouse data)]
    Job --> Lake
```

**Read the diagram as responsibilities, not as one container per box.** In 2.9, DAG files are Python modules. Parsing imports them repeatedly to discover the graph; the webserver normally reads serialized DAGs from the metadata DB. Top-level API calls, slow imports or database queries during parsing can delay discovery of *other* DAGs without any task having run. Build the topology cheaply and deterministically; open network connections and read partitions inside tasks.

1. A timetable or an explicit trigger creates a run. The scheduler consults the graph, upstream states, concurrency limits and pools to decide which task instances may run.
2. The executor determines **where** to run each selected task. An **operator** defines **what** it does. For example, changing from LocalExecutor to CeleryExecutor moves a Python task to a worker; it does not turn that Python code into a distributed Spark job.
3. A typical instance moves from `scheduled` to `queued` to `running`, then `success` or `failed`. A retryable failure can enter `up_for_retry`. `upstream_failed` means an upstream outcome prevented execution; start with the first failing ancestor, not the last red box. `skipped` can be an intentional branch outcome.
4. By default a task needs all upstream tasks to succeed. A different **trigger rule**, such as `all_done`, lets cleanup run after failures. Airflow derives the run result from its **leaf tasks**. A successful cleanup leaf can therefore leave a green run despite a failed ancestor. An audit-writing finalizer and a release-blocking quality gate are different design choices.

**Control plane versus data plane.** Airflow's metadata DB holds orchestration state, serialized definitions and normally small inter-task messages (XComs). MinIO, Spark, Kafka and the serving systems handle the data. Pass a URI, partition, count or job ID via XCom; do not pass imagery, a DataFrame or thousands of API records. A worker's local file is not a portable handoff to a different worker.

**Version boundary.** This is a 2.x webserver/scheduler deployment, not a prescription to deploy 2.9.2 today. Airflow 3 separates task execution from direct metadata DB access through the execution API, introduces the Task SDK and uses *assets* terminology where 2.x documentation discusses *datasets*. Use version-matched instructions for imports, service commands, public APIs, providers and backfill procedures. A Helm chart version, an Airflow version and a provider package version are three distinct compatibility decisions.

## 2. Three clocks and a watermark

| Concept | Example | Operational consequence |
| --- | --- | --- |
| Data interval / logical date | For an ordinary daily UTC cron timetable, the run for `[May 1 00:00, May 2 00:00)` becomes eligible after May 2 00:00; its logical date is the interval start. | A historical logical date does not mean the task started late. Compare wall time with the expected release time. |
| Actual execution time | A worker starts at 00:12 after waiting for capacity. | Queue delay and task duration have different remedies. Adding workers cannot make a slow source publish earlier. |
| Event / observation time | A satellite observation from May 1 arrives in an API response on May 3. | A successful May 1 fetch need not include every May 1 observation. Re-read an overlap window, then deduplicate by observation identity. |
| Application watermark | Last successfully covered request end for one source/unit in `metadata.pipeline_watermark`. | This is neither Airflow's logical date nor a Spark event-time watermark (which bounds late event handling/state). |

**Scheduling options.** Here, the data DAGs use `schedule=None` and `catchup=False`: they run on demand, not every midnight. A `start_date` alone creates no periodic runs. For a published daily contract, use a timezone-aware cron timetable and explicit data intervals; use UTC or document daylight-saving transitions. A duration-based schedule expresses elapsed time rather than a local calendar boundary. In 2.9, dataset-aware scheduling can signal a consumer after a producer's successful update; the signal is not a certificate of partition completeness. For irregular external arrivals, validate the file/manifest or use an authenticated, deduplicated trigger. Use a custom timetable only when simpler schedules cannot express the business calendar.

**Catchup, backfill and clear are distinct.** Catchup creates eligible missed *scheduled* intervals when enabled. A backfill deliberately processes history. Clearing a task makes that instance eligible to execute again in the *same* run; it does not undo prior writes. For these manual workflows a data backfill normally means submitting an explicit source window, not enabling catchup. Always identify whether an end date is inclusive.

**Worked example: NASA POWER.** The [source DAG](../../ingestion/batch/dags/nasa_power_ingest_dag.py) creates a task per area of interest (AOI). The [window resolver](../../pipelines/common/watermarks.py) uses inclusive UTC dates. With no previous success, an end of May 10 and `initial_days=8` request May 3 through May 10. If May 10 is the last successful end and today's end is May 12, `overlap_days=7` requests **May 4 through May 12**, not May 11 through May 12. The overlap buys late-arrival coverage at the price of repeated reads. The watermark update will not move the end backwards for an older replay. It also cannot prove there are no holes *before* that end: advancing a scalar maximum is not a partition inventory.

The standalone POWER task withholds its watermark on capped coverage. The batch path has additional empty-result rules; do not assume every source implements the same completeness policy. For explicit history, the batch and streaming DAGs accept `start`/`end`; the master passes parent identity, **not** these overrides. The experimental [METAR DAG](../../ingestion/batch/dags/metar_ingest_dag.py) instead uses `date_from`/`date_to` with an **exclusive** end. Check the actual entry point before replaying.

## 3. Follow one run through this project

The [processing Compose service](../../infrastructure/docker/docker-compose.processing.yml) is the effective deployment specification. The [custom image](../../infrastructure/docker/airflow.Dockerfile) extends `apache/airflow:2.9.2` with connector libraries, DuckDB and a Docker client. Three read-only DAG mounts expose ingestion, transformation and pipeline definitions; a read-only repository mount supplies their imported modules. This makes local iteration inexpensive. It also means that rebuilding an identical image alone does **not** reproduce a historical run: the mounted checkout matters.

| Entry point | Execution path | What a senior operator should check |
| --- | --- | --- |
| [Source DAGs](../../ingestion/batch/dags) | Python operators invoke connectors inside the Airflow container and land Bronze objects in MinIO. Examples: NASA POWER, FIRMS, OpenAQ, TROPOMI, MODIS AOD and Sentinel-2. METAR is experimental. | Validate credentials, AOI, request window, coverage/caps and landing keys. A valid empty fire response is not equivalent to an unexpectedly empty weather response. |
| [Transformation DAG](../../transformation/orchestration/dags/transformation_pipeline_dag.py) | Standalone entry point for the Bronze-to-Silver and Gold path; dispatches processing to the Spark container. | Check Bronze inputs and downstream compute logs, not just Airflow's Python environment. |
| [Batch DAG](../../pipelines/dags/batch_pipeline_dag.py) | One ingestion-driver task, then grouped transformation tasks (sequential Silver entities, Gold, dbt demonstrator), serving dbt build and Superset refresh. | The batch DAG does **not** trigger every source DAG. A green ingestion task may have logged a `PARTIAL` ingestion stage. Trace one source and one resulting mart. |
| [Streaming DAG](../../pipelines/dags/streaming_pipeline_dag.py) | Starts a **bounded** Spark Structured Streaming demonstration, replays Bronze FIRMS records into Kafka, validates records, checks hourly Silver output and reconciles AOI/day counts against Gold. | It clears the demo sink and checkpoint before replay. Never use that reset pattern for an independently running production consumer. Airflow does not schedule each event. |
| [Master DAG](../../pipelines/dags/master_pipeline_dag.py) | Triggers batch, waits, then triggers streaming and waits. Child run IDs are `<master_run_id>__batch` and `<master_run_id>__streaming`. | `master_finish` runs on `all_done` and writes the roll-up. Read `metadata.master_run.status` **and** child results. Clearing a trigger can reset the child because `reset_dag_run=True`. |
| [Feature materialization](../../pipelines/dags/feature_store_materialization_dag.py) | An independent on-demand task calls the feature-store service's authenticated incremental materialization endpoint. | The caller executes in Airflow; readiness policy and actual materialization belong to the service. After a client timeout, check whether the service finished before resubmitting. |

**Two evidence stores in one PostgreSQL instance.** The `airflow` schema tells you which attempt ran, when it ran and whether it raised an error. The platform's `metadata` schema tells you what was processed: master/batch/stage headers, per-unit details, row counts and watermarks. The [run logger](../../pipelines/common/run_logger.py) connects these records using `run_id` and, for children, `parent_run_id`. Audit upserts prevent duplicate *audit rows*; they do not make all external writes exactly-once. Do not change Airflow's metadata tables by hand to repair a data product.

**Example handoff:** If batch ingestion returned partial coverage, Silver and serving can still have rows from previous runs. A positive Gold row count plus a successful BI refresh proves neither freshness nor coverage of the requested interval. Check the source unit's window and coverage, then compare the *same AOI and observation dates* in Bronze, Gold and serving.

## 4. Designing a DAG that can be replayed

| Mechanism | Used here or alternative | Decision rule and trade-off |
| --- | --- | --- |
| Classic operators | `PythonOperator`, `BashOperator`, `TriggerDagRunOperator` here | Useful when the boundary is an existing callable, CLI or child DAG. Propagate a nonzero subprocess status; a successful *submission* is not a successful job. |
| TaskFlow `@task` | Alternative for Python-heavy DAGs | Makes dependencies and small return values readable. Decorators do not remove serialization costs or the need for durable handoffs. |
| Provider operators, hooks and connections | Alternative to bespoke HTTP/subprocess wrappers | A hook wraps a service client; an operator gives the call a task lifecycle; a connection names its endpoint/credentials. Prefer a maintained integration when it supports cancellation, retries and job identity. Pin compatible provider versions. |
| TaskGroup vs child DAG | Groups inside batch; real child runs under master | Groups organize a graph, not execution capacity or transaction scope. Use a child DAG for an independently operable workflow; pay the cost of coordinating states, timeouts, identities and replay. |
| Parse-time fan-out vs dynamic task mapping | POWER loops over configured AOIs; runtime mapping is an alternative | Generate stable IDs for known AOIs. Map over runtime-discovered manifests when independent retries justify extra instances. Bound cardinality; one task per image pixel or Kafka message overwhelms the control plane. |
| Sensors / deferrable operators | Alternatives to occupying a worker while waiting | `poke` holds a worker slot; `reschedule` periodically releases it but adds scheduler/DB work. A supported deferrable operator suspends the task, lets a triggerer await the event, then resumes on a worker. Monitor triggerer health and set a finite wait. |

**Design for at-least-once execution.** Consider a worker that publishes the May 10 partition and dies *before* reporting success. Airflow cannot tell whether publication committed. Blind append doubles the observations; disabling retries loses automatic recovery. A production contract should specify:

1. **Identity:** use a stable key such as source + AOI + observation ID/time + product version. Use the run ID for lineage, not as the sole deduplication key: two runs may deliberately cover the same interval.
2. **Publication:** write to a staging/versioned location, validate schema, expected keys and coverage, then publish through a transactional table commit or a controlled manifest pointer. Do not assume renaming an object-store directory is atomic.
3. **Progress:** record the committed version and only then advance the watermark. If publication and progress use different systems, reconcile the commit record on retry. For submitted compute, persist a deterministic external job identity and reattach where supported.
4. **Retry policy:** distinguish transient throttling/timeouts from deterministic schema/authentication errors. Bound attempts, use backoff, respect provider rate limits, and set attempt and end-to-end time budgets. The [source defaults](../../ingestion/batch/dags/_defaults.py) allow three retries **after** the initial attempt, starting with a two-minute delay, exponential backoff and a 30-minute cap. Batch and streaming tasks have their own overrides; some replay steps intentionally do not retry.
5. **Recovery scope:** pin the dates and input/code versions, isolate the target partition, cap concurrent backfills, and reconcile downstream consumers before declaring recovery. Clearing all downstream tasks can repeat publication and BI side effects. An implicit "today" window can change across midnight even on a retry.

## 5. Capacity: where the next task can and cannot run

| Effective project setting | Value | What it controls |
| --- | --- | --- |
| Executor and topology | `LocalExecutor`, `airflow standalone` in one Compose service | Scheduler, webserver and local task processes share one container and failure boundary; no remote worker fleet or Celery broker. |
| CPU / memory | `cpus: 1.0`, `mem_limit: 1536m`, `mem_reservation: 768m` | One CPU-equivalent quota and a container memory ceiling. The reservation is not an extra allocation or a per-task guarantee. |
| Global / per-DAG active tasks | `parallelism=2`, `max_active_tasks_per_dag=2` | Two execution slots for this single scheduler; a DAG can consume both. An instance may satisfy dependencies but still lack capacity. |
| Runs / parsing | `max_active_runs_per_dag=1`, `parsing_processes=1` | Limits overlap **per DAG**, not across DAG IDs; one parser conserves CPU but increases discovery latency for expensive files. |
| Logs / metrics | Named `airflow-logs` volume; StatsD off | Local logs survive a container recreation if the volume remains. A volume is not off-host retention, and application audit tables are not scheduler telemetry. |

Use [Compose](../../infrastructure/docker/docker-compose.processing.yml), not the [reference environment file](../../infrastructure/configs/airflow/airflow.env.reference), for sizing: the reference lists 8/4 for parallelism/per-DAG tasks, not the effective 2/2. Use `airflow config get-value` in the running container to settle configuration drift without printing credentials.

**A two-slot thought experiment.** While the master trigger waits synchronously for the batch child, it can occupy one LocalExecutor slot. That leaves one for the child, even if several tasks are eligible. Reducing global parallelism to one can leave the parent waiting for a child that cannot start. Raising it to eight does not give the container eight CPUs or give Spark more memory. Instead, identify who is waiting, serialize competing runs, or use a supported deferrable wait with a healthy triggerer. The explicitly sequential Silver chain stays sequential regardless of the slot count.

**Production sizing method:**

- Separate **scheduler throughput** (decisions/s), **executor capacity** (concurrent tasks), **external compute** (Spark executors, warehouse slots) and **sink capacity** (API quota, DB connections). The lowest available constraint for a task wins. Adding webserver replicas improves UI availability, not batch throughput.
- As a first estimate, required busy slots = arrivals per minute x mean occupied minutes. Six tasks/minute holding a slot for two minutes need about 12 busy slots before burst or failure headroom. Measure peaks and tails by workload class; a mean is not a safe memory limit.
- For local execution, subtract measured control-plane peak memory and safety headroom from the container limit; divide the remainder by measured peak task memory. Then test the worst *mix* of concurrent tasks under the CPU quota. Measure Spark separately. On the 16 GB host, budget for Docker Desktop, PostgreSQL, MinIO and the OS rather than assigning host RAM to Airflow alone.
- Use **pools** for shared scarce resources across DAGs (e.g., one slot for writes to a shared Spark target). Weighted `pool_slots` can make one expensive task consume multiple slots. Pools limit concurrency, not requests per second; a fast task can still exceed an API rate limit. Use client rate limiting too. A Celery **queue** routes work to eligible workers; it is not a pool or a quota.
- Isolate backfills from freshness-critical deliveries using pools, run caps and admission policy. Priority weights influence which eligible tasks get slots; they do not preempt a running task. Two distinct DAGs that write the same partition still require a safe writer/commit policy.

## 6. Hosting Airflow beyond the laptop

| Option | Select it when | Cost or failure mode you accept |
| --- | --- | --- |
| LocalExecutor on one Linux VM | Small trusted team, bounded concurrency, heavy compute already external | Simple operations; task spikes can starve the scheduler and a host outage stops scheduling. An external metadata DB helps recovery but does not make the VM highly available. |
| CeleryExecutor on VMs or Kubernetes | Sustained volume, pre-warmed workers, queues for distinct workload classes | Operate a broker (e.g., Redis/RabbitMQ), workers and result backend. Tune worker concurrency to memory; monitor queue age and workers per queue. Lost acknowledgments or worker restarts require replay-safe tasks. |
| KubernetesExecutor with the Apache Helm chart | Bursty, heterogeneous tasks need per-task pods, identities, CPU/memory requests and limits | Pod startup, image pulls, cluster quotas and Kubernetes API throughput affect latency. Pending pods are not necessarily an Airflow scheduler problem. Requires cluster operating expertise. |
| Lightweight orchestrator workers + external job submission | Spark, dbt containers or GPU jobs need independent placement and quotas | Orthogonal to executor choice: even LocalExecutor can submit a remote job. Persist job IDs, observe final state, handle cancellation and avoid duplicate submits. A KubernetesPodOperator launches a workload pod; it does not require KubernetesExecutor. |
| Managed Airflow | A platform team wants DAG portability without operating all control-plane components | Service limits constrain versions, dependencies, identity and networking. DAG correctness, data quality, quotas and cost control remain yours. |

**Reference production design (not installed here).** Separate the UI/API, scheduler, parser capacity, workers and triggerers as appropriate for the chosen release. Put operator access behind authenticated TLS ingress. Place workers near data over private networking. Use a supported persistent PostgreSQL deployment with tested backups; store logs remotely and ship a consistent DAG/code revision to every component. For a high-availability requirement, use supported multiple schedulers sharing the metadata database, redundant serving/wait components and enough spare worker capacity to survive a failure. Two schedulers sharing one overloaded database or one host do not eliminate that failure domain.

**The first migration boundary is job dispatch.** The laptop mounts the Docker socket so Bash tasks can run Spark/dbt in a named sibling container. This requires host-level trust and container-name stability and does not travel to managed workers. Replace it with a scoped job submission service/provider and workload identity *before* moving DAGs. Move shared files to versioned artifacts or durable storage. A read-only DAG mount does not make arbitrary DAG Python safe for untrusted authors.

**Production acceptance checklist:**

| Before launch | Evidence required |
| --- | --- |
| Release and upgrade | Pin the Airflow, Python, provider and application dependency set; build an immutable image. CI imports expected DAG IDs in that image, checks dependencies and tests fixed intervals, failures and repeated writes. Run a staging canary against disposable destinations; `airflow tasks test` can execute real operator side effects. |
| Promotion and rollback | Promote the same digest and graph revision. Check queued/running work before incompatible task-ID, schema or dependency changes; drain if needed. Back up the DB and rehearse migrations once under controlled ownership. Rolling back an image does not undo a metadata migration or a published partition. |
| Security and ownership | Separate deployment rights from trigger/view permissions. Scope service identities by environment and destination; use a secrets backend/connection references, avoid secrets in DAG parameters, XComs and logs. Separate mutually untrusted teams at a deployment/credential boundary, not just with UI roles. |
| Recovery | Define RPO (acceptable state loss) and RTO (time to resume). Restore the metadata DB, DAG revision, compatible runtime, secret references and encryption keys in isolation. Restore log access; reconcile in-flight external jobs and already-published partitions before enabling schedules. Test this rather than merely checking that backups exist. |
| Maintenance | Monitor DB growth and connection pressure; retain audit evidence under an explicit policy. Archive/prune old task history, XCom and logs using supported procedures. Keep old releases and manifests long enough to explain historical runs. |

## 7. Operating the service

Measure **data delivery** separately from **orchestrator availability**. These are candidate indicators and response policies, not measured repository SLOs. For a manual-only DAG there is no missed nightly schedule unless someone has separately committed to triggering it.

| Signal | How to measure | Owner response |
| --- | --- | --- |
| Scheduling health | Age of latest scheduler heartbeat, import errors, DAG disappearance and parse duration. Inspect the `/health` response **body**; an HTTP success alone is not proof of a healthy heartbeat. | Platform: check parser load, DB availability, CPU throttling and recent code revision. |
| Admission delay | p95 time eligible-to-start; split scheduled-to-queued from queued-to-running. Break down by pool, DAG and worker queue. | Platform: investigate dependencies/limits for the first delay, executor/worker capacity for the second. |
| Task reliability | First-attempt failures, terminal failures, retries per successful partition, duration percentiles by task class. | DAG owner: identify sources masked by eventual success. Escalate when remaining retry budget exceeds delivery slack. |
| Freshness and completeness | Age of newest **accepted observation** by source/AOI; expected versus accepted partitions; capped or unexpectedly empty units. | Data owner: compare with publication lag and coverage contract. Alert before consumers act on a stale or partial mart. |
| Delivery SLO | Example: 99% of expected daily partitions validated and published by 06:00 UTC over 30 days. Denominator is expected deliveries, not successful DAG runs. | Product owner: define holidays, upstream exceptions and partial acceptance in advance. Page on missed delivery or imminent deadline, not every transient retry. |

In a distributed deployment, collect scheduler/worker metrics, centrally searchable attempt logs and external job logs. Correlate `dag_id`, `run_id`, `task_id`, map index, attempt, partition and external job ID in logs. Avoid run IDs as metric labels: unbounded cardinality makes monitoring expensive. A consumer-facing incident report should identify impacted partitions, last known good version, remediation owner and evidence of recovered freshness.

## 8. Incident playbook

| Symptom | First discriminating check | Next action / recovery evidence |
| --- | --- | --- |
| DAG absent from UI | Compare expected IDs with `dags list` and `dags list-import-errors` **inside the deployed image**. Check mounts, import path and dependency version. | Restore the compatible code/image. Verify discovery of the specific ID: an empty import-error list alone does not prove a DAG was constructed. |
| DAG never starts | Is it manual, paused, not yet at the end of its interval, or already at the active-run cap? Is the scheduler heartbeat recent? | For this project, locate or explicitly request the intended run rather than waiting for cron. For scheduled deployments, verify the next interval and timezone before changing dates. |
| Child is waiting; CPU looks idle | Compare parent and child task states, pools and free slots. For Celery, check eligible workers on the routed queue; for Kubernetes, inspect pod scheduling events. | Release the bottleneck or remove the blocking wait. Verify that the **child** enters `running`; do not repeatedly trigger more parent runs. |
| Task exits abruptly, no Python traceback | Correlate exit time with container/pod OOM events, restarts, node loss and scheduler heartbeat. Exit 137 alone does not prove OOM. | Reduce local concurrency or chunk/offload work; size memory from observed peaks. Before retrying, establish whether a remote job or publish already succeeded. |
| Spark stage fails immediately | Determine whether dispatch failed (container unavailable or wrong `SPARK_CONTAINER`) or Spark accepted the job and then failed. | For dispatch, fix runtime wiring; for compute, inspect driver/executor logs and input partitions. Confirm the expected partition, not just a successful CLI exit. |
| Source throttled or cap reached | Distinguish HTTP 429/temporary outage from a successful but truncated result. Check requested interval, coverage notes and watermark. | Back off transient calls. Split capped requests into smaller supported windows and reconcile keys. Do not advance the watermark manually to silence the alert. |
| Master green, dashboard stale | Compare master roll-up, both child statuses, ingestion detail and last successful source window. Check the observation dates in serving. | Repair only affected windows, rerun dependent publication if safe, then verify freshness in the consumer. A green cleanup leaf is not a freshness signal. |
| Streaming replay wrote zero rows or mismatched Gold | Check source event dates, replay count, query readiness, watermark progress and common AOI/day keys in batch Gold. | Distinguish late events and missing comparison history from a broken consumer. A bounded demo restart clears shared demo state; do not apply this fix to a persistent production stream. |
| Retried task produced duplicates | Compare business keys and external commit/job IDs across attempts and across separate DAG runs. | Quarantine affected partitions, rebuild from a known input version, reconcile counts **and distinct keys**. Fix the sink's commit contract before allowing broad replay. |

## 9. Field exercise: prove what one run delivered

Use an **existing** run first. These checks are read-only, need no cloud account and do not start or clear any tasks. For the live path, the stack must already be running; use the working directory, environment and PowerShell `@ALL` Compose file list from the [operations runbook](../../OPERATIONS.md). If no history is available, use the [watermark tests](../../pipelines/tests/test_watermarks.py) and [batch DAG tests](../../pipelines/tests/test_batch_pipeline_dag.py) to examine contracts offline; they are not evidence of a live delivery.

```powershell
docker compose @ALL exec airflow airflow version
docker compose @ALL exec airflow airflow config get-value core executor
docker compose @ALL exec airflow airflow config get-value core parallelism
docker compose @ALL exec airflow airflow dags list-import-errors
docker compose @ALL exec airflow airflow dags list-runs --dag-id platform_batch_pipeline
# Substitute the exact run_id returned above (quoted: IDs contain ':' and '+').
# In 2.9.2 the positional argument is execution_date_or_run_id: it matches run_id first,
# then falls back to parsing a logical date. Prefer run_id because it is the identity recorded in metadata.*.
docker compose @ALL exec airflow airflow tasks states-for-dag-run platform_batch_pipeline "<run_id>" --output table
```

1. **Establish identity.** In the UI (default `http://localhost:8082`), locate the same run and its ingestion attempt, not merely the latest run. For a master-triggered batch, match the derived child ID to the master's `batch_run_id`.
2. **Test the business outcome.** Use the following read-only queries against platform PostgreSQL (the runbook documents the `psql` connection). Substitute that batch ID for `<run_id>`. Compare the stage outcome with the Airflow task state; inspect source details even when the header says success.

   ```sql
   SELECT status, total_rows, error_message
   FROM metadata.batch_run WHERE run_id = '<run_id>';

   SELECT unit_name, status, rows, details
   FROM metadata.ingestion_run_detail WHERE run_id = '<run_id>'
   ORDER BY unit_name;

   SELECT unit_name, last_window_start, last_window_end, last_run_id
   FROM metadata.pipeline_watermark WHERE pipeline_name = 'ingestion'
   ORDER BY unit_name;
   ```

3. **Follow one partition.** Pick a source detail that records a Bronze key and window. Compare that window to the watermark, then use the runbook's per-stage verification to locate the corresponding records in Silver and the serving product. The watermark query shows **current** progress; a newer run may have advanced it. Use the original detail record for historical evidence.
4. **Make the operational decision.** Report four items: run/attempt identity; requested versus delivered coverage; latest accepted observation in the consumer; smallest safe recovery action, or why none is needed. "All tasks passed" is not a substitute for these items.

**Tabletop extension:** Assume a master run spent 25 minutes waiting and the weather source returned a capped response. Treat these as two hypotheses, not one incident cause. Use task state/slot occupancy to explain latency; use coverage/watermark/partition evidence to explain missing data. A capacity increase cannot recover missing observations, and replaying a source cannot free a blocked executor slot.

## 10. Cloud services and alternatives

Start with the ownership question: **must existing Airflow DAGs run, or is the requirement simply reliable orchestration?** The following are production comparisons, not dependencies or recommendations to move this open-source laptop project to the cloud.

| Choice | Good fit | What remains difficult |
| --- | --- | --- |
| [Amazon Managed Workflows for Apache Airflow (MWAA)](https://aws.amazon.com/managed-workflows-for-apache-airflow/) | Airflow DAGs coordinating AWS data services, with AWS identity, networking and logging. | Match supported versions/providers and environment limits; budget environment capacity as well as external job cost. Replace local socket/file dependencies. |
| [Google Cloud Managed Airflow (Cloud Composer)](https://cloud.google.com/composer/docs/concepts/overview) | Python DAGs submitting BigQuery, Dataflow or other Google Cloud jobs. | Plan service-account scope, private connectivity, dependency compatibility and environment sizing. Scaling workers does not remove BigQuery quotas. |
| [Apache Airflow jobs in Microsoft Fabric](https://learn.microsoft.com/en-us/fabric/data-factory/apache-airflow-jobs-concepts) | A Fabric team wants Python DAG authoring close to its data estate. | Validate workspace/capacity, region, supported packages, identity and network access against the actual DAGs; do not assume VM-level control. |
| AWS Step Functions / Google Cloud Workflows | Event-triggered service/API state machines; little need for Airflow's Python DAG ecosystem. | A rewrite, not an executor swap. Compare execution/transition billing, payload limits, history retention and historical partition replay. |
| Azure Data Factory or Fabric pipelines | Connector-heavy integrations operated by teams that prefer visual authoring. | Evaluate source-control/testing workflow, custom code support and replay semantics; an exported Airflow DAG does not run unchanged. |
| Cron, dbt-native scheduling, Dagster or a streaming runtime | Cron for one simple job; dbt scheduling for a SQL-only graph; Dagster for asset-centric modeling; Spark/Flink/Kafka tooling for continuous event processing. | Choose for the problem: cron lacks cross-job state and replay controls; a SQL scheduler is not general ingestion; changing orchestrators requires porting contracts. For streaming, Airflow may launch, reconcile or backfill a job, not process its individual messages. |

**Selection exercise:** For this repository, keep LocalExecutor while workflows are bounded and the operator controls the laptop. For a team with external Spark and predictable daily load, first evaluate a small production control plane with durable metadata/logs and remote job submission. Favor distributed workers when measured queue delay or isolation needs justify them. Favor managed Airflow when operating the control plane costs more than the service premium and your DAGs fit its restrictions. Compare total cost: idle control plane, worker time, metadata DB, logs/storage, network egress, downstream compute **and on-call engineering time**.

## 11. Glossary and further reading

| Term | Meaning in an operational review |
| --- | --- |
| DAG run / task instance / attempt | Workflow invocation / unit of scheduled work / one execution try. Use all three identities when investigating retries. |
| Executor / operator / provider | Task placement strategy / task behavior / installable integration package. |
| Pool / queue | Shared concurrency budget / routing destination for work. Neither grants more physical compute. |
| Data interval / watermark | Scheduled responsibility window / application record of progress. They need not be equal. |
| XCom / manifest | Small task-to-task message / durable description of published data. Prefer a pointer to the latter. |
| Idempotency / reconciliation | Repeating work preserves the intended business result / checking independent evidence that the result is correct. |
| Triggerer | Service running asynchronous triggers for deferred tasks; distinct from an operator that triggers another DAG. |

**Upstream references:** [Airflow 2.9.2 core concepts](https://airflow.apache.org/docs/apache-airflow/2.9.2/core-concepts/index.html), [DAG-run and leaf-state semantics](https://airflow.apache.org/docs/apache-airflow/2.9.2/core-concepts/dag-run.html), [2.9.2 configuration reference](https://airflow.apache.org/docs/apache-airflow/2.9.2/configurations-ref.html), [production deployment guidance](https://airflow.apache.org/docs/apache-airflow/2.9.2/administration-and-deployment/production-deployment.html), [Apache Airflow Helm chart](https://airflow.apache.org/docs/helm-chart/stable/index.html), and [Airflow 3 upgrade guidance](https://airflow.apache.org/docs/apache-airflow/stable/installation/upgrading_to_airflow3.html). Use the pinned references to interpret this project and the target release's documentation to design a new deployment.
