# 2026-12-06 Pre-ML Readiness Verification

## Experimental METAR and thermal safety follow-up, 09:49 UTC

- On-demand run `manual_metar_probe__2026-12-06T0945Z` landed 188 IEM
  reports from OMDB and OMDW for 2025-05-01–2025-05-02 UTC and built
  `silver_surface_obs` with 188 rows. A read-only comparison found no missing
  or mismatched station/timestamp keys, AOI, weather, visibility, METAR text,
  quality, or batch provenance. Ingestion and transformation headers are
  successful; the direct Silver job did not log its row count in the header.
- All 188 reports have `wxcodes=M` with observed visibility. They remain
  incomplete, not negative observations; the experimental positive-only
  helper yielded unknown for both AOI-days. A raw METAR example contains
  `CAVOK`, but the relationship between that text, IEM's `wxcodes` field,
  and a complete negative-label policy has not been validated. No Gold label
  mart or Feast materialization was produced.
- The new climate Gold code rejects attributed thermal observations until an
  independent versioned baseline exists, preventing the former same-input
  baseline from producing leaky anomalies. No thermal data or climatology
  was ingested or rebuilt.
- `spectral_index_daily` is blocked in the readiness manifest, consistent with
  its `not_available` use. Previously its `restricted` status could allow
  materialization when restricted views were enabled. The distinct vegetation
  view remains restricted; neither view was materialized in this follow-up.

## On-demand EVI backfill and rebuild, 09:07–09:32 UTC

- `manual_evi_backfill__2026-12-06T0906Z` completed 13/13 chunks, landing 244
  unique IN-PB-HR EVI dates between 2025-11-20 and 2026-12-05. All 13 Bronze
  objects were read and checked against their logged counts, AOI, dates, and
  EVI value and coverage bounds. No chunk was empty.
- A direct, sequential Silver index → Gold → serving rebuild used the same
  run ID and recorded transformation and serving headers and unit details.
  The serving dbt run built 16 models; all 129 dbt tests passed. This was not
  an Airflow DAG run and did not materialize Feast. Unit row totals were not
  recorded for these direct rebuild steps.
- All 244 Bronze dates, EVI means, and rounded EVI-specific coverage values
  match the IN-PB-HR vegetation serving rows; no additional AOI received EVI.
  The climate serving product also contains 244 IN-PB-HR EVI rows.
- GEE listed 245 acquisition days in the requested interval. One date,
  2025-12-20, has no landed bucket; a separate source reduction returned no
  valid EVI mean. This confirms that date was not zero-filled, but does not
  independently reprocess every acquisition day.
- Coverage is sparse: the mean valid fraction is 0.297; 148/244 days are at
  least 0.1, 105/244 at least 0.3, and 59/244 at least 0.5. These are
  descriptive values, not approved readiness thresholds. The smallest raw
  fraction is one valid pixel out of 2,498,659; four-decimal Silver rounding
  displays it as 0.0. EVI remains restricted pending an approved quality and
  use assessment.
- New backfill processes mark zero-record EVI chunks partial and retryable.
  The just-completed process loaded the previous code; its per-chunk details
  confirm that this zero-result caveat did not occur in this run.
- A read-only EVI coverage-grid check for IN-PB-HR on 2026-11-02 counted
  1,894,058 valid pixels. Both the existing constant-image denominator and an
  unmasked image-grid denominator counted 2,498,659 pixels, yielding about
  0.758 valid coverage for that day. One comparison does not establish
  coverage or grid equivalence for all dates.

The dbt run manifest reports 16 models and the separate test manifest reports
129 passes. Both contain this run ID; `git_sha` is blank and
`gold_snapshot_ts` is null. Feast linkage and a consolidated manifest remain
open.

## Follow-up source checks, 09:00 UTC

- OpenAQ returned 11 locations in the Abu Dhabi request bbox. Its only PM2.5
  location reported a latest timestamp of 2023-06-07; the PM10 locations
  reported 2024-05-20. These are source metadata timestamps, not proof that no
  other provider can supply current measurements. The Environment Agency -
  Abu Dhabi publishes an [air-quality station metadata layer](https://edp.ead.ae/server/rest/services/Enviroportal/MonitoringStations/MapServer/0);
  access to current observations, historical coverage, and reuse terms have not
  been verified. Station locations are not PM measurements.
- The same portal's [air-quality map service](https://edp.ead.ae/server/rest/services/Enviroportal/AirQuality/MapServer?f=pjson)
  lists model layers and a dust-event layer, not a current PM2.5 observation
  table. A public query returned 17 dust-event records dated 2016–2023;
  observation methods, completeness, and reuse terms remain unverified, so
  neither these records nor their absence establish daily labels.
- Official IEM station metadata places OMDB and OMDW in AOI-DXB, VIDP in
  IN-DEL-NCR, VAAH and VABJ in IN-GUJ-COAST, VIAR in IN-PB-HR, VIJO and VIBK
  in IN-THAR, and ORBI in AOI-IRAQ. VIBK's archive starts in August 2024.
  One-day samples on November 1 of 2023–2026 showed dense reporting for OMDB,
  OMDW, VIDP, VAAH, VIAR, and ORBI; VABJ and VIJO were sparse, and VIBK returned
  zero reports in those samples. This is not a full historical coverage profile.
- A live GEE MODIS LST probe produced two AOI-DXB days using the mandatory
  good-quality QA bits. LST is not yet integrated or backed by an independent
  climatology. The former Gold same-day-of-year baseline used its input
  observations and could leak evaluation data; the new code rejects thermal
  input until an independent baseline is available. For OISST, the ice band returned null at sampled open-ocean
  points; its missing-value semantics remain unverified, so live SST ingestion
  is disabled rather than treating null as ice-free. GEE lists 7,275 MOD11A1
  images in 2003–2022 and 10,958 OISST images in 1991–2020; image counts alone
  do not establish valid-pixel or baseline coverage. The OISST catalogue says
  its final product uses future days for smoothing; point-in-time use also
  requires explicit publication-lag controls.
- Future full-batch runs no longer classify all empty GFW 4Wings responses as
  expected. Unexpected-empty and capped source windows do not advance their
  watermarks; capped units cause a partial ingestion status. Historical run
  metadata is unchanged.

IEM metadata: [UAE](https://mesonet.agron.iastate.edu/geojson/network/AE__ASOS.geojson),
[India](https://mesonet.agron.iastate.edu/geojson/network/IN__ASOS.geojson),
[Iraq](https://mesonet.agron.iastate.edu/geojson/network/IQ__ASOS.geojson).
Thermal sources: [MOD11A1](https://developers.google.com/earth-engine/datasets/catalog/MODIS_061_MOD11A1)
and [OISST](https://developers.google.com/earth-engine/datasets/catalog/NOAA_CDR_OISST_V2_1).

## IEM three-year feasibility profile

Read-only CSV requests covered 2023-12-05 through 2026-12-04 UTC, in three
consecutive one-year windows. The following entries are **report days /
candidate positive days** for each station and window. A candidate positive day
has at least one report with a configured dust/sand token and measured
visibility at most 5 km. This is exploratory source profiling, not an approved
production label or gate assessment.

| Station | 2023-12-05–2024-12-04 | 2024-12-05–2025-12-04 | 2025-12-05–2026-12-04 |
|---|---:|---:|---:|
| OMDB | 366 / 8 | 365 / 13 | 316 / 11 |
| OMDW | 366 / 40 | 365 / 77 | 316 / 48 |
| VIDP | 366 / 19 | 365 / 14 | 365 / 19 |
| VAAH | 366 / 3 | 356 / 1 | 365 / 2 |
| VABJ | 210 / 0 | 10 / 0 | 1 / 0 |
| VIAR | 365 / 22 | 365 / 30 | 365 / 57 |
| VIJO | 251 / 2 | 25 / 0 | 1 / 0 |
| VIBK | 2 / 0 | 0 / 0 | 1 / 0 |
| ORBI | 366 / 19 | 365 / 67 | 362 / 30 |

Days with any report are not necessarily complete or decidable label-days.
For OMDB, only 104, 92, and 64 days respectively had a non-missing
`wxcodes` field; missing weather remains unknown, not negative. The profile
does not validate the weather-code semantics, report completeness, station
representativeness, label version, or a chronological test split. This
profiling request did not land METAR data.

## Manual rebuild, 07:00–07:27 UTC

The operator-requested `manual_rebuild__2026-12-06T0659Z` rebuilt all nine
Silver entities, 13 Gold outputs, and 16 serving models from existing Bronze
data. All 128 serving dbt tests passed. This was a direct container execution,
not an Airflow run; its identifier appears in the serving manifest but does not
establish PostgreSQL stage lineage. The manifest still has an empty `git_sha`,
null `gold_snapshot_ts`, and zero `model_count`.

The live air-quality serving table now contains both grade-proxy means and
station counts. The following counts are AOI-days, not distinct stations, and
the categories are proxies rather than verified instrument certifications:

| AOI | PM2.5 days | Monitor-proxy days | Non-monitor-proxy days | Days with neither proxy |
|---|---:|---:|---:|---:|
| AOI-DXB | 406 | 0 | 6 | 400 |
| AOI-NEM | 290 | 0 | 6 | 284 |
| IN-DEL-NCR | 369 | 4 | 0 | 365 |
| IN-MUM | 372 | 4 | 0 | 368 |
| IN-PB-HR | 369 | 369 | 0 | 0 |

Most historical Dubai, NEM, Delhi, and Mumbai PM days therefore remain
unclassified; a rebuild cannot recover missing historical metadata. A descriptive
AOI/day join found 360 monitor-proxy PM2.5/AOD overlaps in IN-PB-HR, three in
IN-DEL-NCR, and two in IN-MUM. These are not station-collocated pairs and do
not constitute an approved readiness-gate assessment.

The rebuild did not ingest or backfill new observations. EVI remains absent in
all 561 vegetation rows, LST and SST remain absent in all 878 climate rows,
and 4 of 4,293 dust rows have product-rule positives rather than independent
labels. Feast was not materialized. Training gates remain blocked.

## Release decision

The preceding end-to-end batch run completed successfully:

| Run | Status | Ingestion | Transformation | Serving | BI |
|---|---|---:|---:|---:|---:|
| `manual__2026-12-06T05:30:46+00:00` | SUCCESS | 82/82 units | 22/22 units | 16/16 models | SUCCESS |

The run lasted 61 minutes. No ingestion, transformation, serving, or batch header remained in `RUNNING` state after completion.

The serving build manifest contains the run ID and 128 passed serving tests.
Its `git_sha` is blank, `gold_snapshot_ts` is null, and `model_count` is zero;
dbt run and test produced separate entries. Feast lineage was not verified.
Task success and test counts do not establish that each source contained data.

## Verified remediations

| Gap | Live verdict |
|---|---|
| Run lineage and stale RUNNING headers | Partial. The historical 2026-11-21 backfill is reconciled as `FAILED`; the manifest and Feast linkage remain incomplete. |
| Source-outcome status | Partial. All 82 units were recorded as successful, but the generic GFW zero-row classification needs source-specific verification before completeness can be claimed. |
| AOD source plan | Implemented. The MODIS AOD DAG uses the ordered union of UAE-GULF and India AOD plans and remains operator-triggered. |
| GEE bounded retries | Implemented in the GEE base and MAIAC connectors. |
| PM sensor grade | The rebuild exposed grade-proxy fields in live Gold and serving. Historical records without monitor metadata remain unclassified, and the proxy is not instrument certification. |
| OpenAQ pagination and monitor filter | Implemented and covered by focused tests. |
| Serving build manifest | Partial; missing values and Feast linkage are noted above. |
| Serving dbt rebuild | Verified: 16/16 models built and 128/128 tests passed. |

## Pending pre-ML gaps

| Gap | Live evidence | Verdict |
|---|---|---|
| Independent dust labels | The 188-report experimental METAR sample has no decidable labels. The 4 positives in 4,293 serving dust rows are product-rule outputs, not independent labels. | BLOCKED |
| EVI | 244 IN-PB-HR serving dates match Bronze, with sparse and variable valid-pixel fractions. | RESTRICTED pending approved quality and use assessment |
| LST | 0 non-null LST values in 878 climate rows. `warming_status=not_evaluated` for all rows. | BLOCKED |
| SST | 0 non-null SST values in 878 climate rows. | BLOCKED |
| Feature-store materialization | `feature_store_materialization` remains paused. Scheduled refresh is deferred; use the manual Feast materialization procedure only after a successful batch rebuild. | PENDING MANUAL |
| Transformation refresh | `transformation_medallion_batch` remains paused. Scheduled climate refresh is not available. The on-demand `platform_batch_pipeline` refreshes the same assets successfully. | ACCEPTED ON-DEMAND |
| PM grade-separated serving fields | The rebuilt serving schema contains grade-specific means and station counts. Most historical Dubai, NEM, Delhi, and Mumbai PM days remain unclassified. | REBUILT; INSTRUMENT VALIDATION AND PAIR GATE PENDING |

### Source and pairing checks

- On 2026-12-06, a read-only IEM CSV request returned 48 OMDB reports for
  2026-11-01 UTC. This demonstrates one station-day, not AOI coverage,
  multi-year density, or label feasibility. Candidate assignments were
  subsequently checked against AOI bounding boxes, as described above.
  `ingest_metar` is on demand; the later two-day sample is not a historical backfill.
- OpenAQ documents `isMonitor` as **official monitoring**, not independent
  certification of reference-grade accuracy. The `reference` and `low_cost`
  names in the current contract are operational proxies for true and false,
  respectively, not proof of instrument grade. Domain validation is required;
  missing monitor metadata remains null.
- A read-only join of the existing blended PM2.5 and AOD serving tables found
  the following **AOI/day**, not station/day, overlaps. It used non-null
  values without a valid-fraction cutoff and is not the proposed readiness gate.

| AOI | Paired AOI-days | First–last date | Calendar months | Mean AOD valid fraction |
|---|---:|---|---:|---:|
| AOI-DXB | 357 | 2025-11-20–2026-12-03 | 14 | 0.645 |
| AOI-NEM | 276 | 2026-02-19–2026-12-03 | 11 | 0.589 |
| IN-DEL-NCR | 305 | 2025-11-20–2026-12-03 | 14 | 0.657 |
| IN-MUM | 253 | 2025-11-20–2026-12-02 | 14 | 0.494 |
| IN-PB-HR | 360 | 2025-11-20–2026-12-03 | 14 | 0.521 |

## Data coverage at the 07:00–07:27 rebuild

| Product | Live row count | Notable evidence |
|---|---:|---|
| Gold fact air quality | 2,253 | 1,816 PM2.5 rows, 2253 daily rows |
| Gold fact dust event | 4,293 | 4 product-rule positive labels |
| Gold fact climate indicator | 878 | LST/SST/EVI absent |
| Gold fact vegetation health | 561 | EVI absent |
| Serving dust event | 4,293 | 4 positive labels |

## Phase 14b decision

Phase 14b remains gated:

- AOD -> PM2.5: blocked until the grade-separated PM pair gate is profiled and approved.
- Dust forecast: blocked until independent METAR labels, completeness and timing meet approved gates.
- Heatwave/LST anomaly: blocked until verified thermal observations and independently reviewed baselines are operational.
- Vegetation EVI: restricted; IN-PB-HR EVI was backfilled, but coverage is sparse.
- UAE PM10: out of scope.

No model training was started.

## Exit notes

The later EVI backfill and direct rebuild reached serving, but complete
Bronze-to-Feast lineage, independent labels, thermal baselines, and the
pre-ML data gates remain open. No Feast materialization or model training was
run.

## Subsequent offline implementation

- Station-buffer AOD retrieval and a PM2.5/PM10 station/day pairing profiler
  have focused tests. At the time of this offline implementation, no live
  station-buffer backfill or pair profile had been produced; subsequent
  results are recorded below. Station-coordinate history and owner-approved
  gates remain open.
  The OpenAQ monitor flag is a proxy, not certified instrument grade.
- The METAR observation candidate mart and calendar-day label alignment are
  independent of AOD rules and remain unapproved. Unknown observations are not
  negatives; daily offsets do not establish an exact 6–48-hour target.
- Offline fixed-period thermal baseline preparation and leakage controls have
  focused tests. No validated real baseline, trusted review, or production
  baseline persistence exists; OISST remains disabled.
- dbt invocation and Feast operation audit code records incomplete/unknown
  lineage rather than asserting provenance from a test-only or partial build.
  The feature-store SQL migration has not been applied to the live database;
  immutable Gold identity and sync-to-materialization linkage remain open.

These offline code changes alone are not evidence that any readiness gate has
passed.

The combined focused suites passed **178 tests**, with one isolated PostgreSQL
test skipped in the combined run because its dedicated fixture was not
configured. A separate isolated PostgreSQL test was exercised during lineage
development. A separate isolated dbt 1.7.20/DuckDB project verified complete,
partial, failed, test-only and interrupted invocation tracking; production
source registration was not exercised.

## Manual METAR historical backfill (2026-12-06)

Three on-demand DAG runs covered 2023-12-06 through 2026-12-05 UTC:
`manual_metar_history_20231206_20241206`,
`manual_metar_history_20241206_20251206`, and
`manual_metar_history_20251206_20261206`. All six AOI tasks in each run
succeeded. The separate experimental Silver rebuild produced 270,305 unique
station/time rows, with 151,199 marked valid and 119,106 incomplete. Bronze
inspection found no conflicting AOI assignments for the natural keys.

The positive-only, unapproved candidate rule produced:

| AOI | Observed days | Positive candidate days | Unknown days |
|---|---:|---:|---:|
| AOI-DXB | 1,047 | 172 | 875 |
| AOI-IRAQ | 1,093 | 116 | 977 |
| IN-DEL-NCR | 1,096 | 52 | 1,044 |
| IN-GUJ-COAST | 1,087 | 6 | 1,081 |
| IN-PB-HR | 1,095 | 109 | 986 |
| IN-THAR | 278 | 2 | 276 |

These are descriptive candidates, not approved labels or evaluated readiness
gates. Unknown days are not negatives; historical representativeness,
observation completeness and an exact 6–48-hour target remain unverified.

The manual station-buffer AOD backfill `manual_station_aod_20261206` completed
separately from standard batch `manual_full_refresh_20261206T1020Z`. The
standard batch does not consume the experimental station source or publish the
experimental METAR candidate mart.

The batch ingestion header recorded **PARTIAL** across 83 units: OpenAQ
IN-DEL-NCR and IN-MUM reached the 25-location cap; Sentinel-2 scene search
reached its 28-item cap; and GFW fishing effort for IN-MUM returned an
unverified empty result. Their watermarks were not advanced. The successful
Airflow ingestion task is not evidence that these sources were complete.

For 2025-11-20–2026-12-05, 55 Bronze chunks per AOI were verified against
the expected 381 days per current OpenAQ station. A descriptive join used
valid PM Silver rows:

| AOI | Current stations | AOD station-days | Valid AOD station-days | PM2.5 paired station-days: unknown / monitor-true / monitor-false |
|---|---:|---:|---:|---:|
| IN-DEL-NCR | 121 | 46,101 | 33,600 | 3,158 / 22 / 0 |
| IN-MUM | 51 | 19,431 | 11,876 | 3,104 / 21 / 0 |
| IN-PB-HR | 215 | 81,915 | 64,054 | 0 / 6,744 / 0 |
| AOI-DXB | 16 | 6,096 | 5,428 | 2,637 / 0 / 39 |
| AOI-NEM | 1 | 381 | 328 | 249 / 0 / 4 |

All pairs have **unknown historical coordinate validity**. Station-day counts
are not independent AOI-days or certified reference-grade sites; the owner
gate was not evaluated. Detailed monthly PM2.5 and PM10 results and
missingness are in the [station-pair profile](./2026-12-06-station-aod-pm-profile.json).

## Manual standard batch outcome (2026-12-06)

The Airflow DAG and all of its tasks completed successfully, including Gold,
serving, BI refresh and finalization. The authoritative batch metadata records
the overall run as **PARTIAL**, not complete, because of the ingestion outcomes
described above:

| Metadata stage | Status | Recorded units | Recorded rows |
|---|---|---:|---:|
| Ingestion | PARTIAL | 83 | 59,068 |
| Transformation | SUCCESS | 22 | 1,687,125 |
| Serving | SUCCESS | 16 | 16,010 |
| BI | SUCCESS | - | 0 |

The BI status records successful execution of its refresh task; it does not
establish that a dashboard was independently inspected. The serving dbt run
built 16 models, and its separate test invocation passed 129 tests with no
warnings, errors or skips. The serving lineage table records the run invocation
as `complete` (16 expected and 16 successful models), and the test invocation
as `non_build`. The manifest's Git SHA and Gold snapshot timestamp are null,
so these records do not establish immutable Gold identity or authoritative
Bronze-to-Feast lineage.

The station-buffer profile and METAR candidate analysis are separate
experimental paths, not outputs of this standard batch. No blocked Feast views
were materialized and no model training was run. Historical station-coordinate
validity, PM instrument-grade approval, dust observation completeness and the
exact target horizon, reviewed thermal baselines and OISST semantics, and
authoritative Feast lineage remain unresolved.
