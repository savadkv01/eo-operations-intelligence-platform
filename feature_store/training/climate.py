"""Point-in-time climate training datasets spanning EO + climate features.

Typical use - "predict tomorrow's dust flag from fire, aerosol and wind":

    python -m feature_store.training.climate \\
        --service dust_transport_training_service \\
        --aois AOI-DXB,AOI-DESERT,IN-DEL-NCR,IN-THAR \\
        --start 2025-12-20 --end 2026-11-10 \\
        --label dust_aoi_daily:dust_flag --horizon-days 1 \\
        --validation-from 2026-09-01 --output /tmp/training

Each entity row is (aoi_key, issue time). Features come from Feast's
point-in-time join, so every feature is the latest value whose
``event_timestamp`` (day end + publication lag) is <= the issue time. The label
is read directly from the offline source table for ``issue day + horizon`` -
it is *meant* to be in the future, and it is never fed back as a feature.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any

import pandas as pd

from feature_store.governance import CLIMATE_FEATURE_VERSION
from feature_store.readiness import FEATURE_READINESS, READINESS_AS_OF
from feature_store.training.dataset import TrainingDataset, build_training_dataset

#: Feast offline source table per governed view (label lookups).
VIEW_TABLES = {
    "air_quality_aoi_daily": "source_air_quality_daily",
    "trace_gas_column_aoi_daily": "source_trace_gas_daily",
    "dust_aoi_daily": "source_dust_daily",
    "climate_indicator_aoi_daily": "source_climate_indicator_daily",
    "vegetation_health_aoi_daily": "source_vegetation_health_daily",
    "wildfire_aoi_daily": "source_wildfire_aoi_daily",
}


class ReadinessViolation(ValueError):
    """A requested view is blocked or not approved for training use."""


def aoi_daily_entities(
    aois: list[str],
    start: date,
    end: date,
    *,
    issue_hour: int = 6,
) -> pd.DataFrame:
    """One entity row per AOI per day, issued at ``issue_hour`` UTC."""
    if not aois:
        raise ValueError("At least one AOI is required.")
    if start > end:
        raise ValueError("start must not be after end.")
    if not 0 <= issue_hour <= 23:
        raise ValueError("issue_hour must be 0..23.")
    rows = []
    cursor = start
    while cursor <= end:
        issued = datetime.combine(cursor, time(hour=issue_hour), timezone.utc)
        rows.extend({"aoi_key": aoi, "event_timestamp": issued} for aoi in aois)
        cursor += timedelta(days=1)
    return pd.DataFrame(rows)


def resolve_feature_refs(store: Any, *, service: str | None,
                         feature_refs: list[str] | None) -> list[str]:
    if bool(service) == bool(feature_refs):
        raise ValueError("Provide exactly one of a feature service or feature references.")
    if feature_refs:
        return list(feature_refs)
    feature_service = store.get_feature_service(service)
    return [
        f"{projection.name}:{feature.name}"
        for projection in feature_service.feature_view_projections
        for feature in projection.features
    ]


def check_training_readiness(feature_refs: list[str]) -> list[dict[str, Any]]:
    """Reject blocked views; return the readiness disclosure for the manifest."""
    views = sorted({reference.partition(":")[0] for reference in feature_refs})
    unknown = [view for view in views if view not in FEATURE_READINESS]
    if unknown:
        raise ReadinessViolation(f"Unknown feature views: {unknown}")
    blocked = [view for view in views if FEATURE_READINESS[view].status == "blocked"]
    if blocked:
        raise ReadinessViolation(
            "Training retrieval is blocked by the readiness gate for: "
            + "; ".join(f"{view} ({FEATURE_READINESS[view].blocker})" for view in blocked)
        )
    return [
        {
            "view": view,
            "status": FEATURE_READINESS[view].status,
            "use": FEATURE_READINESS[view].use,
            "availability_lag_hours": FEATURE_READINESS[view].availability_lag_hours,
        }
        for view in views
    ]


def attach_future_label(
    entities: pd.DataFrame,
    *,
    label_ref: str,
    horizon_days: int,
    label_rows: pd.DataFrame,
) -> pd.DataFrame:
    """Join ``label_ref`` observed on (issue day + horizon) as column ``label``.

    ``label_rows`` holds ``aoi_key``, ``feature_date`` and the label field (read
    from the offline source table). Entities without a label observation are
    dropped - an unobserved day is not a negative.
    """
    if horizon_days < 1:
        raise ValueError("horizon_days must be >= 1 (a same-day label leaks).")
    _, _, field_name = label_ref.partition(":")
    frame = entities.copy()
    frame["_label_date"] = (
        pd.to_datetime(frame["event_timestamp"], utc=True).dt.date
        + timedelta(days=horizon_days)
    ).astype(str)
    labels = label_rows.rename(columns={field_name: "label", "feature_date": "_label_date"})
    merged = frame.merge(labels[["aoi_key", "_label_date", "label"]],
                         on=["aoi_key", "_label_date"], how="inner")
    merged = merged.loc[merged["label"].notna()].drop(columns=["_label_date"])
    if merged.empty:
        raise ValueError(f"No {label_ref} observations exist for the requested entities.")
    if merged["label"].dtype == bool:
        merged["label"] = merged["label"].astype(int)
    return merged.reset_index(drop=True)


def load_label_rows(label_ref: str, aois: list[str]) -> pd.DataFrame:
    from feature_store.database import connect

    view, _, field_name = label_ref.partition(":")
    if view not in VIEW_TABLES or not field_name.isidentifier():
        raise ValueError(f"Unsupported label reference {label_ref!r}.")
    with connect() as connection:
        rows = connection.execute(
            f"SELECT aoi_key, feature_date, {field_name} FROM feast.{VIEW_TABLES[view]} "
            "WHERE aoi_key = ANY(%s) AND readiness_status <> 'blocked'",
            (aois,),
        ).fetchall()
    return pd.DataFrame(rows, columns=["aoi_key", "feature_date", field_name])


def build_climate_training_dataset(
    store: Any,
    *,
    aois: list[str],
    start: date,
    end: date,
    label_ref: str,
    horizon_days: int = 1,
    service: str | None = None,
    feature_refs: list[str] | None = None,
    issue_hour: int = 6,
    validation_from: date | None = None,
    label_rows: pd.DataFrame | None = None,
) -> TrainingDataset:
    refs = resolve_feature_refs(store, service=service, feature_refs=feature_refs)
    readiness = check_training_readiness(refs + [label_ref])
    entities = aoi_daily_entities(aois, start, end, issue_hour=issue_hour)
    rows = label_rows if label_rows is not None else load_label_rows(label_ref, aois)
    labelled = attach_future_label(entities, label_ref=label_ref,
                                   horizon_days=horizon_days, label_rows=rows)
    cutoff = (datetime.combine(validation_from, time.min, timezone.utc)
              if validation_from else None)
    return build_training_dataset(
        store,
        entity_dataframe=labelled,
        feature_refs=refs,
        entity_key="aoi_key",
        label_column="label",
        full_feature_names=True,
        time_split_at=cutoff,
        embargo=timedelta(days=horizon_days),
        manifest_extras={
            "feature_service": service,
            "feature_version": CLIMATE_FEATURE_VERSION,
            "readiness_as_of": READINESS_AS_OF,
            "readiness": readiness,
            "label": {"ref": label_ref, "horizon_days": horizon_days,
                      "issue_hour_utc": issue_hour},
            "aois": sorted(aois),
            "point_in_time_rule": "feature event_timestamp = day end + availability lag <= issue time",
        },
    )


def main(argv: list[str] | None = None) -> dict[str, Any]:
    parser = argparse.ArgumentParser(description="Build a point-in-time climate training set")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--service")
    group.add_argument("--features", help="comma-separated view:field references")
    parser.add_argument("--aois", required=True)
    parser.add_argument("--start", required=True)
    parser.add_argument("--end", required=True)
    parser.add_argument("--label", required=True, help="view:field observed on day + horizon")
    parser.add_argument("--horizon-days", type=int, default=1)
    parser.add_argument("--issue-hour", type=int, default=6)
    parser.add_argument("--validation-from", help="temporal split date (YYYY-MM-DD)")
    parser.add_argument("--output", default="/tmp/feature_store_training")
    args = parser.parse_args(argv)

    from feast import FeatureStore

    from feature_store.database import configure_registry_url

    configure_registry_url()
    repo_path = os.environ.get("FEAST_REPO_PATH",
                               str(Path(__file__).parents[1] / "feature_repo"))
    if repo_path not in sys.path:
        sys.path.insert(0, repo_path)
    dataset = build_climate_training_dataset(
        FeatureStore(repo_path=repo_path),
        aois=[aoi.strip() for aoi in args.aois.split(",")],
        start=date.fromisoformat(args.start),
        end=date.fromisoformat(args.end),
        label_ref=args.label,
        horizon_days=args.horizon_days,
        service=args.service,
        feature_refs=args.features.split(",") if args.features else None,
        issue_hour=args.issue_hour,
        validation_from=date.fromisoformat(args.validation_from) if args.validation_from else None,
    )
    destination = dataset.persist(Path(args.output))
    return {"path": str(destination), **{k: dataset.manifest[k] for k in (
        "dataset_version", "row_count", "train_row_count", "validation_row_count")}}


if __name__ == "__main__":
    print(json.dumps(main(), indent=2, default=str))
