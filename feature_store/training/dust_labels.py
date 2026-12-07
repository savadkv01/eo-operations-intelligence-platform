"""Calendar-day positive candidates from independent METAR dust observations.

Daily aggregates do not establish an elapsed 6–48-hour target interval. These
candidates therefore do not pass the dust readiness gate or imply model fitness.
"""

from __future__ import annotations

from datetime import date
from datetime import timedelta

import pandas as pd


_OUTPUT_COLUMNS = [
    "aoi_key",
    "event_timestamp",
    "target_date",
    "candidate_label",
    "label_source",
    "label_version",
    "label_approval_status",
    "label_gate_status",
    "calendar_day_offset",
]


def build_future_dust_label_candidates(
    entities: pd.DataFrame,
    observation_labels: pd.DataFrame,
    *,
    calendar_day_offset: int,
) -> pd.DataFrame:
    """Align observed METAR positives to issue UTC dates +1 or +2 calendar days.

    The result uses ``candidate_label`` rather than a training ``label`` because
    the observation-completeness policy and readiness gate are not approved.
    Unknown days are omitted, and negative labels are rejected rather than
    inferred. This date-level alignment does not prove a 6-hour lower bound (or
    any exact elapsed-hour interval); labels remain blocked candidates. Feature
    retrieval and point-in-time joins remain the caller's job.
    """
    if calendar_day_offset not in (1, 2):
        raise ValueError("calendar_day_offset must be 1 or 2 UTC calendar days")
    entity_required = {"aoi_key", "event_timestamp"}
    label_required = {
        "aoi_key",
        "date_key",
        "dust_observed",
        "label_status",
        "label_source",
        "label_version",
        "label_approval_status",
        "label_gate_status",
    }
    missing_entities = entity_required.difference(entities.columns)
    missing_labels = label_required.difference(observation_labels.columns)
    if missing_entities:
        raise ValueError(f"Entity data is missing columns: {sorted(missing_entities)}")
    if missing_labels:
        raise ValueError(f"Observation labels are missing columns: {sorted(missing_labels)}")
    if entities.empty or observation_labels.empty:
        return pd.DataFrame(columns=_OUTPUT_COLUMNS)

    entity_rows = entities.loc[:, ["aoi_key", "event_timestamp"]].copy()
    if (
        entity_rows["aoi_key"].isna().any()
        or not entity_rows["aoi_key"].map(
            lambda value: isinstance(value, str) and bool(value.strip())
        ).all()
    ):
        raise ValueError("Entities require non-empty AOI keys")

    def parse_aware_timestamp(value: object) -> pd.Timestamp:
        try:
            timestamp = pd.Timestamp(value)
        except (TypeError, ValueError):
            return pd.NaT
        if pd.isna(timestamp) or timestamp.tzinfo is None or timestamp.utcoffset() is None:
            return pd.NaT
        return timestamp.tz_convert("UTC")

    entity_rows["event_timestamp"] = entity_rows["event_timestamp"].map(parse_aware_timestamp)
    if entity_rows["event_timestamp"].isna().any():
        raise ValueError("Entities require valid timezone-aware issue timestamps")
    if entity_rows.duplicated(["aoi_key", "event_timestamp"]).any():
        raise ValueError("Entity rows must be unique by AOI and issue timestamp")
    entity_rows["target_date"] = (
        entity_rows["event_timestamp"].dt.date + timedelta(days=calendar_day_offset)
    ).astype(str)

    labels = observation_labels.loc[:, sorted(label_required)].copy()
    if (
        labels["aoi_key"].isna().any()
        or not labels["aoi_key"].map(
            lambda value: isinstance(value, str) and bool(value.strip())
        ).all()
    ):
        raise ValueError("Observation labels require non-empty AOI keys")
    def valid_label_date(value: object) -> bool:
        try:
            parsed = date.fromisoformat(str(value))
        except (TypeError, ValueError):
            return False
        return parsed.isoformat() == str(value)

    if not labels["date_key"].map(valid_label_date).all():
        raise ValueError("Observation labels require valid ISO date keys")
    if labels.duplicated(["aoi_key", "date_key"]).any():
        raise ValueError("Observation labels must be unique by AOI and date")
    if not labels["label_source"].eq("IEM_METAR").all():
        raise ValueError("Dust candidates must originate from independent IEM_METAR observations")
    if (
        labels["label_status"].isna().any()
        or labels["label_approval_status"].isna().any()
        or labels["label_gate_status"].isna().any()
    ):
        raise ValueError("Every observation label must disclose status and gate approval")
    if labels["label_version"].isna().any() or labels["label_version"].astype(str).str.strip().eq("").any():
        raise ValueError("Every observation label must carry a version")

    def is_positive(value: object) -> bool:
        if pd.isna(value):
            return False
        return value is True or (not isinstance(value, str) and bool(value == 1))

    non_null_values = labels.loc[labels["dust_observed"].notna(), "dust_observed"]
    if not non_null_values.map(is_positive).all():
        raise ValueError("Negative dust labels are unsupported without approved completeness")
    positive_mask = labels["dust_observed"].map(is_positive)
    if not labels.loc[positive_mask, "label_status"].eq("positive").all():
        raise ValueError("Positive dust observations must have label_status='positive'")
    if not labels.loc[~positive_mask, "label_status"].eq("unknown").all():
        raise ValueError("Unobserved dust days must have label_status='unknown'")
    if not labels["label_approval_status"].eq("unapproved").all():
        raise ValueError("Dust label candidates require an unapproved gate status")
    if not labels["label_gate_status"].eq("blocked").all():
        raise ValueError("Dust label candidates must remain blocked pending gate approval")
    labels = labels.loc[positive_mask]
    labels = labels.rename(columns={"date_key": "target_date"})
    merged = entity_rows.merge(
        labels[
            [
                "aoi_key",
                "target_date",
                "label_source",
                "label_version",
                "label_approval_status",
                "label_gate_status",
            ]
        ],
        on=["aoi_key", "target_date"],
        how="inner",
        validate="many_to_one",
    )
    if merged.empty:
        return pd.DataFrame(columns=_OUTPUT_COLUMNS)
    merged["candidate_label"] = 1
    merged["calendar_day_offset"] = calendar_day_offset
    return merged.loc[:, _OUTPUT_COLUMNS].reset_index(drop=True)
