# Phase 13b — Climate, Dust, and Air-Quality Feature Store

## Objective and release boundary

Extend Phase 13 Feast definitions using only the Phase 11b AOI/day serving
products. Reuse its PostgreSQL offline store, online store, SQL registry, Feast
project, and materialization service. The existing serving DuckDB file is
mounted read-only; no new service or source-of-truth is introduced.

Feature registration is not certification. In the 2026-11-21 refresh, surface
air quality, trace gas, dust, vegetation, and wildfire products synchronized
and materialized with their declared restricted uses. Dust misses the 96-hour
freshness target in four Indian AOIs, and the climate-indicator source still
lacks required LST fields. These gates remain in force; do not promote views
or enable blocked features with materialization environment flags.

## Data flow

```mermaid
flowchart LR
    S11["Phase 11b serving products<br/>read-only DuckDB"]
    SYNC["Hourly gated sync<br/>grain + quality checks<br/>temporal enrichment"]
    PG["Existing PostgreSQL<br/>Feast offline / online / registry"]
    MAT["Existing Feast batch<br/>materialize / backfill"]
    API["Readiness-aware online API"]
    TRAIN["PIT training retrieval"]
    EO["Existing EO feature views<br/>same AOI entity"]

    S11 --> SYNC --> PG --> MAT --> API
    PG --> TRAIN
    EO --> TRAIN
    PG --> API
```

The sync preserves the 11b product output without recomputing measurements.
`event_timestamp` is the end of the product's observation day plus the
configured source-availability lag. `created_timestamp` is the sync time with
a deterministic microsecond tie-breaker by feature date. It lets Feast's
per-entity online upsert select the latest event from a full snapshot and lets
a later sync supersede it; it does not change event-time PIT eligibility.
`source_published_at` is the serving DuckDB file's last-modified time, used as
a database-build publication proxy; it is not a per-table source watermark.
`source_reference` identifies the read-only DuckDB product table. Grain
duplicates, null keys, invalid value ranges, and configured null-rate
violations fail the sync explicitly.

## Refresh evidence — 2026-11-21

The 12-month backfill was audited, the corrected disk-backed fire Silver job
completed, Gold was rebuilt, and the persistent serving DuckDB was rebuilt.
Serving `dbt build --no-partial-parse` completed 16 models, 128 tests, and its
on-run-start hook with `PASS=144 WARN=0 ERROR=0`. Feast synchronized the
serving products and completed its readiness-gated materialization. Values
below are measured for this refresh; they are not domain-owner certification.

| Feature view / source product | Synchronized rows | Quality evidence | Latest observation / freshness | Readiness |
|---|---:|---|---|---|
| `air_quality_aoi_daily` / surface PM | 1,352 | 30-day window: 117 AOI-days; PM2.5 null 0.0%, PM10 null 5.3%; no quality errors; previous-window PSI warnings | 2026-11-20; all 4 AOIs within 24 hours (16.9 h); serving-file publication age 9.9 minutes vs 60-minute target | Restricted; scoped online/training |
| `trace_gas_column_aoi_daily` / TROPOMI columns | 1,462 | 30-day window: 118 AOI-days; NO₂ null 9.3%; no quality errors; previous-window drift warnings | 2026-11-15; all 4 AOIs within 168 hours (136.9 h) | Restricted; training only |
| `dust_aoi_daily` / aerosol, dust, and wind | 3,536 | 30-day window: 286 AOI-days; required AOD and wind fields had 0% null; no quality errors; AOD/UV drift warnings | Gulf AOIs: 2026-11-17 (88.9 h); 4 Indian AOIs: 2026-11-15 (136.9 h), stale against 96-hour target | Restricted; scoped online/training |
| `climate_indicator_aoi_daily` / climate indicators | 0 written | Synced source history had 843 rows, including 71 AOI-days in the 30-day quality window; LST and LST anomaly unavailable for every AOI; SST unavailable | No eligible synchronized rows | Blocked |
| `vegetation_health_aoi_daily` / vegetation | 539 | 30-day window: 48 AOI-days; NDVI null 0%; EVI unavailable; NDVI drift warning | 2026-11-18 (UAE) / 2026-11-17 (India); all 3 AOIs within 240 hours | Restricted; training only |
| `wildfire_aoi_daily` / reporting AOIs | 5,505 | 30-day window: 450 AOI-days; detections and persistent detections complete; previous-window drift warning | 2026-11-20; all 15 AOIs within 24 hours (16.8 h) | Restricted; exploratory only |

The seasonal drift baseline is insufficient for all refreshed views; previous-
window PSI/skew alerts are retained as warnings and are not represented as
passed validation. A live API check returned the 2026-11-20 surface-PM and
2026-11-17 dust values for `AOI-DXB`; both were within their observation-age
SLAs and the air-quality publication proxy was within its 60-minute target.
The same API correctly reported the Indian dust AOIs as stale. A two-row live
historical request joined air quality, dust, and wildfire features as of each
entity timestamp. The Feast/PostgreSQL integration test also exercised PIT and
online retrieval with isolated fixtures.

The views remain restricted or blocked as shown above. Passing pipeline tests
and source quality checks do not authorize operational use or feature
promotion.

## Feature catalog

All views reuse the Phase 13 `aoi` entity (`aoi_key`). The feature date is the
event timestamp, not a second join entity: this prevents accidental AOI-only
joins across different dates and preserves Feast PIT semantics.

| Feature view | Serving source | Representative features | TTL | Target freshness |
|---|---|---|---:|---:|
| `air_quality_aoi_daily` | `serving_air_quality_daily` | PM2.5/PM10 mean/max, NO₂/SO₂/CO/O₃ column means, AQI per pollutant, AQI band, exceedance flag, 7/30-day PM means and daily change | 2 days | 24-hour observation age; 60 minutes after serving database build |
| `dust_aoi_daily` | `serving_dust_event_daily` | AOD mean/max, aerosol index, dust band/flag, NASA POWER wind speed/direction, transport flag, 7-day AOD mean and change | 7 days | 96 hours (decision 2026-11-15: MODIS MAIAC AOD on Earth Engine publishes ~3 days late, so 24 hours is unattainable) |
| `climate_indicator_aoi_daily` | `serving_climate_indicator_daily` | LST/SST and anomalies, NDVI/EVI/NDWI, desertification indicators, 7-day LST-anomaly mean, 30-day NDVI mean, daily changes | 45 days | 24 hours |
| `vegetation_health_aoi_daily` | `serving_vegetation_health_daily` | NDVI/EVI, 30-day NDVI trend, pixel validity, health band, crop-stress flag, 30-day NDVI mean and daily change | 45 days | 24 hours |

Feast uses `Float32`, `Int64`, `Bool`, and `String` field types according to the
serving product contract. Feature views also expose `feature_date`,
`source_published_at`, `data_nature`, and `readiness_status` for lineage and
release transparency.
CH₄ is represented as a nullable field because the current 11b air-quality
product does not provide it; no value is inferred or fabricated. AQI bands
remain their serving-product strings.

### Derived and temporal features

- Rolling means use calendar-day windows ending on the current observation
  date, excluding null measurements. They use only the rows available in the
  source serving product; no missing dates are filled.
- Change-per-day compares the current measurement with the previous available,
  non-null measurement and divides by elapsed calendar days. The companion
  `days_since_previous_observation` makes sparse cadence visible.
- Dust prediction receives AOD, NASA POWER wind speed/direction, and the
  product's `transport_flag` as separate context. No unsupported transport
  score or wind value is synthesized; null wind measurements fail the
  configured completeness gate.
- The same AOI/date key preserves existing EO context, including wildfire
  features, for multi-view Feast historical retrieval.

## Materialization, training, and serving

The existing Airflow materialization DAG runs hourly and invokes the
token-protected `/internal/materialize` endpoint. The sync reads the four
serving tables from the existing DuckDB file mounted read-only at
`/opt/serving/serving_products.duckdb`; it writes idempotently to the existing
`feast.source_*` tables. Climate and EO online materialization starts at the
oldest latest-available event timestamp across AOIs, ensuring each AOI's
current row is replayed even when a late source refresh falls behind Feast's
incremental event-time cursor. Offline PIT retrieval retains the full bounded
source history. Other views retain Feast incremental materialization.
Explicit start/end dates continue to support bounded backfills.

Hourly scheduling is the target refresh cadence for air quality, not a claim
that the upstream product is streaming or hourly. The API reports event-time
observation age separately from the publication age of the serving database.
The 60-minute publication SLA is measured from the database file's modification
time; it is a proxy because 11b does not publish per-product watermarks. The
current Phase 11b product is daily and its snapshot is stale; readiness remains
blocked, and an out-of-SLA feature remains visible as stale rather than fresh.

`climate_dust_training_service` registers the AOI-keyed climate/dust/vegetation
views alongside the existing wildfire EO view. The existing
`build_training_dataset` API accepts a list of feature references and a
timestamped AOI entity dataframe, and Feast joins each view as of each row's
event time. For example:

```python
feature_refs = [
    "wildfire_aoi_daily:max_frp",
    "air_quality_aoi_daily:pm25_mean",
    "dust_aoi_daily:aod_mean",
    "dust_aoi_daily:wind_speed_mean",
]
```

The readiness gate remains authoritative for online retrieval and
materialization. FeatureService registration and successful offline test
fixtures do not change production release status.

## Data quality and drift controls

The sync runs structural checks (non-empty AOI, event time), null-rate checks,
numeric bounds, and serving enum checks before inserting any product rows.

| Product | Null-rate thresholds | Selected bounds |
|---|---|---|
| Air quality | PM2.5/PM10 means ≤20% null | Concentrations non-negative; AQI 0–500; band from 11b accepted values |
| Dust | AOD mean ≤20% null; wind speed/direction each ≤10% null | AOD 0–5; validity 0–1; wind direction 0–360° |
| Climate indicators | LST and LST anomaly each ≤20% null | NDVI/EVI/NDWI −1 to 1; desertification proxy 0–1 |
| Vegetation health | NDVI mean ≤20% null | NDVI/EVI −1 to 1; pixel validity 0–1 |

The refreshed dust product now has wind on most rows, but its 20.2% null rate
still exceeds the 10% limit. Climate and vegetation rows are no longer empty,
but remain stale and incomplete as shown above. A schema registration is not
evidence that these products are ready. Existing quality utilities report
per-field null rates and numeric violations.
`climate_distribution_report` evaluates
population stability index (warning at PSI ≥0.2) and change in standardized
skewness (warning at absolute delta ≥1.0); expected baselines must be versioned
from an approved source batch before production use.

## Lineage, ownership, and versioning

| Stage | Contract / lineage |
|---|---|
| Source | Phase 11b `serving_*_daily` tables in the read-only serving DuckDB |
| Entity and grain | `dim_aoi` business key `aoi_key`; one product row per AOI/date |
| Feature source | `feast.source_*` Postgres table with event/created timestamps, source nature, readiness status, and source reference |
| Registry | Existing Feast SQL registry and shared feature repo |
| Owner | Climate Analytics domain owner for source approval; Feature Store maintainers for registration/materialization |
| Promotion | Update readiness only with Phase 10b quality evidence, per-measure coverage, freshness evidence, and owner approval |

Changes to fields, types, units, grain, or derivation are contract changes.
Additive fields require updated feature definitions, source-table migration,
catalog/docs, and PIT/online tests. Renames or semantic changes require a new
feature name and a deprecation window; never silently repurpose a registered
field. Feast registry versions identify applied definitions; training dataset
manifests retain feature references and content hashes.

## KPIs and operational SLAs

| KPI | Target / gate | Measurement |
|---|---|---|
| AOI/date uniqueness | 100% | Sync rejects duplicate source grain |
| Air-quality observation age | ≤24 hours | API `status` and `max_observed_age_hours` |
| Air-quality publication age | ≤60 minutes after serving DB build | API `publication_status` and `max_source_publication_age_minutes` |
| Other climate observation age | ≤24 hours; dust ≤96 hours (decision 2026-11-15, MAIAC AOD publication lag) | API freshness response |
| Point-in-time leakage | 0 future-dated values | Feast retrieval test with multiple feature dates |
| Source completeness | Per-field thresholds above | Sync quality report before source-table upsert |
| Drift | PSI <0.2 and absolute skew delta <1.0 | Versioned approved baseline vs. current batch |
| Blocked feature exposure | 0 successful online lookups | API readiness gate |

The time-based SLAs do not override the upstream daily cadence or readiness
gate. No numerical API latency promise is introduced without a load-test
baseline.

## Risks and trade-offs

| Risk / choice | Mitigation or trade-off |
|---|---|
| Stale or incomplete 11b products | Keep all new views blocked until source evidence and approvals exist |
| Shared DuckDB file can be replaced during sync | Mount it read-only and make source generation/refresh an upstream prerequisite |
| Hourly trigger over daily sources | Bounded local footprint and prompt refresh after publication; repeated reads are idempotent |
| Calendar windows on sparse data | Do not fill missing dates; expose recency and document that a 7-day window may contain fewer than seven observations |
| CH₄ absent in source | Keep nullable, never estimate or backfill from a different species |
| PostgreSQL shares offline/online/registry roles | Reuse infrastructure and keep storage bounded; monitor contention before increasing throughput |

## Architecture decision records

### ADR-13B-001 — Use serving products as the only climate inputs

**Decision:** Read the four Phase 11b serving tables from the existing,
read-only DuckDB product file. Do not read Gold, Silver, raw API, or imagery
sources in this phase.

**Why:** Preserves the governed-product ownership boundary and the AOI/date
conformance already established by 11b.

**Alternatives:** Read Gold Parquet directly or rebuild serving marts in Feast.
Both duplicate upstream conformance and risk diverging from the serving
contract.

**Trade-off:** Feature sync depends on the serving database being built and
mounted before the hourly job.

### ADR-13B-002 — Keep AOI as the entity and date as event time

**Decision:** Reuse `aoi_key` and represent product date as Feast
`event_timestamp` at UTC midnight.

**Why:** Matches the source grain and allows Feast's event-time-aware joins to
combine EO and climate views without a second synthetic entity.

**Alternatives:** Add a date entity or join by AOI only. A second entity
duplicates date semantics; AOI-only lookups risk leakage across dates.

**Trade-off:** Daily date semantics are represented at midnight UTC; consumers
must preserve this contract in timestamped training examples.

### ADR-13B-003 — Hourly batch refresh with explicit freshness gates

**Decision:** Reuse the existing batch/materialization endpoint and schedule
it hourly; require a one-hour age limit for air-quality features after source
publication and keep readiness blocked otherwise.

**Why:** Meets a bounded near-real-time serving target without introducing
streaming infrastructure on a 16 GB laptop.

**Alternatives:** Stream raw measurements or retain the six-hour schedule.
Streaming exceeds this phase's infrastructure and source cadence; six-hour
refresh delays online availability beyond the target after a product publish.

**Trade-off:** The refresh cadence cannot make an upstream daily product
near-real-time; data freshness is still bounded by source publication.

## Glossary

| Term | Definition |
|---|---|
| AOI | Area of interest; the shared `dim_aoi` business entity |
| AOD | Aerosol Optical Depth, a unitless aerosol measure |
| Event time | Time an observation is valid; here, the product date at UTC midnight |
| Feast PIT join | Historical feature lookup that excludes observations later than the entity event time |
| PSI | Population stability index, a binned distribution-shift measure |
| Readiness gate | Manifest-based control that blocks materialization and online retrieval until source promotion |
| Serving product | The governed Phase 11b AOI/date output consumed by downstream features |
