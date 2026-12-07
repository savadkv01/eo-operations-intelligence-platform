# DG-5 thermal baseline contract

## Status and scope

The Gold writer does **not** load or publish a thermal baseline. Attributed
LST/SST without an explicitly supplied reviewed artifact and per-day decision
times still fails closed. No baseline has been acquired, independently
validated, or approved. OISST ingestion remains disabled: null `ice` semantics
and land/ice exclusion are unverified. Synthetic unit-test data are not an
operational climatology.

## Design and decisions

| Decision | Specification | Rationale and trade-off |
|---|---|---|
| Independent period | LST 2003–2022; SST 1991–2020, inclusive. | Fixed ahead of evaluation; historical days within or before the period cannot use this baseline. |
| Calendar | Month/day mapped to leap year 2000, with 366 bins. March 1 is always 61; February 29 is 60. | Avoids shifting March–December between leap and non-leap years. Non-leap years contribute no February 29 observation. |
| Window | Circular ±7 bins inclusive, including year-end wrap; equal weight per available valid AOI-day. | A 15-bin window smooths seasonal variability. The absent leap-day sample in non-leap years is not interpolated. |
| Statistics | Arithmetic mean and sample standard deviation of daily AOI means; distinct contributing calendar years and observation count recorded. | Simple, reproducible AOI-scale statistic, not a pixel-weighted climatology. |
| Completeness | Every baseline year contributes at least one valid observation to each window; duplicate AOI-days and invalid values are rejected. | A conservative minimum, **not** evidence of representative coverage or scientific fitness. |
| Availability | Every baseline observation must be available no earlier than the end of its UTC day and no later than the snapshot cutoff. Review follows cutoff; publication follows review. Baseline publication must be no later than the beginning of each evaluation day. | Conservative day-grain rule; a baseline published later during that day is not eligible even if a decision is later. |
| Evaluation | Day must be strictly after period end; every thermal input is QA-valid, source-matched, available no earlier than end of observation day and no later than the explicit AOI/day decision time. | Prevents use of training-period observations, future revisions, or incomplete daily features. Actual source publication times must be preserved upstream. |
| Identity | Version, immutable input snapshot ID, source, period, window, calendar, statistics, review evidence reference and SHA-256 of the entire candidate are retained. The fact carries version, snapshot ID and candidate digest per measure. | A changed candidate requires a new review. A digest and a reviewer string are **not** authenticated approval or proof of provenance. |

Alternative leap-day interpolation and a 365-day climatology were rejected:
both add a synthetic assumption or shift the mapping. A same-input/evaluation
baseline was rejected because it leaks future and evaluation observations.
The fixed-period approach cannot support point-in-time evaluation before its
actual publication; a separately designed and approved historical baseline
would be needed for such dates.

## Offline contract

`prepare_thermal_baseline` accepts a separate, fixed-period AOI-day snapshot:
`aoi_key`, `date`, `measure`, `source`, `unit=degC`, `quality_flag=valid`,
numeric `value`, and timezone-aware `available_at`. It produces an **unapproved**
candidate with 366 rows. `candidate_sha256` computes its canonical content hash.
An external reviewer must independently verify source snapshot immutability,
QA, temporal provenance, spatial representation, coverage and scientific
fitness, then record reviewer, evidence reference, review and publication UTC
timestamps and the exact candidate digest. This repository does not authenticate
that review; trusted storage and authorization remain an integration requirement.

The pure `build_marts`/climate Gold interfaces accept reviewed artifacts and
explicit `(aoi_key, day) -> as_of` timestamps. Their dimension output contains
the 366 rows, period, version and lineage per AOI/measure. One version per
AOI/measure may be supplied in a call; ambiguous versions are rejected.
`run_gold_spark` deliberately supplies no artifacts or decision times and does
not persist the dimension. The connector-to-Silver mapping for source, QA and
true publication timestamp, trusted artifact loading, immutable persistence,
as-of decision-time selection, and downstream lineage propagation are not yet
integrated. Do not treat this interface as an authorized production release.

## Risks and required integration

* The daily-mean aggregation assumes consistent AOI geometry, sampling scale,
  source processing and QA across snapshot and evaluation; review these before
  promoting an artifact. Spatial attribution is currently bbox-centroid based.
* The completeness floor does not establish sufficient valid-pixel coverage,
  annual balance, acquisition density or absence of retrospective revisions.
  Domain owners must set and verify scientific coverage thresholds beforehand.
* The design does not implement the plan's server-side GEE climatology
  computation. Acquisition, reproducible source snapshots and validation are
  still required; no dataset or climatology is fabricated here.
* Resolve OISST ice/land masks from authoritative source evidence and validate
  coastal/marine scope before implementing SST acquisition. LST remains
  subject to source QA and Gold's independent-baseline gate.
* A later integration must explicitly establish trusted reviewer identity,
  prevent mutable or forged artifacts, define version selection and persist
  lineage through serving before authorizing any thermal feature or forecast.

**Glossary:** *candidate* is an unapproved calculated baseline; *snapshot* is
the immutable independent source dataset; *as-of* is the decision timestamp;
*publication* is the first time a reviewed baseline was available for use.
