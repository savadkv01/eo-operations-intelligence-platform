# Power BI Desktop Reporting Client

## Scope and Architecture

An explicitly approved **proprietary Desktop-client exception** alongside the
existing open-source platform. Superset remains available and unchanged. This
is a translation of implemented Superset assets, not an expansion into another
platform phase and not a migration of the hosted BI service.

The [project entry point](./SpaceMission.pbip) opens one local report with
**12 translated dashboard/tab pages**, **9 analytics-extension pages**
(descriptive, diagnostic, predictive, and operations), plus **one data-status
page**. The translated pages represent all **6 implemented dashboards**,
**41 unique source charts**, and **43 chart placements**; two source charts are
reused on other pages.

```mermaid
flowchart LR
    Assets["Versioned Superset YAML and certified SQL"] --> Builder["build_report.py"]
    Serving["Read-only serving DuckDB"] --> Builder
    Ops["Postgres metadata: watermarks and run logs (docker exec, read-only)"] --> Builder
    Catalog["powerbi_analytics.py: AX measures and page specs"] --> Builder
    Builder --> CSV["Git-ignored certified CSV snapshots"]
    Builder --> PBIP["Versioned PBIP / PBIR / semantic model"]
    CSV --> Desktop["Power BI Desktop Import"]
    PBIP --> Desktop
    Desktop --> PBIX["Optional local PBIX"]
```

Certified dataset SQL is executed unchanged. DuckDB is attached as
`serving_products` to avoid the existing `serving.duckdb` catalog/schema name
collision. Existing SQL aggregate expressions are translated into equivalent
DAX aggregations; their original SQL is retained in measure descriptions and
annotations. The translated pages introduce no new business KPI definitions;
the separately labelled analytics extension is described below.

## Coverage

| Superset dashboard | Power BI report pages |
| --- | --- |
| Executive | Overview; Details |
| Earth Observation | Overview; Details |
| Imagery & Catalog Quality | Overview |
| Air Quality & Dust | Air Quality; Dust; Details |
| Climate Indicators | Temperature & Water; Vegetation & Land; Details |
| Weather, real climate data | Overview |
| Additional operational information | Data status: row counts, availability, date coverage, export timestamp |

[coverage.json](./coverage.json) maps every chart placement to its source YAML,
dataset, report page, visual type, and any visual substitution.

## Analytics Extension

The analytics extension is defined declaratively in
[powerbi_analytics.py](./powerbi_analytics.py) and rendered by the same
builder. It sits on top of the certified layer and is **not** a Superset
translation:

- Every extension measure is prefixed **`AX`** and annotated `AnalyticsExtension`.
  Its description states that it is not a certified KPI.
- Statistics are composed from the existing certified `KPI` measures wherever possible.
  For example, PM2.5 projections fit `[KPI air_quality_daily - mean_pm25]`,
  so the source averaging semantics are retained.
- The builder fails if a measure references an undefined `KPI`/`AX` measure or
  if a page references an unknown column. Pages whose tables are absent, such as
  the operations pages under `--skip-operations`, are skipped with a warning.
- Each page starts with a header text box describing its purpose and limitations.

| Page | Analytics type | Content |
| --- | --- | --- |
| Descriptive - Wildfire & thermal activity | Descriptive | Detection, AOI-day, severity, persistence and FRP cards; monthly detections by region; severity mix; AOI ranking/profile; AOI x month heat table |
| Descriptive - Air quality & aerosols | Descriptive | PM2.5/PM10 and AOD monthly trends; AQI-band and aerosol-type composition; exceedance and AOD rankings by AOI |
| Descriptive - Climate, land & maritime | Descriptive | NDWI surface-water and NDVI trends by AOI; NDVI health mix; flood-day rate; maritime fishing hours and SAR detections |
| Diagnostic - Drivers & correlations | Diagnostic | Pearson r (wind vs AOD, PM2.5 vs PM10, detections vs FRP); supporting scatter plots; AQI and severity composition |
| Predictive - Wildfire outlook | Predictive | Observed, 7-day average and 30-day trend projection with approximate 95% band; trend direction, R2, slope; AOI outlook and z-score anomaly watchlist |
| Predictive - Air quality & aerosol outlook | Predictive | Same method for PM2.5 and AOD |
| Predictive - Climate & vegetation outlook | Predictive | Same method for NDWI and NDVI (LST/SST columns are not yet populated upstream, so they are not projected) |
| Operations - Ingestion watermarks & source freshness | Operational | **Latest ingestion per source** from `metadata.pipeline_watermark`; SLA freshness; lag vs SLA; per-unit watermark detail with the last attempt and error; run-log latest-per-source view including non-watermarked and legacy sources |
| Operations - Pipeline run health | Operational | Runs, unit executions, success rate, failures, rows processed, P95 duration; executions by date/status; stage x status; failed/partial execution log |

### Ingestion Watermarks and Freshness

The builder exports three operational snapshots from the platform Postgres
`metadata` schema. Postgres is not published to the host, so it reads them with
`docker exec <container> psql` using a single read-only `COPY (SELECT ...)` per table:

| Snapshot | Source | Grain |
| --- | --- | --- |
| `IngestionWatermark` | `metadata.pipeline_watermark` joined to the latest `*_run_detail` attempt | One row per watermarked pipeline unit, such as `FIRMS:AREA:MENA` |
| `PipelineRunDetail` | Union of `metadata.{ingestion,transformation,serving,bi,streaming}_run_detail` | One row per unit execution |
| `PipelineRun` | Union of the matching stage header tables | One row per stage run |

| Field | Definition |
| --- | --- |
| `last_window_end` | Last data date successfully ingested (watermark high-water mark) |
| `last_successful_utc` | UTC time the watermark last advanced |
| `data_lag_days` | Export date (UTC) minus `last_window_end` |
| `expected_lag_days` | Assumed source SLA (see below) |
| `freshness_status` | `ON TIME` when lag <= SLA; `LATE` when lag <= 2 x SLA; `STALE` otherwise; `NO SLA` when no SLA is defined |
| `last_attempt_*` | Most recent logged attempt for that unit, including failures that did not advance the watermark |
| `as_of_utc` | Export timestamp; freshness is evaluated at this instant, not at Desktop refresh |

**SLA assumptions** (maximum acceptable data lag in days, derived from provider
publication latency; adjust `SOURCE_SLA_DAYS` when operational agreements exist):

| Source | FIRMS | POWER | OPENAQ | MODIS_AOD | TROPOMI | GFW_4WINGS | SENTINELHUB_STATS |
| --- | --- | --- | --- | --- | --- | --- | --- |
| SLA days | 1 | 2 | 2 | 2 | 3 | 5 | 6 |

### Predictive Method

The ML outputs in the repository are examples and the model configuration is
disabled, so no ML scores are reported. The predictive pages use a transparent
statistical baseline evaluated entirely in DAX:

1. Take the last **90 calendar days** up to the latest observed date for the
   current slicer selection. Only observed days are used; AOI-days without
   observations are not treated as zero, except for wildfire, where the source
   publishes explicit zero rows.
2. Fit ordinary least squares (OLS) on day index, requiring at least
   **14 observed points**.
3. Project **30 days** ahead. The approximate 95% band is `+/- 1.96 x residual
   standard error`. Non-negative metrics are clipped at zero.
4. Report the following:
   - Slope, R2 and trend direction (`Rising`/`Falling` only when R2 >= 0.05
     and the fitted 30-day change is at least 5% of the mean).
   - Next-7-day projection.
   - Last 30 days vs the prior 30 days.
   - The z-score of the latest value against the preceding 90 days, where
     |z| >= 2 is flagged as an anomaly.

The report date table extends **30 days beyond the export date** to host the
projection. Certified measures are blank on future dates, so translated charts
are unaffected, but date slicers show those future dates.

## Open in Power BI Desktop

1. Open [SpaceMission.pbip](./SpaceMission.pbip) in the installed Power BI Desktop.
   If Desktop requests it, enable **Power BI Project (.pbip) save option** under
   **File > Options and settings > Options > Preview features**, then restart.
2. Select **Home > Refresh** to import the local snapshots. The source project
   does not include a pre-populated Power BI engine cache.
3. If prompted, configure the local file source's privacy level appropriately
   (normally **Private**). Do not disable privacy safeguards.
4. Inspect **Data status - local snapshot** before interpreting empty visuals.
5. Use date/AOI slicers and the Filters pane to explore the dashboard pages.

`SnapshotFolder` is a Power Query text parameter pointing to this checkout's
absolute `data` folder. If the checkout moves, change it through **Transform
data > Manage Parameters**, or rebuild the project at the new location.

## Refresh Data Without Overwriting Report Edits

Run from the repository root in PowerShell:

```powershell
# First-time dependency setup only
.\.venv\Scripts\python.exe -m pip install -r bi\powerbi\requirements.txt

# After the existing serving build has completed and local MinIO is available
.\.venv\Scripts\python.exe bi\powerbi\build_report.py --refresh-only
```

Then select **Home > Refresh** in Desktop. Do not run a Power BI refresh while
the exporter is replacing the CSV files.

- The exporter reads the existing serving database; it does not build or modify it.
- `--database` overrides the serving DuckDB location.
- Operational snapshots are read from the running Postgres container
  (`--postgres-container`, default `space-platform-postgres-1`). Docker and the
  container must be running; an export failure aborts the build.
  `--skip-operations` builds without them, and the two operations pages are
  then omitted. Adding or removing operational tables changes the model, so a
  full rebuild is needed rather than `--refresh-only`.
- A failed query aborts export; unavailable datasets are not silently replaced
  with empty data. A successfully queried zero-row source is explicitly marked
  **EMPTY SOURCE**, with a console warning.
- All datasets are extracted into a staging directory before publication.
  Individual files are replaced after successful extraction; this is not a
  cross-file transaction, so Desktop refresh must be coordinated.
- Schema or Superset-definition changes require a rebuild, preventing an old
  semantic model from silently consuming a new contract.

## Rebuild From Superset

Close the project in Desktop before rebuilding:

```powershell
.\.venv\Scripts\python.exe bi\powerbi\build_report.py
```

**A rebuild overwrites generated report and semantic-model definitions.** Save
intentional Desktop edits separately before running it. A rebuild is appropriate
when Superset assets change; `--refresh-only` is appropriate when only data changes.
The generated project should be rebuilt after dashboards or charts are removed
upstream so its report pages and semantic model match the current source assets.

## Save as PBIX

After a successful Desktop refresh:

1. Select **File > Save As**.
2. Choose **Power BI file (*.pbix)**.
3. Save locally, for example as `SpaceMission.pbix` in this folder.

PBIX files and Desktop's `.pbi` cache are ignored by Git because they may contain
imported data. Keep the PBIP, report definitions, semantic model, and source
manifests under version control. Saving a PBIX is a Desktop operation; renaming
a PBIP or JSON file does not produce a valid PBIX.

## Behavioral Differences and Risks

| Area | Behavior and trade-off |
| --- | --- |
| Calendar heatmaps | Native month/day matrices replace both heatmap placements. Values are preserved; custom heatmap colouring is not implemented. |
| Time defaults | Source last-30/90-day windows become explicit UTC bounds fixed when the report is built. They do not slide on snapshot-only refresh. Edit/remove the page filter to widen the window or roll it forward. |
| Date controls | The common date table filters date-bearing products. |
| AOI controls | Slicers target the dataset declared in the source native filter. They are not automatically propagated to unrelated products. |
| Detail tables | Native Power BI table interaction replaces Superset-specific pagination and row limits; full certified snapshots are available. Identical duplicate raw rows can be grouped by native tables. |
| Multi-table interaction | A shared date table is provided; no speculative cross-product joins or new business relationships are added. |
| Metrics | Existing means, ratios, and counts retain source aggregation semantics, including source averaging of daily means. Do not substitute different weighted formulas locally. |
| Security | Local snapshots and report files expose the included datasets to anyone with file access. Superset roles, RLS, and audit enforcement are **not** carried over. This is not a role-restricted sharing artifact. |
| Scheduling | Manual snapshot export plus Desktop refresh; no cloud gateway, automated subscriptions, or alert migration is configured. |
| Laptop memory | Power BI imports another copy of selected data. Current snapshots are small; large future products require bounded/aggregated serving contracts. |
| Public sharing | No publication is configured. Do not upload raw snapshots or report files without reviewing data access and licensing requirements. |
| Projections | Linear trend extrapolation is a baseline, not a forecast model. It ignores seasonality, autocorrelation and parameter uncertainty, so the band is narrower than the true uncertainty. Treat it as a directional indicator only. |
| Correlations | Pearson r describes association across the filtered AOI-days. It does not imply causation and is sensitive to outliers and mixed AOIs. |
| Freshness | Freshness and lag are computed at export time against Postgres `now()`. They become outdated until the next export, and a Desktop refresh alone does not update them. |
| SLA thresholds | The SLA thresholds are assumptions, not agreed operational targets. |
| Operational metadata | Run-log error messages are truncated to 300 characters and included in local snapshots. Review them before sharing. |

## Decisions and Alternatives

| Decision | Rationale | Alternative and trade-off |
| --- | --- | --- |
| Local CSV Import | Uses Desktop's built-in file connector; no new ODBC driver; Desktop does not hold the serving file open | DuckDB ODBC avoids export files but adds driver setup and write/read locking coordination |
| PBIP with PBIR and TMSL model | Text-based assets support Git review; Desktop can open and save to PBIX | PBIX alone is convenient but binary and may embed data |
| Native visuals | No custom-visual installation or external map service | Custom visuals could improve fidelity but add dependencies and review requirements |
| Superset remains authoritative | Reuses certified SQL, metric definitions, and dashboard structure | Independently authored reports may diverge and need separate governance |
| Desktop-only delivery | No paid hosted-service or gateway assumption | Hosted collaboration requires licensing, identity, RLS, gateway, and operations design |
| Separate `AX` analytics layer | Adds descriptive, diagnostic, predictive and operational depth without changing certified KPIs | Adding pages to Superset first keeps one authority, but delays Power BI-specific analysis |
| DAX OLS projection instead of ML scores | ML outputs are examples only; OLS is transparent, reproducible and needs no extra runtime | A served ML model gives better forecasts once training and monitoring are production-ready |
| Watermark export via `docker exec psql` | No published Postgres port, no new driver, and read-only `COPY` | Publishing the port with a Postgres connector allows live refresh, but exposes the database on the host and conflicts with other local Postgres instances |
| Freshness computed at export | Consistent snapshot semantics with the certified CSVs | DAX `NOW()` updates on refresh, but mixes snapshot data with refresh time |

## Validation and Acceptance

```powershell
.\.venv\Scripts\python.exe -m pytest bi\powerbi\tests -q
.\.venv\Scripts\python.exe bi\powerbi\validate_report.py
```

The validator fetches **public Microsoft schemas only**; it does not upload
project definitions or data. `--offline` validates references and coverage
without schema downloads.

| Acceptance measure | Target |
| --- | --- |
| Implemented dashboard coverage | 6 / 6 |
| Unique chart coverage | 41 / 41 |
| Chart placements | 43 |
| Certified datasets represented | 13 / 13 |
| Report pages | 12 translated pages + 9 analytics-extension pages + 1 data-status page |
| Operational snapshots | 3 (watermarks, unit executions, stage runs) |
| Analytics references | Every `AX` measure and page field resolves at build time |
| Silent missing-data substitutions | 0 |
| Source SQL mutation | 0 |
| Runtime acceptance | Desktop opens project, refreshes successfully, and renders all pages without errors |

Schema validation and unit tests do not alone prove Desktop rendering or DAX
engine parity. Inspect the refreshed report before sharing or relying on it.

### Verified in Power BI Desktop 2.160 (analytics extension)

- The project opened, and a full refresh loaded all tables, including 79
  watermark units, 1,901 unit executions and 98 pipeline runs.
- Every query-bound visual on all 22 pages (182) was translated from its PBIR
  `queryState` and the page and visual filters into DAX. Each query ran against
  Desktop's local Analysis Services engine: **0 errors**, 175 returned data, and
  7 are blank by design.
- The 7 blank visuals are on the translated pages and reflect source data, not
  report defects:
  - LST, LST anomaly, SST and tree-cover columns are 100% null in
    `climate_indicator_daily` and `climate_daily`.
  - `aoi_validation` has no events inside the 30-day window; its latest
    event is in 2024.
- Defects found and fixed during verification:
  - Timestamp-with-time-zone values were exported with the local offset,
    which Power Query rejects. They are now normalised to naive UTC.
  - The DAX variable `LastDate` collided with the `LASTDATE` function, and
    `Relative` is a reserved keyword. They are renamed to `LastObserved` and
    `RelChange`.
  - Stale hash-named visual folders survived rebuilds; they are now pruned.
  - Persistent heat share used the wrong denominator. `detections` excludes
    persistent sources (D-03), so the share is now
    persistent / (persistent + detections): 69.4%.
- Spot-checked values:
  - Watermarks: 7 sources, 79 units, 100% on time, 0 failed last attempts.
  - Run health: 98.7% execution success rate.
  - Diagnostics: PM2.5 vs PM10 r = 0.94.
  - Trend outlooks: PM2.5 Rising, NDVI Falling.

### Previously verified in the installed Desktop

The following baseline evidence describes the pre-realignment report and is not
acceptance evidence for the current six-dashboard scope.

- **14 focused tests passed** and **94 project files passed Microsoft schema validation**.
- The project opened after correcting model-wide measure-name uniqueness.
- Desktop imported the snapshots; all **49 generated measures** matched the
  original Superset SQL evaluated on the same snapshots, with numeric tolerance
  of `1e-10`.
- All **16 page tabs** were selected in Desktop; accessibility checks detected
  no data-loading or visual-rendering error messages. The Executive canvas was
  also inspected visually.
- Null-valued KPIs were retained rather than substituted with invented values.
- A PBIX has not been generated; use the Desktop save instructions above.

## Glossary

| Term | Meaning |
| --- | --- |
| PBIP | Power BI project entry point referencing text-based report/model definitions |
| PBIR | Power BI report definition format |
| TMSL | Tabular Model Scripting Language; JSON semantic-model definition |
| PBIX | Desktop report file that can embed imported data |
| Snapshot | Point-in-time local export of a certified dataset |
| DAX | Power BI's expression language; used here to preserve source aggregate semantics |
| RLS | Row-level security; not inherited by this local report |
| AOI | Area of interest |
| AX measure | Analytics-extension measure; derived and not a certified KPI |
| Watermark | Persisted high-water mark of the last successfully ingested data window per pipeline unit |
| Data lag | Days between the export date and the watermark's last window end |
| SLA | Assumed maximum acceptable data lag per source |
| OLS | Ordinary least squares linear regression |
| R2 | Share of variance explained by the linear fit (0-1) |
| z-score | Number of standard deviations the latest value is from its trailing 90-day mean |
