"""Declarative catalog for the Power BI analytics extension.

The Superset translation in ``build_report.py`` stays authoritative for the
certified dashboards. This module adds clearly separated, locally governed
content on top of the same snapshots:

* operational snapshots of ingestion watermarks and pipeline run logs, read
  from the platform PostgreSQL ``metadata`` schema;
* ``AX``-prefixed measures (descriptive, diagnostic, and statistical
  projection measures) that reuse certified ``KPI`` measures where they exist;
* page specifications rendered by ``build_report.py``.

Nothing here writes files; the renderer owns all I/O.
"""

from __future__ import annotations

import csv
import io
import subprocess
from dataclasses import dataclass, field as dataclass_field
from typing import Any

FORECAST_HORIZON_DAYS = 30
HISTORY_DAYS = 90
DISPLAY_DAYS = 120
MIN_FIT_POINTS = 14
OPS_NULL = "__NULL__"

# Expected maximum data lag (days between the export date and the last
# successfully ingested window end) per watermarked source. Assumed from the
# provider publication latency documented in docs/source-data-analysis.
SOURCE_SLA_DAYS = {
    "FIRMS": 1,
    "POWER": 2,
    "OPENAQ": 2,
    "MODIS_AOD": 2,
    "TROPOMI": 3,
    "GFW_4WINGS": 5,
    "SENTINELHUB_STATS": 6,
}


def _utc(column: str) -> str:
    return f"to_char({column} AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS')"


def _bool(expression: str) -> str:
    return f"CASE WHEN ({expression}) THEN 'True' WHEN NOT ({expression}) THEN 'False' END"


def _error(column: str) -> str:
    return f"left(regexp_replace({column}, '\\s+', ' ', 'g'), 300)"


_STAGES = ("ingestion", "transformation", "serving", "bi", "streaming")
_UNIT_KEY = (
    "regexp_replace(COALESCE(details->>'watermark_unit', unit_name), "
    "':\\d{4}-\\d{2}-\\d{2}/\\d{4}-\\d{2}-\\d{2}$', '')"
)
_SLA_VALUES = ", ".join(f"('{source}', {days})" for source, days in sorted(SOURCE_SLA_DAYS.items()))

_WATERMARK_SQL = f"""
WITH sla(source, expected_lag_days) AS (VALUES {_SLA_VALUES}),
attempts AS (
    SELECT pipeline_name, unit_key, status, started_at, rows, error_message,
           row_number() OVER (PARTITION BY pipeline_name, unit_key ORDER BY started_at DESC) AS position
    FROM (
        SELECT 'ingestion' AS pipeline_name, {_UNIT_KEY} AS unit_key, status, started_at, rows, error_message
        FROM metadata.ingestion_run_detail
        UNION ALL
        SELECT 'streaming', {_UNIT_KEY}, status, started_at, rows, error_message
        FROM metadata.streaming_run_detail
    ) logged
),
totals AS (
    SELECT pipeline_name, unit_key, count(*) AS attempts,
           count(*) FILTER (WHERE status = 'FAILED') AS failed_attempts
    FROM attempts GROUP BY 1, 2
),
watermarks AS (
    SELECT w.*, split_part(w.unit_name, ':', 1) AS source,
           (now() AT TIME ZONE 'UTC')::date - w.last_window_end AS data_lag_days
    FROM metadata.pipeline_watermark w
)
SELECT w.pipeline_name, w.unit_name, w.source,
       NULLIF(substr(w.unit_name, length(w.source) + 2), '') AS scope,
       w.last_window_start, w.last_window_end,
       w.last_window_end - w.last_window_start + 1 AS window_days,
       w.last_run_id,
       {_utc('w.last_successful_at')} AS last_successful_utc,
       round(extract(epoch FROM now() - w.last_successful_at)::numeric / 3600, 1) AS hours_since_success,
       w.data_lag_days, s.expected_lag_days,
       CASE WHEN s.expected_lag_days IS NULL THEN 'NO SLA'
            WHEN w.data_lag_days <= s.expected_lag_days THEN 'ON TIME'
            WHEN w.data_lag_days <= 2 * s.expected_lag_days THEN 'LATE'
            ELSE 'STALE' END AS freshness_status,
       {_utc('a.started_at')} AS last_attempt_utc,
       a.status AS last_attempt_status, a.rows AS last_attempt_rows,
       {_error('a.error_message')} AS last_error,
       COALESCE(t.attempts, 0) AS attempts, COALESCE(t.failed_attempts, 0) AS failed_attempts,
       {_utc('now()')} AS as_of_utc
FROM watermarks w
LEFT JOIN sla s ON s.source = w.source AND w.pipeline_name = 'ingestion'
LEFT JOIN attempts a ON a.pipeline_name = w.pipeline_name AND a.unit_key = w.unit_name AND a.position = 1
LEFT JOIN totals t ON t.pipeline_name = w.pipeline_name AND t.unit_key = w.unit_name
ORDER BY w.pipeline_name, w.unit_name
"""

_DETAIL_SQL = f"""
SELECT stage, run_id, unit_name, unit_key, split_part(unit_key, ':', 1) AS source, status,
       {_utc('started_at')} AS started_utc, {_utc('ended_at')} AS ended_utc,
       (started_at AT TIME ZONE 'UTC')::date AS run_date,
       round(duration_seconds, 1) AS duration_seconds, rows,
       {_error('error_message')} AS error_message,
       details->>'coverage' AS coverage, details->>'data_availability' AS data_availability,
       {_bool("(details->>'watermark_advanced')::boolean")} AS watermark_advanced
FROM (
    {" UNION ALL ".join(
        f"SELECT '{stage}' AS stage, run_id, unit_name, {_UNIT_KEY} AS unit_key, status, started_at, "
        f"ended_at, duration_seconds, rows, error_message, details FROM metadata.{stage}_run_detail"
        for stage in _STAGES
    )}
) logged
ORDER BY started_at, stage, unit_name
"""

_RUN_SQL = f"""
SELECT stage, run_id, parent_run_id, status, triggered_by,
       {_utc('started_at')} AS started_utc, {_utc('ended_at')} AS ended_utc,
       (started_at AT TIME ZONE 'UTC')::date AS run_date,
       round(duration_seconds, 1) AS duration_seconds, total_rows,
       {_error('error_message')} AS error_message
FROM (
    {" UNION ALL ".join(
        f"SELECT '{stage}' AS stage, run_id, parent_run_id, status, triggered_by, started_at, ended_at, "
        f"duration_seconds, {'NULL::bigint' if stage == 'master' else 'total_rows'} AS total_rows, "
        f"error_message FROM metadata.{stage}_run"
        for stage in ("master", "batch") + _STAGES
    )}
) runs
ORDER BY started_at, stage
"""


@dataclass(frozen=True)
class OpsTable:
    name: str
    sql: str
    columns: list[tuple[str, str]]
    date_column: str | None
    source: str


OPS_TABLES = [
    OpsTable("IngestionWatermark", _WATERMARK_SQL, [
        ("pipeline_name", "VARCHAR"), ("unit_name", "VARCHAR"), ("source", "VARCHAR"),
        ("scope", "VARCHAR"), ("last_window_start", "DATE"), ("last_window_end", "DATE"),
        ("window_days", "INTEGER"), ("last_run_id", "VARCHAR"), ("last_successful_utc", "TIMESTAMP"),
        ("hours_since_success", "DOUBLE"), ("data_lag_days", "INTEGER"), ("expected_lag_days", "INTEGER"),
        ("freshness_status", "VARCHAR"), ("last_attempt_utc", "TIMESTAMP"),
        ("last_attempt_status", "VARCHAR"), ("last_attempt_rows", "BIGINT"), ("last_error", "VARCHAR"),
        ("attempts", "BIGINT"), ("failed_attempts", "BIGINT"), ("as_of_utc", "TIMESTAMP"),
    ], None, "postgres:metadata.pipeline_watermark"),
    OpsTable("PipelineRunDetail", _DETAIL_SQL, [
        ("stage", "VARCHAR"), ("run_id", "VARCHAR"), ("unit_name", "VARCHAR"), ("unit_key", "VARCHAR"),
        ("source", "VARCHAR"), ("status", "VARCHAR"), ("started_utc", "TIMESTAMP"),
        ("ended_utc", "TIMESTAMP"), ("run_date", "DATE"), ("duration_seconds", "DOUBLE"),
        ("rows", "BIGINT"), ("error_message", "VARCHAR"), ("coverage", "VARCHAR"),
        ("data_availability", "VARCHAR"), ("watermark_advanced", "BOOLEAN"),
    ], "run_date", "postgres:metadata.*_run_detail"),
    OpsTable("PipelineRun", _RUN_SQL, [
        ("stage", "VARCHAR"), ("run_id", "VARCHAR"), ("parent_run_id", "VARCHAR"), ("status", "VARCHAR"),
        ("triggered_by", "VARCHAR"), ("started_utc", "TIMESTAMP"), ("ended_utc", "TIMESTAMP"),
        ("run_date", "DATE"), ("duration_seconds", "DOUBLE"), ("total_rows", "BIGINT"),
        ("error_message", "VARCHAR"),
    ], "run_date", "postgres:metadata.*_run"),
]


def fetch_ops_table(table: OpsTable, container: str) -> list[list[str | None]]:
    """Read one operational table through ``psql`` inside the Postgres container.

    The platform database is not published to the host, so ``docker exec`` is
    the supported read path. Any failure aborts the export.
    """
    statement = f"COPY ({table.sql}) TO STDOUT WITH (FORMAT csv, HEADER true, NULL '{OPS_NULL}')"
    command = [
        "docker", "exec", "-i", "-e", "PGCLIENTENCODING=UTF8", container, "sh", "-c",
        'psql -X -q -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"',
    ]
    try:
        result = subprocess.run(
            command, input=statement, capture_output=True, text=True, encoding="utf-8", check=False, timeout=120,
        )
    except FileNotFoundError as exc:
        raise RuntimeError("docker CLI not found; use --skip-operations to build without run metadata") from exc
    if result.returncode != 0:
        raise RuntimeError(f"Operational export failed for {table.name}: {result.stderr.strip()}")
    rows = list(csv.reader(io.StringIO(result.stdout)))
    if not rows or rows[0] != [name for name, _ in table.columns]:
        raise ValueError(f"Unexpected operational columns for {table.name}: {rows[:1]}")
    return [[None if value == OPS_NULL else value for value in row] for row in rows[1:]]


# ---------------------------------------------------------------------------
# Measures
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Measure:
    table: str
    name: str
    expression: str
    description: str
    format: str = "#,0.00"


def _count_where(table: str, condition: str) -> str:
    return f"CALCULATE(COUNTROWS('{table}'), {condition}) + 0"


def _pearson(table: str, x: str, y: str, minimum: int = 10) -> str:
    cx, cy = f"'{table}'[{x}]", f"'{table}'[{y}]"
    return f"""VAR Points = FILTER('{table}', NOT ISBLANK({cx}) && NOT ISBLANK({cy}))
VAR N = COUNTROWS(Points)
VAR MeanX = AVERAGEX(Points, {cx})
VAR MeanY = AVERAGEX(Points, {cy})
VAR Sxy = SUMX(Points, ({cx} - MeanX) * ({cy} - MeanY))
VAR Sxx = SUMX(Points, ({cx} - MeanX) ^ 2)
VAR Syy = SUMX(Points, ({cy} - MeanY) ^ 2)
RETURN IF(N >= {minimum}, DIVIDE(Sxy, SQRT(Sxx * Syy)))"""


def _operations_measures() -> list[Measure]:
    w, d, r = "IngestionWatermark", "PipelineRunDetail", "PipelineRun"
    stamp, day = "yyyy-MM-dd HH:mm", "yyyy-MM-dd"
    return [
        Measure(w, "AX Watermark units", f"COALESCE(COUNTROWS('{w}'), 0)", "Watermarked source units.", "#,0"),
        Measure(w, "AX Watermark sources", f"DISTINCTCOUNT('{w}'[source])", "Distinct watermarked sources.", "#,0"),
        Measure(w, "AX Watermark units on time", _count_where(w, f"'{w}'[freshness_status] = \"ON TIME\""),
                "Units whose data lag is within the source SLA at export time.", "#,0"),
        Measure(w, "AX Watermark units late", _count_where(w, f"'{w}'[freshness_status] = \"LATE\""),
                "Units lagging up to twice the source SLA.", "#,0"),
        Measure(w, "AX Watermark units stale", _count_where(w, f"'{w}'[freshness_status] = \"STALE\""),
                "Units lagging more than twice the source SLA.", "#,0"),
        Measure(w, "AX Watermark on-time rate", "DIVIDE([AX Watermark units on time], [AX Watermark units])",
                "Share of watermark units within SLA.", "0.0%"),
        Measure(w, "AX Latest ingestion UTC", f"MAX('{w}'[last_successful_utc])",
                "Most recent successful watermark advance (UTC).", stamp),
        Measure(w, "AX Oldest ingestion UTC", f"MIN('{w}'[last_successful_utc])",
                "Least recent successful watermark advance (UTC).", stamp),
        Measure(w, "AX Latest window end", f"MAX('{w}'[last_window_end])", "Latest ingested window end.", day),
        Measure(w, "AX Earliest window end", f"MIN('{w}'[last_window_end])", "Earliest ingested window end.", day),
        Measure(w, "AX Max data lag days", f"MAX('{w}'[data_lag_days])",
                "Days between export date and the last ingested window end.", "#,0"),
        Measure(w, "AX SLA lag days", f"MAX('{w}'[expected_lag_days])", "Expected maximum data lag.", "#,0"),
        Measure(w, "AX Max hours since ingestion", f"MAX('{w}'[hours_since_success])",
                "Hours between the last successful advance and export.", "#,0.0"),
        Measure(w, "AX Units with failed last attempt",
                _count_where(w, f"'{w}'[last_attempt_status] = \"FAILED\""),
                "Units whose most recent logged attempt failed.", "#,0"),
        Measure(d, "AX Unit executions", f"COALESCE(COUNTROWS('{d}'), 0)", "Logged unit executions.", "#,0"),
        Measure(d, "AX Successful executions", _count_where(d, f"'{d}'[status] = \"SUCCESS\""),
                "Executions with SUCCESS status.", "#,0"),
        Measure(d, "AX Failed executions", _count_where(d, f"'{d}'[status] = \"FAILED\""),
                "Executions with FAILED status.", "#,0"),
        Measure(d, "AX Partial executions", _count_where(d, f"'{d}'[status] = \"PARTIAL\""),
                "Executions with PARTIAL status.", "#,0"),
        Measure(d, "AX Execution success rate",
                f"DIVIDE([AX Successful executions], CALCULATE(COUNTROWS('{d}'), '{d}'[status] <> \"RUNNING\"))",
                "SUCCESS share of completed executions (RUNNING excluded).", "0.0%"),
        Measure(d, "AX Rows processed", f"SUM('{d}'[rows])", "Rows reported by unit executions.", "#,0"),
        Measure(d, "AX Avg unit duration s", f"AVERAGE('{d}'[duration_seconds])",
                "Mean unit execution duration in seconds.", "#,0.0"),
        Measure(d, "AX P95 unit duration s",
                f"VAR Timed = FILTER('{d}', NOT ISBLANK('{d}'[duration_seconds]))\n"
                f"RETURN IF(COUNTROWS(Timed) > 0, PERCENTILEX.INC(Timed, '{d}'[duration_seconds], 0.95))",
                "95th percentile unit execution duration in seconds.", "#,0.0"),
        Measure(d, "AX Runs with executions", f"DISTINCTCOUNT('{d}'[run_id])", "Distinct run identifiers.", "#,0"),
        Measure(d, "AX Last execution UTC", f"MAX('{d}'[started_utc])", "Latest logged execution start.", stamp),
        Measure(d, "AX Last successful execution UTC",
                f"CALCULATE(MAX('{d}'[ended_utc]), '{d}'[status] = \"SUCCESS\")",
                "Latest successful execution end.", stamp),
        Measure(d, "AX Last execution status",
                f"VAR LastStart = MAX('{d}'[started_utc])\n"
                f"RETURN CALCULATE(MAX('{d}'[status]), '{d}'[started_utc] = LastStart)",
                "Status of the most recent execution in context.", "General"),
        Measure(r, "AX Pipeline runs", f"COALESCE(COUNTROWS('{r}'), 0)", "Logged stage runs.", "#,0"),
        Measure(r, "AX Pipeline run success rate",
                f"DIVIDE(CALCULATE(COUNTROWS('{r}'), '{r}'[status] = \"SUCCESS\"), "
                f"CALCULATE(COUNTROWS('{r}'), '{r}'[status] <> \"RUNNING\"))",
                "SUCCESS share of completed stage runs.", "0.0%"),
        Measure(r, "AX Avg pipeline duration min", f"DIVIDE(AVERAGE('{r}'[duration_seconds]), 60)",
                "Mean stage run duration in minutes.", "#,0.0"),
    ]


def _descriptive_measures() -> list[Measure]:
    wf, aq, du, ci = "wildfire_daily", "air_quality_daily", "dust_event_daily", "climate_indicator_daily"
    return [
        Measure(ci, "AX Climate mean NDWI", f"AVERAGE('{ci}'[ndwi_mean])",
                "Mean NDWI surface-water index (LST/SST columns are not yet populated upstream).", "0.000"),
        Measure(wf, "AX Wildfire AOI-days", f"COALESCE(COUNTROWS('{wf}'), 0)", "Observed AOI-days.", "#,0"),
        Measure(wf, "AX Wildfire active AOI-days", _count_where(wf, f"'{wf}'[detections] > 0"),
                "AOI-days with at least one detection.", "#,0"),
        Measure(wf, "AX Wildfire persistent detections", f"SUM('{wf}'[persistent_detections])",
                "Detections classified persistent heat sources.", "#,0"),
        Measure(wf, "AX Wildfire persistent share",
                "DIVIDE([AX Wildfire persistent detections], "
                "[AX Wildfire persistent detections] + [KPI wildfire_daily - total_detections])",
                "Persistent industrial heat share of all thermal detections (wildfire detections exclude "
                "persistent sources, D-03).", "0.0%"),
        Measure(wf, "AX Wildfire peak FRP", f"MAX('{wf}'[max_frp])", "Peak fire radiative power (MW).", "#,0.0"),
        Measure(wf, "AX Wildfire high-severity AOI-days",
                _count_where(wf, f"'{wf}'[severity] IN {{\"high\", \"extreme\"}}"),
                "AOI-days classified high or extreme.", "#,0"),
        Measure(wf, "AX Wildfire detections per 1000 km2",
                f"DIVIDE([KPI wildfire_daily - total_detections], "
                f"SUMX(SUMMARIZE('{wf}', '{wf}'[aoi_key], '{wf}'[area_km2]), '{wf}'[area_km2])) * 1000",
                "Detections normalised by AOI area for the selected period.", "#,0.0"),
        Measure(wf, "AX Wildfire AOIs", f"DISTINCTCOUNT('{wf}'[aoi_key])", "Distinct AOIs.", "#,0"),
        Measure(aq, "AX AQ evaluated AOI-days", _count_where(aq, f"NOT ISBLANK('{aq}'[exceedance_flag])"),
                "AOI-days with an exceedance evaluation.", "#,0"),
        Measure(aq, "AX AQ exceedance rate",
                "DIVIDE([KPI air_quality_daily - exceedance_days], [AX AQ evaluated AOI-days])",
                "Exceedance share of evaluated AOI-days (not-evaluated days excluded).", "0.0%"),
        Measure(aq, "AX AQ mean NO2 column", f"AVERAGE('{aq}'[no2_column_mean])",
                "Mean TROPOMI NO2 tropospheric column.", "0.000000"),
        Measure(du, "AX Dust mean wind speed", f"AVERAGE('{du}'[wind_speed_mean])",
                "Mean wind speed (m/s).", "#,0.00"),
        Measure(du, "AX Dust mean UV aerosol index", f"AVERAGE('{du}'[uv_aerosol_index_mean])",
                "Mean UV aerosol index.", "#,0.00"),
        Measure(du, "AX Corr wind vs AOD", _pearson(du, "wind_speed_mean", "aod_mean"),
                "Pearson r between AOI-day wind speed and mean AOD (n >= 10).", "0.00"),
        Measure(aq, "AX Corr PM2.5 vs PM10", _pearson(aq, "pm25_mean", "pm10_mean"),
                "Pearson r between AOI-day PM2.5 and PM10 means (n >= 10).", "0.00"),
        Measure(wf, "AX Corr detections vs FRP", _pearson(wf, "detections", "mean_frp"),
                "Pearson r between AOI-day detections and mean FRP (n >= 10).", "0.00"),
    ]


@dataclass(frozen=True)
class Projection:
    key: str
    table: str
    date_column: str
    base: str
    additive: bool
    non_negative: bool
    unit: str
    value_format: str


PROJECTIONS = [
    Projection("Wildfire detections", "wildfire_daily", "event_date",
               "KPI wildfire_daily - total_detections", True, True, "detections", "#,0"),
    Projection("PM2.5", "air_quality_daily", "event_date",
               "KPI air_quality_daily - mean_pm25", False, True, "ug/m3", "#,0.0"),
    Projection("AOD", "dust_event_daily", "event_date",
               "KPI dust_event_daily - mean_aod", False, True, "AOD", "0.000"),
    Projection("NDWI", "climate_indicator_daily", "event_date",
               "AX Climate mean NDWI", False, False, "NDWI", "0.000"),
    Projection("NDVI", "vegetation_health_daily", "event_date",
               "KPI vegetation_health_daily - mean_ndvi", False, False, "NDVI", "0.000"),
]


def _at(base: str, date_variable: str) -> str:
    return f"CALCULATE([{base}], REMOVEFILTERS('ReportDate'), 'ReportDate'[Date] = {date_variable})"


def _points(p: Projection, upper: str = "<= LastObserved") -> str:
    return f"""VAR Points = FILTER(
    ADDCOLUMNS(
        FILTER(ALL('ReportDate'[Date]), 'ReportDate'[Date] > LastObserved - {HISTORY_DAYS} && 'ReportDate'[Date] {upper}),
        "@x", INT('ReportDate'[Date]) - INT(LastObserved),
        "@y", VAR PointDate = 'ReportDate'[Date] RETURN {_at(p.base, "PointDate")}
    ),
    NOT ISBLANK([@y])
)"""


def _fit(p: Projection) -> str:
    return f"""VAR LastObserved = [AX {p.key} last observed date]
{_points(p)}
VAR N = COUNTROWS(Points)
VAR MeanX = AVERAGEX(Points, [@x])
VAR MeanY = AVERAGEX(Points, [@y])
VAR Sxx = SUMX(Points, ([@x] - MeanX) ^ 2)
VAR Sxy = SUMX(Points, ([@x] - MeanX) * ([@y] - MeanY))
VAR Slope = IF(N >= {MIN_FIT_POINTS} && Sxx > 0, DIVIDE(Sxy, Sxx))
VAR Intercept = IF(NOT ISBLANK(Slope), MeanY - Slope * MeanX)
VAR Residual = SUMX(Points, ([@y] - (Intercept + Slope * [@x])) ^ 2)
VAR Syy = SUMX(Points, ([@y] - MeanY) ^ 2)
VAR StdErr = IF(NOT ISBLANK(Slope) && N > 2, SQRT(Residual / (N - 2)))"""


def _clip(p: Projection, expression: str) -> str:
    return f"MAX(0, {expression})" if p.non_negative else expression


def _window_value(p: Projection, start: str, end: str) -> str:
    return (
        f"CALCULATE([{p.base}], REMOVEFILTERS('ReportDate'), FILTER(ALL('ReportDate'[Date]), "
        f"'ReportDate'[Date] > {start} && 'ReportDate'[Date] <= {end}))"
    )


def _projection_measures(p: Projection) -> list[Measure]:
    t, prefix, f = p.table, f"AX {p.key}", p.value_format
    current = "VAR CurrentDate = MAX('ReportDate'[Date])"
    method = (
        f"Ordinary least squares on observed daily values over the last {HISTORY_DAYS} days to the last "
        f"observed date; days without observations are excluded, not zero-filled."
    )
    fitted = "Intercept + Slope * (INT(CurrentDate) - INT(LastObserved))"
    next7 = (
        f"SUMX(GENERATESERIES(1, 7), {_clip(p, 'Intercept + Slope * [Value]')})"
        if p.additive else _clip(p, "Intercept + Slope * 7")
    )
    next7_label = "projected total for the next 7 days" if p.additive else "projected value 7 days after last observation"
    return [
        Measure(t, f"{prefix} last observed date",
                f"CALCULATE(MAX('{t}'[{p.date_column}]), REMOVEFILTERS('ReportDate'))",
                "Last date with data in the current non-date filter context.", "yyyy-MM-dd"),
        Measure(t, f"{prefix} actual",
                f"VAR LastObserved = [{prefix} last observed date]\n{current}\n"
                f"RETURN IF(CurrentDate > LastObserved - {DISPLAY_DAYS} && CurrentDate <= LastObserved, [{p.base}])",
                f"Observed daily {p.key} ({p.unit}) for the last {DISPLAY_DAYS} days.", f),
        Measure(t, f"{prefix} 7-day average",
                f"VAR LastObserved = [{prefix} last observed date]\n{current}\n"
                f"RETURN IF(CurrentDate > LastObserved - {DISPLAY_DAYS} && CurrentDate <= LastObserved,\n"
                f"    AVERAGEX(FILTER(ALL('ReportDate'[Date]), 'ReportDate'[Date] > CurrentDate - 7 && "
                f"'ReportDate'[Date] <= CurrentDate),\n"
                f"        VAR PointDate = 'ReportDate'[Date] RETURN {_at(p.base, 'PointDate')}))",
                "Trailing 7-day mean of observed daily values.", f),
        Measure(t, f"{prefix} trend projection",
                f"{_fit(p)}\n{current}\n"
                f"RETURN IF(NOT ISBLANK(Slope) && CurrentDate > LastObserved - {HISTORY_DAYS} && "
                f"CurrentDate <= LastObserved + {FORECAST_HORIZON_DAYS}, {_clip(p, fitted)})",
                f"Linear trend fit and {FORECAST_HORIZON_DAYS}-day projection. {method}", f),
        Measure(t, f"{prefix} projection upper",
                f"{_fit(p)}\n{current}\n"
                f"RETURN IF(NOT ISBLANK(StdErr) && CurrentDate > LastObserved && "
                f"CurrentDate <= LastObserved + {FORECAST_HORIZON_DAYS}, {fitted} + 1.96 * StdErr)",
                "Approximate 95% band: projection + 1.96 x residual standard error "
                "(parameter uncertainty and autocorrelation ignored).", f),
        Measure(t, f"{prefix} projection lower",
                f"{_fit(p)}\n{current}\n"
                f"RETURN IF(NOT ISBLANK(StdErr) && CurrentDate > LastObserved && "
                f"CurrentDate <= LastObserved + {FORECAST_HORIZON_DAYS}, {_clip(p, fitted + ' - 1.96 * StdErr')})",
                "Approximate 95% band: projection - 1.96 x residual standard error.", f),
        Measure(t, f"{prefix} slope per day", f"{_fit(p)}\nRETURN Slope",
                f"Fitted daily change ({p.unit}/day). {method}", "0.0000"),
        Measure(t, f"{prefix} trend R2", f"{_fit(p)}\nRETURN IF(NOT ISBLANK(Slope) && Syy > 0, 1 - DIVIDE(Residual, Syy))",
                "Coefficient of determination of the linear fit; low values mean no reliable trend.", "0.00"),
        Measure(t, f"{prefix} trend direction",
                f"{_fit(p)}\nVAR RelChange = DIVIDE(Slope * 30, ABS(MeanY))\n"
                f"VAR R2 = 1 - DIVIDE(Residual, Syy)\n"
                f"RETURN IF(ISBLANK(Slope), \"Insufficient data\",\n"
                f"    IF(R2 < 0.05 || ABS(RelChange) < 0.05, \"Stable / no clear trend\",\n"
                f"        IF(Slope > 0, \"Rising\", \"Falling\")))",
                "Rising/Falling when R2 >= 0.05 and the 30-day fitted change is at least 5% of the mean.", "General"),
        Measure(t, f"{prefix} next 7 days", f"{_fit(p)}\nRETURN IF(NOT ISBLANK(Slope), {next7})",
                f"Trend-based {next7_label}. Statistical projection, not an ML model output.", f),
        Measure(t, f"{prefix} last 30 days",
                f"VAR LastObserved = [{prefix} last observed date]\nRETURN {_window_value(p, 'LastObserved - 30', 'LastObserved')}",
                "Value over the 30 days to the last observation (sum if additive, mean otherwise).", f),
        Measure(t, f"{prefix} change vs prior 30 days",
                f"VAR LastObserved = [{prefix} last observed date]\n"
                f"VAR Recent = {_window_value(p, 'LastObserved - 30', 'LastObserved')}\n"
                f"VAR Prior = {_window_value(p, 'LastObserved - 60', 'LastObserved - 30')}\n"
                f"RETURN DIVIDE(Recent - Prior, ABS(Prior))",
                "Relative change between the last 30 days and the preceding 30 days.", "0.0%"),
        Measure(t, f"{prefix} latest z-score",
                f"VAR LastObserved = [{prefix} last observed date]\n"
                f"VAR Latest = {_at(p.base, 'LastObserved')}\n{_points(p, '< LastObserved')}\n"
                f"VAR Spread = STDEVX.S(Points, [@y])\n"
                f"RETURN IF(COUNTROWS(Points) >= {MIN_FIT_POINTS} && Spread > 0, "
                f"DIVIDE(Latest - AVERAGEX(Points, [@y]), Spread))",
                f"Standard score of the latest observation against the preceding {HISTORY_DAYS} days; "
                "|z| >= 2 marks an anomaly.", "0.00"),
    ]


def measures(tables: set[str]) -> list[Measure]:
    """Return analytics measures whose host table is present in the model."""
    result = _operations_measures() + _descriptive_measures()
    for projection in PROJECTIONS:
        result.extend(_projection_measures(projection))
    return [measure for measure in result if measure.table in tables]


# ---------------------------------------------------------------------------
# Pages
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Field:
    table: str
    name: str
    measure: bool = False
    label: str | None = None


def C(table: str, name: str, label: str | None = None) -> Field:
    return Field(table, name, False, label)


def M(table: str, name: str, label: str | None = None) -> Field:
    return Field(table, name, True, label)


@dataclass(frozen=True)
class Visual:
    kind: str
    title: str
    roles: dict[str, list[Field]]
    width: float = 1
    sort: tuple[Field, str] | None = None
    filters: list[tuple[str, str, str, list[str]]] = dataclass_field(default_factory=list)


@dataclass(frozen=True)
class Page:
    name: str
    title: str
    narrative: str
    slicers: list[Field]
    rows: list[tuple[int, list[Visual]]]

    def tables(self) -> set[str]:
        fields = list(self.slicers)
        for _, visuals in self.rows:
            for item in visuals:
                fields.extend(value for values in item.roles.values() for value in values)
        return {item.table for item in fields}


def card(table: str, measure: str, title: str) -> Visual:
    return Visual("card", title, {"Values": [M(table, measure)]})


def _projection_page(name: str, title: str, narrative: str, items: list[Projection]) -> Page:
    rows: list[tuple[int, list[Visual]]] = []
    cards: list[Visual] = []
    charts: list[Visual] = []
    tables: list[Visual] = []
    for p in items:
        prefix, t = f"AX {p.key}", p.table
        compact = len(items) > 1
        cards.extend([
            card(t, f"{prefix} last observed date", f"{p.key}: last observed"),
            card(t, f"{prefix} next 7 days", f"{p.key}: projected +7d" if compact else
                 ("Projected detections, next 7 days" if p.additive else "Projected value at +7 days")),
            card(t, f"{prefix} trend direction", f"{p.key}: trend"),
        ])
        if not compact:
            cards.extend([
                card(t, f"{prefix} last 30 days", "Detections, last 30 days" if p.additive else "Mean, last 30 days"),
                card(t, f"{prefix} change vs prior 30 days", "Change vs prior 30 days"),
                card(t, f"{prefix} slope per day", "Trend slope per day"),
                card(t, f"{prefix} trend R2", "Trend fit R2"),
            ])
        charts.append(Visual("lineChart", f"{p.key} ({p.unit}): observed, 7-day average and "
                             f"{FORECAST_HORIZON_DAYS}-day linear projection with approx. 95% band", {
            "Category": [C("ReportDate", "Date")],
            "Y": [M(t, f"{prefix} actual", "Observed"), M(t, f"{prefix} 7-day average", "7-day average"),
                  M(t, f"{prefix} trend projection", "Trend / projection"),
                  M(t, f"{prefix} projection upper", "Upper 95%"), M(t, f"{prefix} projection lower", "Lower 95%")],
        }, sort=(C("ReportDate", "Date"), "Ascending")))
        tables.append(Visual("tableEx", f"{p.key} outlook and anomaly watchlist by AOI (|z| >= 2 = anomaly)", {
            "Values": [C(t, "aoi_name", "AOI"), C(t, "region", "Region"),
                       M(t, f"{prefix} last observed date", "Last observed"),
                       M(t, f"{prefix} latest z-score", "Latest z-score"),
                       M(t, f"{prefix} last 30 days", "Last 30 days"),
                       M(t, f"{prefix} change vs prior 30 days", "vs prior 30 days"),
                       M(t, f"{prefix} slope per day", "Slope / day"),
                       M(t, f"{prefix} trend R2", "R2"),
                       M(t, f"{prefix} trend direction", "Trend"),
                       M(t, f"{prefix} next 7 days", "Projected +7d")],
        }))
    rows.append((110, cards))
    rows.append((340, charts))
    rows.append((330, tables))
    return Page(name, title, narrative, [C(p.table, "aoi_name", f"{p.key} AOI") for p in items], rows)


_PROJECTION_NOTE = (
    f"Method: ordinary least-squares trend on the last {HISTORY_DAYS} observed days per selection, projected "
    f"{FORECAST_HORIZON_DAYS} days ahead with an approximate 95% band (1.96 x residual SE). Days without "
    "observations are excluded. This is a transparent statistical baseline, not a trained ML model; "
    "check R2 before acting on a projection."
)


def pages() -> list[Page]:
    """Analytics pages in report order: descriptive, diagnostic, predictive, operations."""
    analytics = _pages()
    operations = [page for page in analytics if page.name.startswith("AxOps")]
    return [page for page in analytics if page not in operations] + operations


def _pages() -> list[Page]:
    w, d, r = "IngestionWatermark", "PipelineRunDetail", "PipelineRun"
    wf, aq, du = "wildfire_daily", "air_quality_daily", "dust_event_daily"
    ci, vg, fl, ma = "climate_indicator_daily", "vegetation_health_daily", "flood_daily", "maritime_activity_daily"
    stage_ingestion = [("eq", d, "stage", ["ingestion"])]
    return [
        Page("AxOpsWatermarks", "Operations - Ingestion watermarks & source freshness",
             "Latest successful ingestion per source unit from metadata.pipeline_watermark, with the most recent "
             "logged attempt and SLA-based freshness at export time (ON TIME <= SLA, LATE <= 2x SLA, STALE > 2x "
             "SLA). The bottom table also covers non-watermarked and legacy sources from the run log.",
             [C(w, "source", "Source"), C(w, "freshness_status", "Freshness")], [
                 (110, [
                     card(w, "AX Watermark sources", "Sources tracked"),
                     card(w, "AX Watermark units", "Watermark units"),
                     card(w, "AX Watermark on-time rate", "On-time rate"),
                     card(w, "AX Watermark units late", "Units late"),
                     card(w, "AX Watermark units stale", "Units stale"),
                     card(w, "AX Units with failed last attempt", "Last attempt failed"),
                     card(w, "AX Latest ingestion UTC", "Latest ingestion (UTC)"),
                 ]),
                 (300, [
                     Visual("pivotTable", "Latest ingestion by source (watermarks)", {
                         "Rows": [C(w, "source", "Source")],
                         "Values": [M(w, "AX Watermark units", "Units"),
                                    M(w, "AX Latest ingestion UTC", "Latest ingestion UTC"),
                                    M(w, "AX Oldest ingestion UTC", "Oldest ingestion UTC"),
                                    M(w, "AX Earliest window end", "Earliest window end"),
                                    M(w, "AX Latest window end", "Latest window end"),
                                    M(w, "AX Max data lag days", "Max lag (d)"),
                                    M(w, "AX SLA lag days", "SLA (d)"),
                                    M(w, "AX Watermark units stale", "Stale"),
                                    M(w, "AX Units with failed last attempt", "Last failed")],
                     }, width=7),
                     Visual("clusteredBarChart", "Data lag vs SLA by source (days)", {
                         "Category": [C(w, "source", "Source")],
                         "Y": [M(w, "AX Max data lag days", "Max data lag"), M(w, "AX SLA lag days", "SLA")],
                     }, width=5, sort=(M(w, "AX Max data lag days"), "Descending")),
                 ]),
                 (420, [Visual("tableEx", "Watermark detail per source unit (sorted by data lag)", {
                     "Values": [C(w, "source", "Source"), C(w, "scope", "Scope"),
                                C(w, "last_window_start", "Window start"), C(w, "last_window_end", "Window end"),
                                C(w, "last_successful_utc", "Last success UTC"),
                                C(w, "hours_since_success", "Hours since"), C(w, "data_lag_days", "Lag (d)"),
                                C(w, "expected_lag_days", "SLA (d)"), C(w, "freshness_status", "Freshness"),
                                C(w, "last_attempt_status", "Last attempt"),
                                C(w, "last_attempt_utc", "Last attempt UTC"),
                                C(w, "last_attempt_rows", "Rows"), C(w, "attempts", "Attempts"),
                                C(w, "failed_attempts", "Failed"), C(w, "last_run_id", "Last run id"),
                                C(w, "last_error", "Last error")],
                 }, sort=(C(w, "data_lag_days"), "Descending"))]),
                 (300, [Visual("pivotTable", "Latest ingestion per source from run log "
                               "(includes non-watermarked and legacy sources)", {
                     "Rows": [C(d, "source", "Source")],
                     "Values": [M(d, "AX Last execution UTC", "Last attempt UTC"),
                                M(d, "AX Last execution status", "Last status"),
                                M(d, "AX Last successful execution UTC", "Last success UTC"),
                                M(d, "AX Unit executions", "Executions"),
                                M(d, "AX Failed executions", "Failed"),
                                M(d, "AX Execution success rate", "Success rate"),
                                M(d, "AX Rows processed", "Rows")],
                 }, filters=stage_ingestion)]),
             ]),
        Page("AxOpsRunHealth", "Operations - Pipeline run health",
             "Unit-level executions across ingestion, transformation, serving, BI and streaming stages from the "
             "metadata run log. Use the date slicer for the run window; PARTIAL means some units succeeded.",
             [C("ReportDate", "Date", "Run date"), C(d, "stage", "Stage"), C(d, "source", "Source / unit")], [
                 (110, [
                     card(d, "AX Runs with executions", "Runs"),
                     card(d, "AX Unit executions", "Unit executions"),
                     card(d, "AX Execution success rate", "Success rate"),
                     card(d, "AX Failed executions", "Failed"),
                     card(d, "AX Partial executions", "Partial"),
                     card(d, "AX Rows processed", "Rows processed"),
                     card(d, "AX P95 unit duration s", "P95 duration (s)"),
                 ]),
                 (310, [
                     Visual("columnChart", "Unit executions by run date and status", {
                         "Category": [C("ReportDate", "Date")], "Y": [M(d, "AX Unit executions", "Executions")],
                         "Series": [C(d, "status", "Status")],
                     }, width=7, sort=(C("ReportDate", "Date"), "Ascending")),
                     Visual("pivotTable", "Stage x status", {
                         "Rows": [C(d, "stage", "Stage")], "Columns": [C(d, "status", "Status")],
                         "Values": [M(d, "AX Unit executions", "Executions")],
                     }, width=5),
                 ]),
                 (300, [
                     Visual("clusteredBarChart", "Failed and partial executions by source", {
                         "Category": [C(d, "source", "Source")],
                         "Y": [M(d, "AX Failed executions", "Failed"), M(d, "AX Partial executions", "Partial")],
                     }, sort=(M(d, "AX Failed executions"), "Descending")),
                     Visual("clusteredBarChart", "Duration by stage (seconds)", {
                         "Category": [C(d, "stage", "Stage")],
                         "Y": [M(d, "AX Avg unit duration s", "Average"), M(d, "AX P95 unit duration s", "P95")],
                     }, sort=(M(d, "AX P95 unit duration s"), "Descending")),
                     Visual("lineChart", "Rows ingested by run date", {
                         "Category": [C("ReportDate", "Date")], "Y": [M(d, "AX Rows processed", "Rows")],
                     }, sort=(C("ReportDate", "Date"), "Ascending"), filters=stage_ingestion),
                 ]),
                 (300, [
                     Visual("tableEx", "Failed and partial executions", {
                         "Values": [C(d, "started_utc", "Started UTC"), C(d, "stage", "Stage"),
                                    C(d, "unit_name", "Unit"), C(d, "status", "Status"),
                                    C(d, "error_message", "Error"), C(d, "run_id", "Run id")],
                     }, width=8, sort=(C(d, "started_utc"), "Descending"),
                         filters=[("in", d, "status", ["FAILED", "PARTIAL"])]),
                     Visual("pivotTable", "Stage runs (headers)", {
                         "Rows": [C(r, "stage", "Stage")],
                         "Values": [M(r, "AX Pipeline runs", "Runs"),
                                    M(r, "AX Pipeline run success rate", "Success rate"),
                                    M(r, "AX Avg pipeline duration min", "Avg min")],
                     }, width=4),
                 ]),
             ]),
        Page("AxDescWildfire", "Descriptive - Wildfire & thermal activity",
             "What happened: FIRMS-derived detections, intensity (FRP) and severity per AOI. Persistent "
             "detections approximate industrial/flare heat sources and should be separated from vegetation fires.",
             [C("ReportDate", "Date"), C(wf, "region", "Region"), C(wf, "aoi_name", "AOI")], [
                 (110, [
                     card(wf, "KPI wildfire_daily - total_detections", "Detections"),
                     card(wf, "AX Wildfire active AOI-days", "Active AOI-days"),
                     card(wf, "AX Wildfire high-severity AOI-days", "High/extreme AOI-days"),
                     card(wf, "AX Wildfire persistent share", "Persistent share"),
                     card(wf, "KPI wildfire_daily - mean_frp", "Mean FRP (MW)"),
                     card(wf, "AX Wildfire peak FRP", "Peak FRP (MW)"),
                 ]),
                 (310, [
                     Visual("columnChart", "Monthly detections by region", {
                         "Category": [C("ReportDate", "Month")],
                         "Y": [M(wf, "KPI wildfire_daily - total_detections", "Detections")],
                         "Series": [C(wf, "region", "Region")],
                     }, width=8, sort=(C("ReportDate", "Month"), "Ascending")),
                     Visual("donutChart", "AOI-days by severity", {
                         "Category": [C(wf, "severity", "Severity")],
                         "Y": [M(wf, "AX Wildfire AOI-days", "AOI-days")],
                     }, width=4),
                 ]),
                 (330, [
                     Visual("clusteredBarChart", "Detections by AOI", {
                         "Category": [C(wf, "aoi_name", "AOI")],
                         "Y": [M(wf, "KPI wildfire_daily - total_detections", "Detections")],
                     }, width=5, sort=(M(wf, "KPI wildfire_daily - total_detections"), "Descending")),
                     Visual("tableEx", "AOI profile", {
                         "Values": [C(wf, "aoi_name", "AOI"), C(wf, "region", "Region"),
                                    M(wf, "KPI wildfire_daily - total_detections", "Detections"),
                                    M(wf, "AX Wildfire detections per 1000 km2", "per 1,000 km2"),
                                    M(wf, "AX Wildfire active AOI-days", "Active days"),
                                    M(wf, "AX Wildfire high-severity AOI-days", "High/extreme days"),
                                    M(wf, "AX Wildfire persistent share", "Persistent"),
                                    M(wf, "AX Wildfire peak FRP", "Peak FRP")],
                     }, width=7, sort=(M(wf, "KPI wildfire_daily - total_detections"), "Descending")),
                 ]),
                 (330, [Visual("pivotTable", "Detections heat table: AOI x month", {
                     "Rows": [C(wf, "aoi_name", "AOI")], "Columns": [C("ReportDate", "Month")],
                     "Values": [M(wf, "KPI wildfire_daily - total_detections", "Detections")],
                 })]),
             ]),
        Page("AxDescAtmosphere", "Descriptive - Air quality & aerosols",
             "What happened: ground-station particulate matter (OpenAQ) with AQI bands and exceedances, and "
             "satellite aerosol optical depth (MODIS/VIIRS) with aerosol typing. Not-evaluated AOI-days are "
             "excluded from exceedance rates.",
             [C("ReportDate", "Date"), C(aq, "aoi_name", "Air quality AOI"), C(du, "aoi_name", "Aerosol AOI")], [
                 (110, [
                     card(aq, "KPI air_quality_daily - mean_pm25", "Mean PM2.5"),
                     card(aq, "KPI air_quality_daily - max_pm25", "Max PM2.5"),
                     card(aq, "AX AQ exceedance rate", "Exceedance rate"),
                     card(aq, "AX AQ evaluated AOI-days", "Evaluated AOI-days"),
                     card(du, "KPI dust_event_daily - mean_aod", "Mean AOD"),
                     card(du, "KPI dust_event_daily - peak_aod", "Peak AOD"),
                     card(du, "KPI dust_event_daily - dust_days", "Dust AOI-days"),
                 ]),
                 (310, [
                     Visual("lineChart", "Monthly mean PM2.5 and PM10 (ug/m3)", {
                         "Category": [C("ReportDate", "Month")],
                         "Y": [M(aq, "KPI air_quality_daily - mean_pm25", "PM2.5"),
                               M(aq, "KPI air_quality_daily - mean_pm10", "PM10")],
                     }, width=6, sort=(C("ReportDate", "Month"), "Ascending")),
                     Visual("lineChart", "Monthly mean AOD by region", {
                         "Category": [C("ReportDate", "Month")],
                         "Y": [M(du, "KPI dust_event_daily - mean_aod", "Mean AOD")],
                         "Series": [C(du, "region", "Region")],
                     }, width=6, sort=(C("ReportDate", "Month"), "Ascending")),
                 ]),
                 (320, [
                     Visual("donutChart", "AOI-days by AQI band", {
                         "Category": [C(aq, "aqi_band", "AQI band")],
                         "Y": [M(aq, "KPI air_quality_daily - AOI-days", "AOI-days")],
                     }, width=3),
                     Visual("clusteredBarChart", "Exceedance rate by AOI", {
                         "Category": [C(aq, "aoi_name", "AOI")], "Y": [M(aq, "AX AQ exceedance rate", "Rate")],
                     }, width=4, sort=(M(aq, "AX AQ exceedance rate"), "Descending")),
                     Visual("donutChart", "AOI-days by aerosol type", {
                         "Category": [C(du, "aerosol_type", "Aerosol type")],
                         "Y": [M(du, "KPI dust_event_daily - AOI-days", "AOI-days")],
                     }, width=2),
                     Visual("clusteredBarChart", "Mean and peak AOD by AOI", {
                         "Category": [C(du, "aoi_name", "AOI")],
                         "Y": [M(du, "KPI dust_event_daily - mean_aod", "Mean AOD"),
                               M(du, "KPI dust_event_daily - peak_aod", "Peak AOD")],
                     }, width=3, sort=(M(du, "KPI dust_event_daily - peak_aod"), "Descending")),
                 ]),
             ]),
        Page("AxDescClimateLand", "Descriptive - Climate, land & maritime",
             "What happened: surface-water index (NDWI), warming flags, vegetation condition (NDVI), "
             "flood flags, and maritime activity per AOI.",
             [C("ReportDate", "Date")], [
                 (110, [
                     card(ci, "AX Climate mean NDWI", "Mean NDWI"),
                     card(ci, "KPI climate_indicator_daily - warming_days", "Warming AOI-days"),
                     card(vg, "KPI vegetation_health_daily - mean_ndvi", "Mean NDVI"),
                     card(vg, "KPI vegetation_health_daily - crop_stress_days", "Crop-stress AOI-days"),
                     card(fl, "KPI flood_daily - flood_day_rate", "Flood-day rate"),
                     card(ma, "KPI maritime_activity_daily - fishing_hours", "Fishing hours"),
                     card(ma, "KPI maritime_activity_daily - sar_detections", "SAR detections"),
                 ]),
                 (310, [
                     Visual("lineChart", "Monthly mean NDWI by AOI", {
                         "Category": [C("ReportDate", "Month")],
                         "Y": [M(ci, "AX Climate mean NDWI", "NDWI")],
                         "Series": [C(ci, "aoi_name", "AOI")],
                     }, width=6, sort=(C("ReportDate", "Month"), "Ascending")),
                     Visual("lineChart", "Monthly mean NDVI by AOI", {
                         "Category": [C("ReportDate", "Month")],
                         "Y": [M(vg, "KPI vegetation_health_daily - mean_ndvi", "NDVI")],
                         "Series": [C(vg, "aoi_name", "AOI")],
                     }, width=6, sort=(C("ReportDate", "Month"), "Ascending")),
                 ]),
                 (320, [
                     Visual("donutChart", "Vegetation AOI-days by NDVI health", {
                         "Category": [C(vg, "ndvi_health_label", "NDVI health")],
                         "Y": [M(vg, "KPI vegetation_health_daily - AOI-days", "AOI-days")],
                     }, width=3),
                     Visual("clusteredBarChart", "Flood-day rate by AOI", {
                         "Category": [C(fl, "aoi_name", "AOI")],
                         "Y": [M(fl, "KPI flood_daily - flood_day_rate", "Flood-day rate")],
                     }, width=4, sort=(M(fl, "KPI flood_daily - flood_day_rate"), "Descending")),
                     Visual("clusteredBarChart", "Maritime activity by AOI", {
                         "Category": [C(ma, "aoi_name", "AOI")],
                         "Y": [M(ma, "KPI maritime_activity_daily - fishing_hours", "Fishing hours"),
                               M(ma, "KPI maritime_activity_daily - sar_detections", "SAR detections"),
                               M(ma, "KPI maritime_activity_daily - sar_unmatched_detections", "Unmatched SAR")],
                     }, width=5, sort=(M(ma, "KPI maritime_activity_daily - fishing_hours"), "Descending")),
                 ]),
             ]),
        Page("AxDiagnostic", "Diagnostic - Drivers & correlations",
             "Why it happened: daily relationships between candidate drivers and outcomes. Pearson r is "
             "computed on AOI-day rows in the current selection (n >= 10); correlation is not causation.",
             [C("ReportDate", "Date")], [
                 (110, [
                     card(du, "AX Corr wind vs AOD", "r: wind speed vs AOD"),
                     card(aq, "AX Corr PM2.5 vs PM10", "r: PM2.5 vs PM10"),
                     card(wf, "AX Corr detections vs FRP", "r: detections vs FRP"),
                     card(du, "AX Dust mean wind speed", "Mean wind speed (m/s)"),
                     card(du, "AX Dust mean UV aerosol index", "Mean UV aerosol index"),
                 ]),
                 (340, [
                     Visual("scatterChart", "Daily mean wind speed (X) vs mean AOD (Y)", {
                         "Category": [C("ReportDate", "Date")],
                         "X": [M(du, "AX Dust mean wind speed", "Wind speed")],
                         "Y": [M(du, "KPI dust_event_daily - mean_aod", "Mean AOD")],
                     }),
                     Visual("scatterChart", "Daily mean PM10 (X) vs PM2.5 (Y)", {
                         "Category": [C("ReportDate", "Date")],
                         "X": [M(aq, "KPI air_quality_daily - mean_pm10", "PM10")],
                         "Y": [M(aq, "KPI air_quality_daily - mean_pm25", "PM2.5")],
                     }),
                     Visual("scatterChart", "AOI detections (X) vs mean FRP (Y), size = persistent detections", {
                         "Category": [C(wf, "aoi_name", "AOI")],
                         "X": [M(wf, "KPI wildfire_daily - total_detections", "Detections")],
                         "Y": [M(wf, "KPI wildfire_daily - mean_frp", "Mean FRP")],
                         "Size": [M(wf, "AX Wildfire persistent detections", "Persistent")],
                     }),
                 ]),
                 (330, [
                     Visual("columnChart", "AQI band composition by AOI", {
                         "Category": [C(aq, "aoi_name", "AOI")],
                         "Y": [M(aq, "KPI air_quality_daily - AOI-days", "AOI-days")],
                         "Series": [C(aq, "aqi_band", "AQI band")],
                     }, width=6),
                     Visual("pivotTable", "Wildfire severity mix by region (AOI-days)", {
                         "Rows": [C(wf, "region", "Region")], "Columns": [C(wf, "severity", "Severity")],
                         "Values": [M(wf, "AX Wildfire AOI-days", "AOI-days")],
                     }, width=6),
                 ]),
             ]),
        _projection_page("AxPredWildfire", "Predictive - Wildfire outlook",
                         "What is likely next: detection trend and 30-day projection per selection. " + _PROJECTION_NOTE,
                         [PROJECTIONS[0]]),
        _projection_page("AxPredAtmosphere", "Predictive - Air quality & aerosol outlook",
                         "What is likely next: PM2.5 and AOD trends with anomaly scores. " + _PROJECTION_NOTE,
                         [PROJECTIONS[1], PROJECTIONS[2]]),
        _projection_page("AxPredClimateLand", "Predictive - Climate & vegetation outlook",
                         "What is likely next: NDWI and NDVI trends with anomaly scores. " + _PROJECTION_NOTE,
                         [PROJECTIONS[3], PROJECTIONS[4]]),
    ]


def visual_filter(kind: str, table: str, column: str, values: list[str]) -> dict[str, Any]:
    """PBIR categorical filter definition for equality / membership."""
    reference = {"Column": {"Expression": {"SourceRef": {"Source": "f"}}, "Property": column}}
    literals = [{"Literal": {"Value": "'" + value.replace("'", "''") + "'"}} for value in values]
    if kind == "eq":
        condition = {"Comparison": {"ComparisonKind": 0, "Left": reference, "Right": literals[0]}}
    elif kind == "in":
        condition = {"In": {"Expressions": [reference], "Values": [[item] for item in literals]}}
    else:
        raise ValueError(f"Unsupported analytics filter: {kind}")
    return {
        "field": {"Column": {"Expression": {"SourceRef": {"Entity": table}}, "Property": column}},
        "type": "Categorical",
        "filter": {"Version": 2, "From": [{"Name": "f", "Entity": table, "Type": 0}], "Where": [{"Condition": condition}]},
        "howCreated": "User",
    }
