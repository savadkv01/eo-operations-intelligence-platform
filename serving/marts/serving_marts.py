"""Serving marts — business-ready wide tables built on Gold (Task 4).

These builders sit on the Phase 6 Gold marts (``transformation.batch.silver_to_gold``)
and shape them into **data products**: denormalized, business-named, dashboard-
and API-ready rows that avoid runtime joins. Each function mirrors a dbt model in
``serving/dbt/models`` so the Python and SQL serving paths share one definition.

Grain and field names track the real Gold output exactly (see
``docs/data-modeling/04-gold-layer.md``). Earth-observation products are the
primary serving surface.

Everything here is pure-Python and infra-free so it unit-tests on any laptop.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Iterable

#: FIRMS event-time freshness objective (hours) gating the wildfire product.
#: 24 h approved 2026-11-15 (a single polar-orbiting VIIRS sensor gives about
#: two passes a day). Matches ``transformation.readiness``
#: ``FIRMS_FRESHNESS_OBJECTIVE_HOURS`` and the dbt var
#: ``wildfire_max_observation_age_hours``.
FIRMS_MAX_OBSERVATION_AGE_HOURS = 24.0


def _parse_ts(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        ts = value
    elif isinstance(value, str) and value:
        try:
            ts = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    return ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)

# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #

def _index_dim(dim_rows: Iterable[dict[str, Any]] | None, key: str) -> dict[Any, dict[str, Any]]:
    """Index a dimension list by its business key for O(1) enrichment."""
    if not dim_rows:
        return {}
    return {r.get(key): r for r in dim_rows if r.get(key) is not None}


# --------------------------------------------------------------------------- #
# MVP Earth-observation data products
# --------------------------------------------------------------------------- #

def wildfire_freshness(attribution_rows: Iterable[dict[str, Any]], now: datetime,
                       max_age_hours: float = FIRMS_MAX_OBSERVATION_AGE_HOURS,
                       region: str | None = None,
                       ) -> dict[str, Any]:
    """FIRMS event-time freshness gate (``serving_wildfire_freshness``).

    Source: ``fire_aoi_attribution`` (Gold, one row per detection, matched or
    not). Uses the latest *acquired* detection time, not landing time, so a fresh
    landing of zero or old records stays stale. With ``region`` only detections
    in that region's envelope count, so regions are judged independently.
    Wildfire rows are publishable (``exploratory``) only while ``current``;
    otherwise ``blocked``, and absent AOI/day rows must not be read as "no fire".
    """
    rows = [r for r in attribution_rows if region is None or r.get("region") == region]
    stamps = [ts for ts in (_parse_ts(r.get("event_ts")) for r in rows) if ts is not None]
    latest = max(stamps) if stamps else None
    now = now if now.tzinfo else now.replace(tzinfo=timezone.utc)
    age = round((now - latest).total_seconds() / 3600, 3) if latest else None
    if latest is None:
        status = "no_observations"
    elif 0 <= age <= max_age_hours:
        status = "current"
    else:
        status = "stale"
    return {
        "region": region,
        "latest_observation_ts": latest.isoformat() if latest else None,
        "freshness_evaluated_at": now.isoformat(),
        "observation_age_hours": age,
        "max_observation_age_hours": max_age_hours,
        "detections_total": len(rows),
        "freshness_status": status,
        "publication_status": "exploratory" if status == "current" else "blocked",
    }


_FRESHNESS_NOT_SUPPLIED = {
    "latest_observation_ts": None,
    "observation_age_hours": None,
    "freshness_status": "no_observations",
    "publication_status": "blocked",
}


def serve_wildfire_daily(wildfire_aoi_rows: list[dict[str, Any]],
                         aoi_dim: list[dict[str, Any]] | None = None,
                         validation_rows: list[dict[str, Any]] | None = None,
                         freshness: dict[str, Any] | None = None,
                         freshness_by_region: dict[str, dict[str, Any]] | None = None,
                         ) -> list[dict[str, Any]]:
    """Wildfire Activity data product (UC-15).

    Source: ``kpi_wildfire_aoi_daily`` (Gold). Enriches each AOI/day row with the
    AOI display name/region/event metadata (``dim_aoi``) and the Copernicus-EMS
    cross-source corroboration flag (``kpi_aoi_validation``) so a single row is
    self-describing for dashboards and the ``/analytics/wildfire`` API. Every
    row carries its region's FIRMS freshness gate (:func:`wildfire_freshness`;
    ``freshness_by_region`` wins over a single ``freshness``); without evidence
    the row is ``blocked`` rather than presumed current.
    """
    freshness_by_region = freshness_by_region or {}
    aoi_idx = _index_dim(aoi_dim, "aoi_key")
    corroborated = {
        (r.get("aoi_key"), r.get("event_date"))
        for r in (validation_rows or [])
        if r.get("event_type") == "fire" and r.get("corroborated")
    }
    out = []
    for r in wildfire_aoi_rows:
        aoi_key = r.get("aoi_key")
        dim = aoi_idx.get(aoi_key, {})
        region = dim.get("region")
        gate = freshness_by_region.get(region) or freshness or _FRESHNESS_NOT_SUPPLIED
        out.append({
            "aoi_key": aoi_key,
            "aoi_name": dim.get("aoi_name"),
            "region": region,
            "rollup_eligible": dim.get("rollup_eligible") is not False,
            "date_key": r.get("date_key"),
            "detections": r.get("detections", 0),
            "persistent_detections": r.get("persistent_detections") or 0,
            "mean_frp": r.get("mean_frp"),
            "max_frp": r.get("max_frp"),
            "area_km2": dim.get("area_km2"),
            "severity": _fire_severity(r.get("max_frp")),
            "ems_corroborated": (aoi_key, r.get("date_key")) in corroborated,
            "latest_observation_ts": gate["latest_observation_ts"],
            "observation_age_hours": gate["observation_age_hours"],
            "freshness_status": gate["freshness_status"],
            "publication_status": gate["publication_status"],
        })
    return sorted(out, key=lambda x: (x["aoi_key"] or "", x["date_key"] or ""))


def _fire_severity(max_frp: Any) -> str:
    """Coarse operational severity band from peak fire radiative power (MW)."""
    if max_frp is None:
        return "unknown"
    if max_frp >= 100:
        return "extreme"
    if max_frp >= 30:
        return "high"
    if max_frp >= 10:
        return "moderate"
    return "low"


def serve_flood_daily(flood_aoi_rows: list[dict[str, Any]],
                      aoi_dim: list[dict[str, Any]] | None = None,
                      validation_rows: list[dict[str, Any]] | None = None,
                      ) -> list[dict[str, Any]]:
    """Flood Extent data product (UC-16).

    Source: ``kpi_flood_aoi_daily`` (Gold NDWI water statistics). Adds AOI display
    metadata and EMS corroboration so flood-day rows are BI/API ready.
    ``flood_flag`` is decided only from statistics with the JRC permanent-water
    mask; legacy unmasked rows are ``not_evaluated`` with a ``None`` flag.
    """
    aoi_idx = _index_dim(aoi_dim, "aoi_key")
    corroborated = {
        (r.get("aoi_key"), r.get("event_date"))
        for r in (validation_rows or [])
        if r.get("event_type") == "flood" and r.get("corroborated")
    }
    out = []
    for r in flood_aoi_rows:
        aoi_key = r.get("aoi_key")
        dim = aoi_idx.get(aoi_key, {})
        flag = r.get("flood_flag")
        flag = None if flag is None else bool(flag)
        out.append({
            "aoi_key": aoi_key,
            "aoi_name": dim.get("aoi_name"),
            "region": dim.get("region"),
            "rollup_eligible": dim.get("rollup_eligible") is not False,
            "date_key": r.get("date_key"),
            "ndwi_mean": r.get("ndwi_mean"),
            "ndwi_max": r.get("ndwi_max"),
            "valid_pixel_fraction": r.get("valid_pixel_fraction"),
            "water_fraction": r.get("water_fraction"),
            "permanent_water_fraction": r.get("permanent_water_fraction"),
            "water_mask": r.get("water_mask"),
            "flood_flag": flag,
            "flood_status": {True: "positive", False: "negative"}.get(flag, "not_evaluated"),
            "area_km2": dim.get("area_km2"),
            "ems_corroborated": (aoi_key, r.get("date_key")) in corroborated,
        })
    return sorted(out, key=lambda x: (x["aoi_key"] or "", x["date_key"] or ""))


def serve_vessel_activity(vessel_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Maritime Vessel Activity data product (UC-18).

    Source: ``fact_vessel_activity`` (Gold). Surfaces the suspicious-identity
    heuristic and a review-priority band for the illegal-fishing triage workflow.
    These are triage signals (missing flag state / IMO), not verified alerts:
    ``domain_review_status`` stays ``pending`` until the heuristic is approved.
    """
    out = []
    for r in vessel_rows:
        suspicious = bool(r.get("suspicious_flag"))
        out.append({
            "vessel_key": r.get("vessel_key"),
            "date_key": r.get("date_key"),
            "transmissions": r.get("transmissions", 0),
            "flag": r.get("flag"),
            "vessel_type": r.get("vessel_type"),
            "active_span_days": r.get("active_span_days"),
            "suspicious_flag": suspicious,
            "review_priority": "high" if suspicious else "normal",
            "signal_basis": "identity_completeness_heuristic",
            "domain_review_status": "pending",
        })
    return sorted(out, key=lambda x: (x["vessel_key"] or "", x["date_key"] or ""))


def serve_maritime_activity_daily(maritime_rows: list[dict[str, Any]],
                                  aoi_dim: list[dict[str, Any]] | None = None,
                                  ) -> list[dict[str, Any]]:
    """Maritime Activity data product (UC-18, area-based).

    Source: ``fact_maritime_activity_daily`` (Gold, GFW 4Wings). One row per
    AOI/day with apparent fishing hours, AIS vessel presence, and Sentinel-1 SAR
    detections, including those with no AIS match (``sar_dark_fraction``). Unlike
    ``serve_vessel_activity`` (identity-search demonstrator), this reflects real
    traffic inside the AOI. ``*_status = 'not_published'`` means GFW has not yet
    released that day (null, not zero). Unmatched SAR detections are candidates
    for review, not confirmed illegal activity. ``is_provisional`` marks trailing
    days GFW still revises; exclude them from trends.
    """
    aoi_idx = _index_dim(aoi_dim, "aoi_key")
    out = []
    for r in maritime_rows:
        dim = aoi_idx.get(r.get("aoi_key"), {})
        out.append({
            "aoi_key": r.get("aoi_key"),
            "aoi_name": dim.get("aoi_name"),
            "region": dim.get("region"),
            "date_key": r.get("date_key"),
            "is_provisional": bool(r.get("is_provisional")),
            **{k: r.get(k) for k in (
                "fishing_hours", "fishing_vessels", "fishing_status",
                "presence_hours", "presence_vessels", "presence_status",
                "sar_detections", "sar_unmatched_detections", "sar_dark_fraction",
                "sar_status")},
        })
    return sorted(out, key=lambda x: (x["aoi_key"] or "", x["date_key"] or ""))


def serve_scene_catalog(scene_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Imagery Catalog data product (UC-25).

    Source: ``fact_scene_catalog`` (Gold, 1 row/scene). Exposes searchability and
    a catalog-quality band for the metadata-management use case.
    """
    out = []
    for r in scene_rows:
        completeness = r.get("completeness_score")
        out.append({
            "scene_key": r.get("scene_key"),
            "date_key": r.get("date_key"),
            "collection": r.get("collection"),
            "provider": r.get("provider"),
            "platform": r.get("platform"),
            "geo_key": r.get("geo_key"),
            "cloud_cover": r.get("cloud_cover"),
            "completeness_score": completeness,
            "is_searchable": bool(r.get("is_searchable")),
            "quality_band": _catalog_band(completeness, r.get("is_searchable"),
                                          r.get("cloud_cover")),
        })
    return sorted(out, key=lambda x: x["scene_key"] or "")


def _catalog_band(completeness: Any, searchable: Any, cloud_cover: Any = None) -> str:
    """Catalog-quality band: usability (cloud cover) once metadata is complete.

    gold <= 10 % cloud, silver <= 30 %, bronze otherwise or with incomplete
    metadata (D-11: completeness alone put every scene in ``gold``).
    """
    if not searchable:
        return "unlisted"
    if completeness is None or cloud_cover is None:
        return "listed"
    if completeness < 0.7:
        return "bronze"
    if cloud_cover <= 10:
        return "gold"
    if cloud_cover <= 30:
        return "silver"
    return "bronze"


def serve_aoi_validation(validation_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Detection Validation data product (UC-27 damage / QA).

    Source: ``kpi_aoi_validation``. Only EMS activation footprints are ground
    truth, so only they are ``corroborated`` / ``unconfirmed`` (D-12); other AOIs
    report the platform's own signal as ``signal_only`` / ``no_signal``.
    """
    out = []
    for r in validation_rows:
        is_ems = r.get("is_ems_activation", True) is not False
        corroborated = bool(r.get("corroborated"))
        if is_ems:
            trust = "corroborated" if corroborated else "unconfirmed"
        else:
            trust = "signal_only" if r.get("signal_present") else "no_signal"
        out.append({
            "aoi_key": r.get("aoi_key"),
            "event_type": r.get("event_type"),
            "event_date": r.get("event_date"),
            "area_km2": r.get("area_km2"),
            "evidence_days": r.get("evidence_days", 0),
            "is_ems_activation": is_ems,
            "signal_present": bool(r.get("signal_present")),
            "corroborated": corroborated,
            "trust": trust,
        })
    return sorted(out, key=lambda x: x["aoi_key"] or "")
