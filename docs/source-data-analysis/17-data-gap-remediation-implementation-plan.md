# 17 — Data Gap Remediation and ML Readiness Plan

## 1. Purpose and release decision

This plan sequences the data work needed to close the gaps found in the
2026-11-21 serving snapshot before affected products are used for model training
or operational decisions. It supplements the broader
[data-analysis readiness plan](./15-data-analysis-readiness-implementation-plan.md)
with measured Phase 13b evidence and the current source/pipeline implementation.

**Decision:** begin remediation planning now, but keep Phase 14b model training
and promotion gated on target-specific data readiness. The plan does not
authorize Phase 14 implementation or feature promotion. Execute each work
package under its applicable phase prompt and retain existing readiness gates
until its exit evidence is reviewed.

This document records a plan only. No source, pipeline, feature, or readiness
configuration changes are included in this plan deliverable.

## 2. Evidence baseline

The figures below are a timestamped snapshot, not continuing freshness
guarantees. Methods and domain caveats are recorded in the
[full serving data analysis](../validation/2026-11-21-full-data-analysis.md)
and [Phase 13b refresh evidence](../feature-store/climate.md).

| Gap | Observed baseline | Consequence |
|---|---|---|
| India AOD freshness | All four India dust AOIs last have observations dated 2026-11-15; the six UAE-Gulf dust AOIs reach 2026-11-18. The target for dust is 96 hours. | Indian dust features are stale; a passing aggregate pipeline status does not establish per-source success. |
| Scheduled AOD coverage | The daily MODIS AOD DAG selects UAE-Gulf AOIs. India AOIs are listed in the regional plan, but the broad regional batch DAG is manual-triggered. | Routine Indian freshness depends on a separate manually triggered path or other verified schedule. |
| AOD/PM training overlap | Exact AOI/date joins yield 637 rows with PM2.5: 344 for AOI-DXB and 293 for IN-DEL-NCR. PM10 has 293 joined rows for IN-DEL-NCR and none for AOI-DXB. | AOD-to-PM training is currently limited to two AOIs for PM2.5 and one for PM10; this does not demonstrate regional generalization. |
| Dust-event labels | Four of 3,536 dust rows have a positive product `dust_flag`. The event flag is a derived rule, not an independent event reference label. | Insufficient evidence for a reliable supervised 6–48-hour forecast; using a feature-derived flag as the target risks circular validation. |
| EVI | Zero EVI values in 539 vegetation rows. The active Sentinel-2 index connector supports NDVI, NDWI, and NBR; the regional driver requests NDVI and NDWI. | EVI is unavailable by implementation, not a null field that can be repaired by a Gold rebuild alone. |
| LST/SST | Zero LST and SST values across 843 climate-indicator rows. The transformation accepts these inputs, but the current Landsat connector fetches scene metadata rather than temperature measurements; no active SST measurement connector is identified. | Temperature and anomaly products are blocked. Existing design documentation overstates current source availability and must be reconciled with implementation. |
| Run provenance | The separate 12-month backfill audit passed, and manual Gold/serving refreshes succeeded, but the manual refresh is not linked to the failed Airflow run's metadata. | Data and model results cannot yet be traced end-to-end through one orchestrated run record. |

## 3. Remediation principles

1. Preserve raw provenance, native units, acquisition time, and source quality
   metadata. Never synthesize measurements to fill a product gap.
2. Keep `not evaluated`, `inconclusive`, `missing`, and measured negative
   outcomes distinct.
3. Keep the 96-hour dust freshness target and current publication restrictions;
   do not relax gates to make a product pass.
4. Require per-source, per-AOI evidence. A DAG or stage marked successful is
   not sufficient when individual source calls can fail or return no records.
5. Use free/open sources and the existing Docker/16-GB environment. Bound
   AOI/date requests and avoid downloading full raster archives when AOI
   statistics satisfy the analytical question.
6. Require domain-owner review for target definitions, label validity,
   acceptance thresholds, and any change from exploratory or restricted use.

## 4. Work packages

| ID / priority | Scope | Dependencies | Exit evidence |
|---|---|---|---|
| **DG-0 — Run lineage and source-result gates (P0)** | Give manual backfills and downstream refreshes a traceable run identifier. Record parent/run IDs, state-manifest paths, source/AOI/date/chunk, batch ID, rows, observed time bounds, caps, coverage notes, and errors. Ensure per-source failures and unexpected zero-row outputs are visible to the release gate even when an orchestration stage completes. Reconcile the stale `RUNNING` metadata record only after verifying its actual terminal state. | None | A single run identifier links backfill evidence through Silver, Gold, serving, and Feast refresh; per-source failures and zero/empty outcomes are queryable and are not represented as full success. |
| **DG-1 — Scheduled India AOD freshness (P0)** | Add the four configured India AOD AOIs to a verified daily ingestion path. Preserve the bounded late-arrival re-query, MAIAC QA mask, and Silver natural-key deduplication. Keep the UAE-Gulf path unchanged. Verify per-AOI source results, valid-pixel coverage, and latest observation date; if the source has no qualifying granule, report that explicitly rather than backdating or filling it. Rebuild Silver/Gold/serving/Feast only after source evidence is available. | DG-0 instrumentation is preferred so the scheduled result is diagnosable. | Each in-scope AOI is within the existing 96-hour target, or has an explicit, evidence-backed unavailable/stale status; the live API reports the same state after refresh. No source-level errors are hidden by an aggregate success status. |
| **DG-2 — OpenAQ coverage and AOD/PM calibration eligibility (P0 for Phase 14b)** | Profile paired AOD and ground PM by AOI/date, parameter, units, station count, validity flags, and ingestion caps. Establish whether the target is PM concentration or AQI; do not mix these semantics. Determine whether additional eligible OpenAQ stations/sensors exist in configured AOIs before changing request caps or AOI coverage. If coverage remains limited, scope the experiment to observed PM2.5 at the supported AOIs and explicitly exclude unsupported PM10/regions. Define minimum sample/site coverage and evaluation gates with the domain owner before training. | DG-0; source and target semantics reviewed. | A versioned profile reports denominators, pair counts, missingness, units, and station coverage. Any proposed training set passes an agreed minimum-coverage gate and supports a leakage-safe chronological evaluation; unsupported regions/measures remain blocked. |
| **DG-3 — Independent dust-event labels (P0 for dust forecasting)** | Establish a future-event target for the specified 6–48-hour horizon from independent observations or domain-reviewed event annotations. Evaluate whether a longer, source-backed history increases positive-event coverage. Keep aerosol load, dust event, and transport as separate concepts. Do not treat `dust_flag` or a transport rule derived from AOD/wind as ground truth for a model using those same inputs. Version the label source, horizon, event matching, and uncertainty. | DG-0; label source and target approved by the domain owner. | Independent labels have sufficient positive cases and temporal/AOI coverage for the agreed train/validation/test strategy. If this evidence cannot be obtained, the forecast use case remains blocked or is formally descoped; no synthetic positives are created. |
| **DG-4 — EVI acquisition and lineage (P1; conditional on vegetation use)** | Extend the existing GEE Sentinel-2 path to calculate EVI from its required reflectance bands, apply the approved cloud/quality mask, and route the result through Bronze/Silver/Gold/serving. Add EVI to the AOI/date ingestion plan only for AOIs with a defined vegetation question. Preserve scene dates and valid-pixel fraction; do not fill non-acquisition days. Backfill a bounded, reproducible date range. | Source access and formula/quality contract confirmed. | Real, provenance-backed EVI rows exist for the selected AOIs/dates; tests verify formula, bounds, masks, grain, and sparse-date behavior. Product coverage is measured and readiness remains restricted until owner review. |
| **DG-5 — LST/SST source implementation and baselines (P2; conditional on climate use)** | First reconcile design documents with the active connector inventory. For LST and SST separately, verify a free/open source, access rights, temporal/spatial resolution, quality metadata, and AOI coverage before implementation. Candidate families in existing design documents include MODIS/Landsat thermal observations and NOAA OISST; these are candidates, not evidence that the platform currently ingests them. Implement only sources that pass this review. Define unit conversion, quality filtering, aggregation, and a multi-year anomaly baseline before publishing anomalies. If a source or baseline is not justified, retain the affected indicators as blocked and correct the documentation. | Source feasibility and domain meaning reviewed; no dependency for the PM-only scope of Phase 14b. | LST/SST measurements have tested lineage, units, quality, and coverage. Anomaly features use an approved, reproducible baseline and are not inferred from the same short window used for evaluation. Otherwise, source and use case are explicitly marked unavailable/deferred. |
| **DG-6 — Rebuild, readiness review, and handoff (P0)** | After the applicable upstream packages pass, run the bounded Bronze-to-Silver-to-Gold-to-serving-to-Feast path. Recompute per-AOI freshness, source and feature completeness, AOD/PM joins, dust label distributions, quality/drift results, and API responses. Update readiness only from measured evidence; keep unrelated blocked/restricted products unchanged. Attach the end-to-end run evidence to DG-0 lineage. | Applicable DG-0 through DG-5 packages. | Reproducible run evidence, focused tests, source-to-serving reconciliation, and domain review are complete. Readiness status and documentation match the measured result; no promotion occurs solely because a pipeline or test suite passed. |

## 5. Execution sequence and decision gates

1. **Instrument before relying on refreshes:** complete DG-0, then verify the
   source-level outcomes of a bounded regional run.
2. **Restore freshness:** complete DG-1 and confirm the Indian AOIs meet the
   existing target or are explicitly unavailable at source.
3. **Decide whether each Phase 14b target is supportable:** complete DG-2 and
   DG-3 before training. PM2.5 may be considered only as a site-scoped
   experiment if its approved coverage gate is met. Dust forecasting remains
   blocked without independent labels.
4. **Address optional climate measurements only for a selected use case:**
   implement DG-4 for vegetation use and DG-5 for temperature/anomaly use.
   Missing EVI/LST/SST is not a reason to synthesize features or to block an
   unrelated PM-only experiment.
5. **Rebuild and review:** complete DG-6 for each selected product set. Keep
   training artifacts, source snapshots, feature references, and evaluation
   splits tied to the same lineage.

No sample-size, coverage, or model-performance threshold is invented here.
Those gates must be agreed before training, based on the intended use and
domain-owner acceptance. A result that does not meet a gate remains exploratory
or blocked; it is not repaired by changing the threshold after observing the
result.

## 6. Risks and trade-offs

| Risk | Mitigation / trade-off |
|---|---|
| Upstream satellite retrieval latency or no valid pixels | A scheduled request cannot guarantee a measurement. Surface the latest qualifying observation and source availability separately; keep stale states visible. |
| More daily GEE calls | Keep requests AOI-bounded, use the existing rate limiter and bounded look-back, and measure runtime/resource use before expanding history. |
| Sparse OpenAQ stations and nonuniform pollutant coverage | Prefer a smaller, explicit site/parameter scope over imputing or claiming regional calibration. |
| Sparse/derived dust labels | Acquire independent evidence or defer supervised forecasting. More feature rows alone do not create more valid labels. |
| Short anomaly baseline | Delay anomaly claims until an approved multi-year baseline exists; a one-year refresh is not a climatology. |
| Pressure to clear readiness blockers | Retain restricted/blocked statuses until source, measurement, lineage, and domain gates pass. |

## 7. Out of scope

- Implementing Phase 14/14b training, inference, registry, monitoring, or model
  promotion.
- Adding synthetic measurements, imputed event labels, or fabricated coverage.
- Relaxing existing freshness, data-quality, or publication thresholds without
  explicit domain approval.
- Adding paid services, managed infrastructure, or full-raster processing that
  exceeds the project’s laptop/Docker constraints.

## 8. Glossary

| Term | Definition |
|---|---|
| AOD | Aerosol Optical Depth; a satellite-derived measure of atmospheric aerosol loading, not a direct ground PM measurement. |
| AOI | Area of Interest; a configured spatial analysis region. |
| Independent label | A target observation not derived from the same model input rule being evaluated. |
| Point-in-time join | Feature retrieval constrained to information available at the prediction timestamp. |
| Source freshness | Age of the latest qualifying source observation; distinct from ingestion or serving-build time. |
| `not evaluated` | Evidence or coverage is insufficient for a positive or negative determination. |
