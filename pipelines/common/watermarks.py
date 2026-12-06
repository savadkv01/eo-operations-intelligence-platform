"""Persistent date-window watermarks for on-demand ingestion and replay runs."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

from pipelines.common.db import get_connection

_PIPELINES = {"ingestion", "streaming"}


@dataclass(frozen=True)
class DateWindow:
    start: date
    end: date
    last_successful_end: date | None


def _validate_pipeline(pipeline_name: str) -> None:
    if pipeline_name not in _PIPELINES:
        raise ValueError(f"unknown watermark pipeline {pipeline_name!r}")


def _as_date(value: date | datetime | str, *, name: str) -> date:
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            return value.astimezone(timezone.utc).date()
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"{name} must be an ISO date, got {value!r}") from exc


def last_successful_window_end(pipeline_name: str, unit_name: str) -> date | None:
    """Return the last successfully completed requested end date for one unit."""
    _validate_pipeline(pipeline_name)
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT last_window_end
            FROM metadata.pipeline_watermark
            WHERE pipeline_name = %s AND unit_name = %s
            """,
            (pipeline_name, unit_name),
        )
        row = cur.fetchone()
    return row[0] if row else None


def resolve_date_window(
    pipeline_name: str,
    unit_name: str,
    *,
    initial_days: int,
    overlap_days: int,
    end_lag_days: int = 1,
    as_of: date | datetime | None = None,
    start_override: date | str | None = None,
    end_override: date | str | None = None,
) -> DateWindow:
    """Resolve an inclusive UTC date window from a successful watermark.

    The first run uses ``initial_days``. Later runs repeat ``overlap_days``
    through the last successful end date to capture late-arriving source data.
    Explicit dates from a manual DAG-run configuration take precedence.
    """
    _validate_pipeline(pipeline_name)
    if initial_days < 1:
        raise ValueError("initial_days must be positive")
    if overlap_days < 1:
        raise ValueError("overlap_days must be positive")
    if end_lag_days < 0:
        raise ValueError("end_lag_days cannot be negative")

    if as_of is None:
        today = datetime.now(timezone.utc).date()
    else:
        today = _as_date(as_of, name="as_of")
    default_end = today - timedelta(days=end_lag_days)
    end = _as_date(end_override, name="end") if end_override is not None else default_end

    last_end = last_successful_window_end(pipeline_name, unit_name)
    if start_override is not None:
        start = _as_date(start_override, name="start")
    elif last_end is None:
        start = end - timedelta(days=initial_days - 1)
    else:
        start = last_end - timedelta(days=overlap_days - 1)

    if start > end:
        raise ValueError(f"window start {start} is after end {end}")
    return DateWindow(start=start, end=end, last_successful_end=last_end)


def resolve_dag_window(
    pipeline_name: str,
    unit_name: str,
    *,
    initial_days: int,
    overlap_days: int,
    end_lag_days: int = 1,
    context: dict | None = None,
) -> DateWindow:
    """Resolve a window while honoring optional ``dag_run.conf`` date overrides."""
    dag_run = (context or {}).get("dag_run")
    conf = getattr(dag_run, "conf", None) or {}
    return resolve_date_window(
        pipeline_name, unit_name, initial_days=initial_days,
        overlap_days=overlap_days, end_lag_days=end_lag_days,
        start_override=conf.get("start"), end_override=conf.get("end"),
    )


def record_successful_window(
    pipeline_name: str,
    unit_name: str,
    window_start: date | str,
    window_end: date | str,
    *,
    run_id: str | None = None,
) -> None:
    """Advance a unit watermark only after its requested window succeeded."""
    _validate_pipeline(pipeline_name)
    start = _as_date(window_start, name="window_start")
    end = _as_date(window_end, name="window_end")
    if start > end:
        raise ValueError(f"window start {start} is after end {end}")

    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO metadata.pipeline_watermark AS current_watermark
                (pipeline_name, unit_name, last_window_start, last_window_end,
                 last_run_id, last_successful_at, updated_at)
            VALUES (%s, %s, %s, %s, %s, now(), now())
            ON CONFLICT (pipeline_name, unit_name) DO UPDATE SET
                last_window_start = EXCLUDED.last_window_start,
                last_window_end = EXCLUDED.last_window_end,
                last_run_id = EXCLUDED.last_run_id,
                last_successful_at = now(),
                updated_at = now()
            WHERE EXCLUDED.last_window_end >= current_watermark.last_window_end
            """,
            (pipeline_name, unit_name, start, end, run_id),
        )
