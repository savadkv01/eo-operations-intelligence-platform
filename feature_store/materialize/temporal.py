from __future__ import annotations

from datetime import date, datetime, timedelta
import math
from typing import Any


def _as_date(value: Any) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value)
    if len(text) == 8 and text.isdigit():
        return datetime.strptime(text, "%Y%m%d").date()
    return date.fromisoformat(text[:10])


def _finite(value: Any) -> float | None:
    if value is None:
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def add_temporal_features(
    rows: list[dict[str, Any]],
    *,
    rolling_windows: dict[str, tuple[int, ...]],
    rolling_sums: dict[str, tuple[int, ...]] | None = None,
) -> list[dict[str, Any]]:
    """Per-AOI calendar-window features (never row-count windows).

    ``rolling_windows`` -> ``<prefix>_<N>d_mean`` plus ``<prefix>_change_per_day``
    (velocity between consecutive non-null observations).
    ``rolling_sums`` -> ``<prefix>_<N>d_sum`` for counts/flags (booleans count as
    0/1); on a dense daily calendar this is the zero-filled N-day total.
    Every window ends at, and includes, the row's own day - the row's
    event_timestamp is set after the day closes, so no future day leaks in.
    """
    rolling_sums = rolling_sums or {}
    all_windows = [*rolling_windows.values(), *rolling_sums.values()]
    if any(window < 1 for windows in all_windows for window in windows):
        raise ValueError("Rolling windows must contain positive day counts.")
    if not rows:
        return []

    dated_rows = [(row, _as_date(row["date_key"])) for row in rows]
    grouped: dict[str, list[tuple[dict[str, Any], date]]] = {}
    seen: set[tuple[Any, date]] = set()
    for row, observation_date in dated_rows:
        aoi_key = row.get("aoi_key")
        if aoi_key in (None, ""):
            raise ValueError("Climate serving rows must have an aoi_key.")
        aoi_key = str(aoi_key)
        grain = (aoi_key, observation_date)
        if grain in seen:
            raise ValueError(f"Duplicate climate serving row for AOI/date {grain!r}.")
        seen.add(grain)
        grouped.setdefault(aoi_key, []).append((row, observation_date))

    enriched: list[dict[str, Any]] = []
    for observations in grouped.values():
        observations.sort(key=lambda item: item[1])
        group_outputs = []
        for index, (row, observation_date) in enumerate(observations):
            output = {**row, "aoi_key": str(row["aoi_key"])}
            output["days_since_previous_observation"] = (
                (observation_date - observations[index - 1][1]).days if index else None
            )
            group_outputs.append(output)

        for field, windows in rolling_windows.items():
            _apply_windows(observations, group_outputs, field, windows, "mean")
        for field, windows in rolling_sums.items():
            _apply_windows(observations, group_outputs, field, windows, "sum")
        enriched.extend(group_outputs)
    return enriched


def _apply_windows(
    observations: list[tuple[dict[str, Any], date]],
    group_outputs: list[dict[str, Any]],
    field: str,
    windows: tuple[int, ...],
    statistic: str,
) -> None:
    prefix = field.removesuffix("_mean").removesuffix("_c")
    previous_value: float | None = None
    previous_date: date | None = None
    starts = dict.fromkeys(windows, 0)
    totals = dict.fromkeys(windows, 0.0)
    counts = dict.fromkeys(windows, 0)
    for index, (row, observation_date) in enumerate(observations):
        current_value = _finite(row.get(field))
        output = group_outputs[index]
        if statistic == "mean":
            if current_value is None or previous_value is None or previous_date is None:
                output[f"{prefix}_change_per_day"] = None
            else:
                elapsed_days = (observation_date - previous_date).days
                output[f"{prefix}_change_per_day"] = (
                    (current_value - previous_value) / elapsed_days
                    if elapsed_days > 0
                    else None
                )

        for window_days in windows:
            cutoff = observation_date - timedelta(days=window_days - 1)
            while (
                starts[window_days] <= index
                and observations[starts[window_days]][1] < cutoff
            ):
                expired = _finite(observations[starts[window_days]][0].get(field))
                if expired is not None:
                    totals[window_days] -= expired
                    counts[window_days] -= 1
                starts[window_days] += 1

            if current_value is not None:
                totals[window_days] += current_value
                counts[window_days] += 1
            if statistic == "mean":
                output[f"{prefix}_{window_days}d_mean"] = (
                    totals[window_days] / counts[window_days]
                    if counts[window_days]
                    else None
                )
            else:
                output[f"{prefix}_{window_days}d_sum"] = (
                    int(round(totals[window_days])) if counts[window_days] else None
                )

        if current_value is not None:
            previous_value = current_value
            previous_date = observation_date
