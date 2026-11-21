# Full Serving Data Analysis (2026-11-21)

## 1. Executive summary

This assessment scanned all 13 analytical tables in the current `serving.duckdb`
snapshot: 11 serving products and two KPI aggregates, totaling **14,726 rows**.
The source file and its wildfire freshness evaluation were last updated at
**2026-11-21 20:45 +04**. The longest product date span is 2012-10-17 through
2026-11-21; most environmental products cover approximately one year.

The snapshot supports exploratory analysis of wildfire activity, particulate
air quality, dust/transport signals, flood indicators, vegetation indices,
maritime activity, vessel activity, and scene metadata. It is **not a uniformly
complete, certified 12-month dataset**:

- The Nov 21 Airflow run named `manual__2026-11-21_full_12m_backfill` was
  terminated during ingestion. Its master run failed and its own run metadata
  has no completed ingestion details. A separate resumable 12-month backfill
  was subsequently audited: 29 state files, 118/118 chunks `ok`, covering
  2025-11-20 through 2026-11-19; the Nov 14-19 top-up was checked separately
  against logs and Bronze objects.
- After that backfill, the corrected disk-backed fire Silver job completed with
  600,824 Bronze rows, 478,809 Silver rows, 122,015 duplicates, and zero
  quarantined rows. Gold completed and the persistent serving `dbt build`
  passed 16 models, 128 tests, and its on-run-start hook (`PASS=144`,
  `WARN=0`, `ERROR=0`). These direct refreshes were not linked to the failed
  Airflow run's metadata record.
- The batch DAG calls the standard rolling-window driver, whose date window is
  14 days; the run name alone does not establish a 12-month historical
  backfill. See [`batch_pipeline_dag.py`](../../pipelines/dags/batch_pipeline_dag.py)
  and [`run_full_batch_ingest.py`](../../ingestion/scripts/run_full_batch_ingest.py).
- The existing snapshot has current wildfire observations for INDIA and
  UAE-GULF, but its publication status is `exploratory`. US-LEGACY is stale and
  blocked.
- Material gaps remain in particulate completeness, flood evaluation,
  thermal-climate indicators, EVI, and maritime AIS/SAR matching.

**Decision:** the selected 12-month backfill coverage and downstream manual
refresh are verified. The resulting products remain suitable for exploratory
and engineering validation work, not certified environmental conclusions,
operational alerting, or ungated model training.

## 2. Scope and method

| Item | Scope |
|---|---|
| Data asset | `serving/dbt/serving.duckdb`, read-only |
| Analytical tables | All tables in the `serving` and `serving_agg` schemas |
| Records scanned | 14,726 across 13 analytical tables |
| Overall date span | 2012-10-17 to 2026-11-21 |
| Snapshot timestamp | File modification and wildfire freshness evaluation: 2026-11-21 20:45 +04 |
| Checks | Row counts, date bounds, status distributions, metric availability, regional aggregates, and AOI/date key uniqueness |

The reported table counts and aggregates are full scans of those materialized
tables. Seven AOI/day products were checked for duplicate `(aoi_key, date_key)`
keys; none were found. This is a serving-layer assessment, not a rescan of every
Bronze object, Silver file, source API response, or streaming message. A date
range indicates observed records, not continuous source coverage.

## 3. Pipeline provenance and coverage

| Run evidence | Observed result |
|---|---|
| Latest logged successful batch | `manual__2026-11-20_e2e_backfill__batch`, `SUCCESS` |
| Latest logged successful serving refresh | Same run, `SUCCESS`, 6,614 rows |
| Latest logged successful BI refresh | Same run, `SUCCESS`, 16 units |
| Nov 21 run | Master run `manual__2026-11-21_full_12m_backfill` failed; the child ingestion task received SIGTERM while waiting for the batch child. Downstream transformation, serving, and BI tasks were marked `upstream_failed`. |
| Nov 21 run detail | No completed ingestion or transformation detail rows; batch header remains `RUNNING` in metadata despite the Airflow task having failed. |
| Separate 12-month resumable backfill | 29 state files; 118/118 chunks `ok`; selected coverage 2025-11-20 through 2026-11-19. Nov 14-19 top-up coverage was verified from logs and Bronze objects. |
| Manual downstream refresh | Corrected fire Silver: 600,824 Bronze / 478,809 Silver / 122,015 deduplicated / 0 quarantined; Gold completed; serving dbt `PASS=144 WARN=0 ERROR=0`. |

The DuckDB snapshot was rebuilt by the manual downstream refresh at
2026-11-21 20:45 +04. It is newer than the latest metadata-recorded serving
refresh, and it is not attached to an Airflow run record. Treat this as a
**run-metadata provenance gap**, not as evidence that the interrupted Nov 21
Airflow DAG completed.

| Product | Rows | Observed date span | Interpretation |
|---|---:|---|---|
| `serving_wildfire_daily` | 5,126 | 2025-11-20 to 2026-11-21 | Annual regional daily/AOI coverage plus blocked legacy records |
| `serving_air_quality_daily` | 2,161 | 2022-04-11 to 2026-11-20 | Multi-year, sparse daily/AOI observations |
| `serving_dust_event_daily` | 3,536 | 2025-11-20 to 2026-11-18 | Regional daily/AOI product |
| `serving_climate_indicator_daily` | 843 | 2025-11-20 to 2026-11-19 | One-year date bounds, uneven regional observations |
| `serving_vegetation_health_daily` | 539 | 2025-11-20 to 2026-11-18 | NDVI available; EVI absent |
| `serving_flood_daily` | 488 | 2025-11-20 to 2026-11-19 | Includes non-evaluated AOI-days |
| `serving_maritime_activity_daily` | 132 | 2026-10-16 to 2026-11-17 | 33 observed dates; some provisional/unpublished data |
| `serving_scene_catalog` | 109 | 2024-01-23 to 2026-11-18 | 20 distinct acquisition dates |
| `serving_vessel_activity` | 127 | 2012-10-17 to 2026-11-19 | Demonstrator-level vessel records |
| `serving_aoi_validation` | 18 | No date key | Sparse trust/evidence summary |
| `serving_wildfire_freshness` | 3 | No date key | Regional freshness evaluation |
| `mv_kpi_climate_daily` | 791 | 2022-04-11 to 2026-11-20 | Daily regional climate/air-quality aggregates |
| `mv_kpi_platform_daily` | 853 | 2012-10-17 to 2026-11-21 | Daily regional platform aggregates |

## 4. Domain findings

### 4.1 Wildfire and thermal detections

For the annual window **2025-11-20 through 2026-11-21**, the platform KPI
aggregate reports:

| Region | Eligible fire detections | Persistent heat detections | Peak FRP (MW) | Freshness |
|---|---:|---:|---:|---|
| INDIA | 83,275 | 9,028 | 697.08 | Current; 8.8 hours at evaluation |
| UAE-GULF | 53,735 | 304,465 | 246.86 | Current; 16.7 hours at evaluation |
| US-LEGACY | 45 | 0 | 22.71 | Stale; 511.0 hours; publication blocked |

INDIA and UAE-GULF are marked `exploratory`, not certified. The raw daily
product includes **102 UAE-GULF detections** from AOIs with
`rollup_eligible = false`; those are excluded from the KPI rollup. This
reconciliation is consistent with the rollup eligibility contract. Consumers
must use the eligible KPI rather than summing overlapping/non-rollup AOI rows.
Persistent detections are repeated daily/AOI measures, not unique incidents.

### 4.2 Air quality

The annual window contains **2,094** air-quality rows across INDIA and
UAE-GULF. PM2.5 AQI is populated in 1,350 rows (**64.5%**); PM10 AQI is
populated in 706 (**33.7%**). In UAE-GULF, PM10 AQI is absent from all 1,007
annual rows; 40 UAE-GULF exceedance results are `inconclusive`. INDIA has
PM2.5 AQI in 709 of 1,087 rows and PM10 AQI in 706.

The annual climate KPI's mean daily PM2.5 AQI is **117.60 for INDIA** and
**104.94 for UAE-GULF**. These are aggregate indicators, not population-
weighted exposure estimates. Across the complete multi-year air-quality table,
the maximum reported PM2.5 and PM10 AQIs are 438 and 464, respectively.
Exceedance-positive counts represent evaluated product rows and must not be
interpreted as unique pollution episodes or population exposure.

### 4.3 Dust and transport

The dust product has **3,536** rows. All rows have AOD, wind speed, wind
direction, and valid-fraction values. Four rows are labeled as positive dust
events; 380 have positive transport status and 1,396 are inconclusive for
transport. The maximum AOD is **3.940** in INDIA and **1.580** in UAE-GULF.

The distinction between an AOD observation, a dust event, and a transport
assessment is material: low positive-event counts do not imply low aerosol
load when transport evaluation is inconclusive or event criteria are unmet.

### 4.4 Flood, thermal climate, and vegetation

| Product | Measured results | Readiness issue |
|---|---|---|
| Flood | 488 rows: 2 positive, 307 negative, 179 not evaluated; NDWI is populated in all rows. Both positive rows are in INDIA. | 36.7% of rows are not evaluated. A non-evaluated row is not a negative result. |
| Climate indicators | 843 rows: NDVI in 539, NDWI in 488, LST and SST in 0. | All 843 warming statuses are `not_evaluated`; thermal trend and warming conclusions are unsupported. |
| Vegetation health | 539 rows: NDVI and valid-pixel fraction in all rows; EVI in 0. Crop stress is positive in 32 INDIA rows and not evaluated in all 306 UAE-GULF rows. | EVI is unavailable; crop-stress coverage is regional and partial. |

The source measurements support NDVI/NDWI summaries where populated, but not
thermal climate indicators. The KPI aggregates report zero warming and
desertification days because those indicators are not evaluated, not because
the regions were shown to have no warming or desertification.

### 4.5 Maritime and vessel activity

- Maritime activity contains **132** AOI/day rows across four AOIs. Twenty
  rows are provisional. Fishing and presence are unpublished in four rows;
  SAR is marked measured in all 132.
- The maritime table sums to **18,067 SAR detections**, of which **9,649
  (53.4%)** are unmatched. The high unmatched share limits vessel-level
  interpretation and merits domain review.
- Vessel activity contains **127 distinct vessel keys**; 103 rows are flagged
  suspicious, and all 127 remain `pending` domain review. These records are
  investigative signals, not confirmed suspicious behavior.

### 4.6 Scene catalog and AOI validation

The scene catalog contains 109 unique, searchable scenes over 20 acquisition
dates, with mean cloud cover of **19.9%**. The 18 AOI validation records contain
one `corroborated`, 14 `no_signal`, two `signal_only`, and one `unconfirmed`
trust outcomes. The sample is too small to treat these counts as regional
validation rates.

## 5. Data quality assessment

| Check | Result | Consequence |
|---|---|---|
| Duplicate AOI/day keys in seven daily products | 0 duplicates | Serving grains are unique for the tested products. |
| Wildfire freshness | INDIA and UAE-GULF current; US-LEGACY stale and blocked | Keep publication gates enabled; exclude legacy region from current alerts. |
| Air-quality PM completeness | PM2.5 in 64.5% and PM10 in 33.7% of annual rows; UAE PM10 absent | Avoid cross-region PM10 comparisons and flag AQI completeness in consumers. |
| Flood evaluation | 179/488 rows not evaluated | Separate unknown coverage from a measured negative. |
| Thermal indicators | 0/843 LST and SST values | Do not publish warming/LST/SST conclusions from this snapshot. |
| Vegetation | EVI absent in all 539 rows; all UAE-GULF crop-stress rows not evaluated | Restrict crop-stress use to evaluated INDIA observations; do not impute EVI. |
| Maritime matching | 53.4% of SAR detections unmatched | Treat activity as provisional pending matching and domain acceptance. |
| Pipeline lineage | Current snapshot timestamp is newer than latest logged successful serving run | Reconcile snapshot creation with run metadata before certifying reproducibility. |

## 6. KPIs and decision use

| KPI | Observed value | Appropriate use |
|---|---:|---|
| Eligible annual wildfire detections | INDIA 83,275; UAE-GULF 53,735 | Exploratory regional monitoring with freshness and rollup filters |
| Annual mean daily PM2.5 AQI | INDIA 117.60; UAE-GULF 104.94 | Directional comparison only; preserve completeness and AQI-scheme metadata |
| Positive dust-event rows | 4/3,536 | Product status tracking, not evidence that dust exposure is rare |
| Positive flood rows | 2/488; 179 not evaluated | Triage of measured positives; no negative inference from unevaluated rows |
| NDVI availability | 539/539 vegetation rows | NDVI trend analysis where source cadence and valid-pixel coverage permit |
| SAR unmatched fraction | 53.4% | Data matching quality KPI; block vessel-level conclusions pending review |
| Scene searchability | 109/109 scenes | Catalog discovery and downstream scene selection |

These are platform-product KPIs, not safety, health, environmental compliance,
or mission assurance certifications.

## 7. Recommended actions

1. **Restore reproducible lineage:** link the verified state manifests and
   manual Gold/serving refresh to platform run metadata, repair the stale
   `RUNNING` batch metadata, and ensure the orchestration timeout accommodates
   the actual ingestion duration.
2. **Preserve backfill evidence:** the selected 12-month chunk coverage is
   verified; retain the state manifests and per-source coverage/cap evidence
   with future runs. The Nov 14-19 top-up was checked from logs and Bronze
   because it did not have complete dedicated state-file coverage.
3. **Keep publication gates:** wildfire remains exploratory; keep US-LEGACY
   blocked and preserve the distinction between current freshness and domain
   certification.
4. **Address measurement completeness:** prioritize UAE PM10, flood
   not-evaluated coverage, missing LST/SST, and EVI availability or explicitly
   retain those indicators as unavailable.
5. **Resolve maritime evidence quality:** investigate unmatched SAR detections,
   provisional records, and pending vessel-review statuses before operational
   use.
6. **Expose denominators and status:** dashboards and downstream models should
   show evaluated counts, missingness, freshness, and publication status
   alongside each metric.

The sequenced work packages and exit evidence for these remediations are in the
[Data Gap Remediation and ML Readiness Plan](../source-data-analysis/17-data-gap-remediation-implementation-plan.md).

## 8. Assumptions and limitations

- “Full data” means all rows in the current materialized serving and KPI
  tables, not every raw Bronze/Silver object or external source record.
- Source caps, delayed publication, AOI overlap, product-specific evaluation
  rules, and different date cadences constrain cross-domain comparisons.
- This is descriptive analysis. No causal inference, anomaly significance
  testing, uncertainty interval, or source-level completeness certification
  was performed.
- The interrupted Nov 21 Airflow run is not treated as successful; the
  separate resumable backfill is the evidence for the selected 12-month
  coverage. PostgreSQL run history does not link the 20:45 snapshot to that
  manual backfill/refresh.

## 9. Glossary

| Term | Definition |
|---|---|
| AOI | Area of Interest; a configured spatial analysis region |
| FRP | Fire Radiative Power, a satellite-derived estimate of fire radiative output |
| Inconclusive / not evaluated | The available evidence or coverage was insufficient to produce a positive or negative product result |
| Rollup eligible | AOI records allowed into regional aggregate KPIs under the configured overlap/rollup contract |
| Exploratory publication | Data is available for analysis but has not passed domain certification for operational claims |
| Snapshot provenance | Evidence linking a materialized data file to the pipeline run, code, inputs, and completion record that produced it |

## 10. Business questions answered

These questions align to the project's ranked Earth-observation and maritime
use cases in [`03-use-case-analysis.md`](../business/03-use-case-analysis.md)
and [`04-use-case-ranking.md`](../business/04-use-case-ranking.md). Answers
below use the 2025-11-20 through 2026-11-21 observation window where applicable.

| Business question | Answer from the current data | Confidence and decision use |
|---|---|---|
| **UC-15: Which areas should receive the most wildfire analyst attention?** | In eligible INDIA AOIs, **IN-PB-HR** has 44,559 detections across 345 active days (about 129/day), approximately **53.5%** of the INDIA eligible KPI total. **IN-ASSAM** has the highest observed peak FRP at **697.08 MW**, despite much lower total detections (14,134). | **Directional.** Use IN-PB-HR for volume triage and Assam for high-FRP case review. Detections are satellite observations, not unique confirmed fires or estimates of burned area. |
| **UC-15: Is there an obvious annual wildfire pattern for planning?** | The largest INDIA monthly total is **May 2026: 24,430** (29.3% of the annual regional KPI total). July-September together have 1,395, then activity rises to 10,079 in October and 8,888 in November 2026. UAE-GULF monthly totals are more even, with a May peak of 6,952. | **Exploratory.** This is one observation year, and November 2026 is partial. It suggests where to investigate seasonal staffing hypotheses, not a validated seasonal forecast. |
| **UC-15 / UC-28: Do wildfire detections coincide with high aerosol load?** | A same-day, region-level Pearson correlation between fire detections and mean AOD is weakly negative in INDIA (**r = -0.132**, 361 matched region-days) and near zero in UAE-GULF (**r = -0.022**, 364 days). | **Inconclusive.** Regional averages combine different AOI footprints and do not control for weather, source timing, or fire type. This does not establish that fires do or do not cause aerosol increases. |
| **UC-15: Where is particulate air-quality monitoring most actionable?** | **IN-DEL-NCR** has the highest annual mean PM2.5 AQI among monitored AOIs (**177.8** across 353 PM2.5-populated rows); 352 of its 366 product rows have a positive overall exceedance status. UAE-GULF's **AOI-AUH** has no PM2.5 AQI in the annual rows, while INDIA's **IN-PB-HR** has neither PM2.5 nor PM10 AQI populated. | **Directional, with material gaps.** Delhi is a reasonable monitoring-priority candidate. The exceedance status is not necessarily PM2.5-only, and missing measurements are not clean-air observations. Do not use this as a health advisory or population exposure estimate. |
| **UC-16: Did the data identify flood candidates that merit review?** | Two positive product flags occur in **IN-ASSAM**, on **2026-07-16** and **2026-07-21**. Neither is EMS-corroborated. Both have negative NDWI values (-0.549 and -0.525); reported water fractions are 2.1% and 3.5%, versus a 3.4% permanent-water fraction. | **Candidate-only; validate before action.** The status and water/NDWI measurements warrant review against the flood mask, baseline logic, imagery, and event reports. They do not prove inundation or impact. |
| **UC-17: Where does the platform show crop-stress signals?** | All **32 positive crop-stress rows** are in **IN-PB-HR**; the same AOI has 200 negative and one inconclusive row. All 306 UAE-GULF vegetation rows are not evaluated for crop stress. | **Directional for investigation only.** Prioritize Punjab-Haryana for agronomic review, but there are no yield, crop-calendar, or field labels to establish crop loss, lead time, or intervention value. |
| **UC-18 / UC-19: Where should maritime matching and analyst review start?** | **AOI-GULF** has the largest SAR volume (**11,296 detections**) and the highest large-area unmatched count (**6,537; 57.9%**). By comparison, IN-GUJ-COAST has 1,834 detections with 46.2% unmatched, and IN-MUM has 106 with 17.9% unmatched. | **Useful for data-quality triage, not enforcement.** AOI-GULF should be reviewed first to improve matching coverage. Unmatched SAR detections are not confirmed illegal fishing or suspicious vessels. |
| **UC-25: Can analysts discover usable imagery in the catalog?** | The catalog contains **109/109 searchable scenes** across 20 acquisition dates, with mean cloud cover of **19.9%**. The range is 0%-100%, so the average hides scenes that may be unsuitable for optical analysis. | **Partially answerable.** Metadata supports scene discovery and filtering; no analyst search logs, image-content review, or retrieval-time data are available to measure search success or productivity. |

## 11. Business decisions the current data cannot support

The questions below are central to the documented use cases and KPI catalog,
but the required outcome or ground-truth data is absent:

| Business question / KPI | Why it cannot be answered yet |
|---|---|
| What is the wildfire detection lead time, false-positive rate, response time, or burned-area accuracy? | No complete incident/perimeter ground truth, alert creation timestamps, or response/action records are joined to the detections. |
| What area or population was affected by either flood candidate? | No validated inundation polygon, affected-asset/population layer, damage report, or corroborating event record is joined. |
| How much crop yield was protected, or how early was stress detected? | The serving snapshot lacks yield outcomes, crop calendars, intervention records, and field-confirmed stress labels. |
| What share of suspicious vessel flags were true positives, and did they lead to enforcement action? | All 127 vessel records are pending domain review; the maritime table has provisional/unpublished records and a high unmatched SAR share, with no enforcement outcomes. |
| Did climate warming, desertification, or methane emissions increase? | LST and SST are absent from all climate-indicator rows; no validated methane concentration or emissions attribution is available in these serving products. |
| Did the catalog improve analyst productivity or search success? | Search/query logs, analyst feedback, retrieval latency, and duplicate-processing outcomes are not present in the analyzed tables. |
| What was the platform's business impact or ROI? | No response-cost, loss-avoidance, mission-cost, customer, or benefit-realization measures are joined to product use. |

The next step for these questions is to add or join the appropriate reference
data (incident and response logs, event labels, field/yield observations,
reviewed vessel outcomes, and analyst usage telemetry). Until then, report
measurement coverage and decision-status alongside every result, and do not
substitute proxy counts for business-outcome KPIs.
