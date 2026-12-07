"""Silver -> Gold lakehouse writer (Task 9 infra path).

Materialises every business-ready Gold mart to ``s3://gold/<table>/`` as Parquet
— the exact layout the **serving** layer's dbt sources resolve
(``s3://gold/{name}/*.parquet``). It deliberately reuses the pure-Python
:mod:`transformation.batch.silver_to_gold` rules rather than reimplementing them
in SQL, because the Earth-observation marts (wildfire / flood / validation) need
point-in-polygon AOI attribution that dbt-duckdb cannot express (ADR-SV-01).

Data flow
---------
1. Read each ``silver_<entity>`` Parquet partition from ``s3://silver`` (any
   absent entity is treated as empty so a partial pipeline still produces Gold).
2. Load the Copernicus-EMS AOI reference *seed* shipped in-repo
   (``transformation/seeds/aoi_reference.geojson``) — reference/master data that
   also serves as validation ground truth.
3. Run the tested EO and climate Gold aggregations.
4. Write Gold marts with an **explicit** Spark schema so all-null
   columns never break ``createDataFrame`` and empty marts still land a readable
   (0-row) Parquet, keeping the serving contract stable.

Run inside spark-master:

    spark-submit --packages org.apache.hadoop:hadoop-aws:3.3.4 \
        transformation/scripts/run_gold.py
"""

from __future__ import annotations

import json
import os
from collections import Counter
from typing import Any, Callable

from transformation.batch.bronze_to_silver import (
    _expand_feature_collections, clean_ems_aoi,
)
from transformation.batch.climate_silver_to_gold import (
    gold_air_quality_daily, gold_climate_indicator_daily, gold_dust_event_daily,
    gold_dust_observation_daily,
    gold_vegetation_health_daily,
)
from transformation.batch.thermal_baseline import thermal_baseline_dimension
from transformation.batch.silver_to_gold import (
    fire_aoi_attribution,
    gold_aoi_validation, gold_earth_observation, gold_flood_aoi,
    gold_scene_catalog, gold_vessel_activity, gold_wildfire_aoi,
    gold_maritime_activity,
)
from transformation.geospatial.spatial_transform import overlapping_reporting_pairs

#: Default seed location inside the spark-master code mount.
_DEFAULT_SEED = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "seeds", "aoi_reference.geojson",
)


def load_aoi_reference(seed_path: str | None = None) -> list[dict[str, Any]]:
    """Parse the AOI reference seed into Silver ``ref_aoi`` rows.

    Each row keeps its ``bbox`` + ``polygons`` in memory so the EO Gold rules can
    run point-in-polygon attribution. Returns ``[]`` if the seed is absent.
    """
    path = seed_path or os.environ.get("AOI_SEED_PATH") or _DEFAULT_SEED
    if not os.path.exists(path):
        print(f"[run_gold] AOI seed not found, EO AOI marts will be empty: {path}")
        return []
    with open(path, encoding="utf-8") as fh:
        payload = json.load(fh)
    rows: list[dict[str, Any]] = []
    for feature in _expand_feature_collections([payload]):
        result = clean_ems_aoi(feature)
        if result.record is not None:
            rows.append(result.record)
    print(f"[run_gold] loaded {len(rows)} AOI reference footprint(s) from seed")
    return rows


def _ref_aoi_row(aoi: dict[str, Any]) -> dict[str, Any]:
    """Flatten an in-memory AOI into the serving ``ref_aoi`` dimension row."""
    bbox = aoi.get("bbox") or []
    bbox_str = ",".join(str(v) for v in bbox) if bbox else None
    return {
        "aoi_key": aoi.get("aoi_key"),
        "aoi_name": aoi.get("aoi_name"),
        "event_type": aoi.get("event_type"),
        "region": aoi.get("region"),
        "event_date": (aoi.get("event_date") or "")[:10] or None,
        "area_km2": aoi.get("area_km2"),
        "geo_key": aoi.get("geo_key"),
        "bbox": bbox_str,
        "aoi_role": aoi.get("aoi_role"),
        "rollup_eligible": aoi.get("rollup_eligible") is not False,
        "sub_region": aoi.get("sub_region"),
        "is_ems_activation": bool(aoi.get("is_ems_activation")),
        "cropland": aoi.get("cropland") is True,
    }


def _aoi_centroids(aois: list[dict[str, Any]]) -> dict[str, tuple[float, float]]:
    """``aoi_key -> (lat, lon)`` bbox centroid, for directional dust transport."""
    out: dict[str, tuple[float, float]] = {}
    for a in aois:
        bbox = a.get("bbox")
        if a.get("aoi_key") and isinstance(bbox, (list, tuple)) and len(bbox) == 4:
            out[a["aoi_key"]] = ((float(bbox[1]) + float(bbox[3])) / 2.0,
                                 (float(bbox[0]) + float(bbox[2])) / 2.0)
    return out


def build_marts(silver: dict[str, list[dict[str, Any]]],
                aois: list[dict[str, Any]], *,
                thermal_baselines: list[dict[str, Any]] | None = None,
                thermal_as_of: dict[tuple[str, str], str] | None = None,
                ) -> dict[str, list[dict[str, Any]]]:
    """Compute every Gold mart from Silver rows + the AOI reference (pure Python)."""
    fire = silver.get("fire", [])
    index = silver.get("index", [])
    air_quality = silver.get("air_quality", [])
    aerosol = silver.get("aerosol", [])
    atmos = silver.get("atmos_column", [])
    wind_by_aoi_day: dict[tuple[str, str], dict[str, float]] = {}
    for row in silver.get("wind", []):
        if row.get("quality_flag") != "valid" or row.get("value_std") is None:
            continue
        key = (row["aoi_id"], row["stat_date"])
        wind = wind_by_aoi_day.setdefault(key, {})
        if row.get("parameter") == "WS2M":
            wind["wind_speed_mean"] = float(row["value_std"])
        elif row.get("parameter") == "WD2M":
            wind["wind_dir_dominant"] = float(row["value_std"])
    wildfire = gold_wildfire_aoi(fire, aois)
    flood = gold_flood_aoi(index, aois)
    aoi_regions = {a.get("aoi_key"): a.get("region") for a in aois}
    marts = {
        # --- MVP Earth-observation marts ---
        "kpi_wildfire_aoi_daily": wildfire,
        "fire_aoi_attribution": fire_aoi_attribution(fire, aois),
        "kpi_flood_aoi_daily": flood,
        "fact_vessel_activity": gold_vessel_activity(silver.get("vessel", [])),
        "fact_maritime_activity_daily": gold_maritime_activity(silver.get("maritime", [])),
        "fact_scene_catalog": gold_scene_catalog(silver.get("scene", [])),
        "kpi_eo_daily": gold_earth_observation(fire),
        "kpi_aoi_validation": gold_aoi_validation(aois, wildfire, flood),
        "ref_aoi": [_ref_aoi_row(a) for a in aois],
        # --- Climate / dust / air-quality marts (Phase 9b) ---
        "fact_air_quality_daily": gold_air_quality_daily(air_quality, atmos, aoi_regions),
        "fact_dust_event_daily": gold_dust_event_daily(
            aerosol, atmos, wind_by_aoi_day=wind_by_aoi_day, aoi_regions=aoi_regions,
            aoi_centroids=_aoi_centroids(aois)),
        "fact_climate_indicator_daily": gold_climate_indicator_daily(
            index, aois, thermal_baselines=thermal_baselines, thermal_as_of=thermal_as_of),
        "fact_vegetation_health_daily": gold_vegetation_health_daily(index, aois),
    }
    if thermal_baselines:
        marts["dim_climate_baseline"] = thermal_baseline_dimension(thermal_baselines)
    if "surface_obs" in silver:
        marts["fact_dust_observation_daily_candidate"] = gold_dust_observation_daily(
            silver["surface_obs"]
        )
    return marts


def _gold_spark_schemas():  # pragma: no cover - needs Spark
    """Explicit ``StructType`` per Gold mart (all marts are flat)."""
    from pyspark.sql.types import (
        ArrayType, BooleanType, DoubleType, LongType, StringType, StructField, StructType,
    )

    def _s(n: str) -> StructField:
        return StructField(n, StringType(), True)

    def _d(n: str) -> StructField:
        return StructField(n, DoubleType(), True)

    def _l(n: str) -> StructField:
        return StructField(n, LongType(), True)

    def _b(n: str) -> StructField:
        return StructField(n, BooleanType(), True)

    return {
        "fire_aoi_attribution": StructType([
            _s("fire_key"), _s("event_ts"), _s("date_key"),
            StructField("aoi_keys", ArrayType(StringType()), True),
            _s("reporting_aoi_key"),
            _l("match_count"), _s("match_status"), _s("match_method"), _s("region"),
            _s("heat_source_class"),
            _d("latitude"), _d("longitude"), _d("frp"), _d("brightness"),
            _s("brightness_source_field"), _s("brightness_status"), _s("source"),
            _s("_ingest_id"), _s("_batch_id"),
        ]),
        "kpi_wildfire_aoi_daily": StructType([
            _s("aoi_key"), _s("date_key"), _l("detections"), _l("persistent_detections"),
            _d("mean_frp"), _d("max_frp"),
        ]),
        "kpi_flood_aoi_daily": StructType([
            _s("aoi_key"), _s("date_key"), _d("ndwi_mean"), _d("ndwi_max"),
            _d("valid_pixel_fraction"), _d("water_fraction"),
            _d("permanent_water_fraction"), _s("water_mask"), _b("flood_flag"),
        ]),
        "fact_vessel_activity": StructType([
            _s("vessel_key"), _s("date_key"), _l("transmissions"), _s("flag"),
            _s("vessel_type"), _b("suspicious_flag"), _l("active_span_days"),
        ]),
        "fact_maritime_activity_daily": StructType([
            _s("aoi_key"), _s("date_key"), _b("is_provisional"),
            _d("fishing_hours"), _d("fishing_vessels"), _s("fishing_status"),
            _d("presence_hours"), _d("presence_vessels"), _s("presence_status"),
            _d("sar_detections"), _d("sar_unmatched_detections"), _d("sar_dark_fraction"),
            _s("sar_status"),
        ]),
        "fact_scene_catalog": StructType([
            _s("scene_key"), _s("date_key"), _s("collection"), _s("provider"),
            _s("platform"), _s("geo_key"), _d("cloud_cover"),
            _d("completeness_score"), _b("is_searchable"),
        ]),
        "kpi_eo_daily": StructType([
            _s("geo_key"), _s("date_key"), _l("detections"), _d("mean_frp"),
            _d("median_frp"), _d("max_frp"),
        ]),
        "kpi_aoi_validation": StructType([
            _s("aoi_key"), _s("event_type"), _s("event_date"), _d("area_km2"),
            _l("evidence_days"), _b("is_ems_activation"), _b("signal_present"),
            _b("corroborated"),
        ]),
        "ref_aoi": StructType([
            _s("aoi_key"), _s("aoi_name"), _s("event_type"), _s("region"), _s("event_date"),
            _d("area_km2"), _s("geo_key"), _s("bbox"), _s("aoi_role"),
            _b("rollup_eligible"), _s("sub_region"), _b("is_ems_activation"), _b("cropland"),
        ]),
        # --- Climate / dust / air-quality marts (Phase 9b) ---
        "fact_air_quality_daily": StructType([
            _s("aoi_key"), _s("date_key"), _d("pm25_mean"), _d("pm25_max"),
            _d("pm25_ref_mean"), _d("pm25_lowcost_mean"),
            _l("reference_station_count"), _l("lowcost_station_count"),
            _d("pm10_mean"), _d("pm10_max"), _d("no2_column_mean"),
            _d("so2_column_mean"), _d("co_column_mean"), _d("o3_column_mean"),
            _l("station_count"), _d("column_valid_fraction"), _l("aqi_pm25"),
            _l("aqi_pm10"), _s("aqi_band"), _s("aqi_standard"), _b("exceedance_flag"),
        ]),
        "fact_dust_event_daily": StructType([
            _s("aoi_key"), _s("date_key"), _d("aod_mean"), _d("aod_max"),
            _d("uv_aerosol_index_mean"), _d("wind_speed_mean"),
            _d("wind_dir_dominant"), _d("corridor_aod_max"), _d("valid_fraction"),
            _d("smoke_fraction"), _d("dust_fraction"), _s("aerosol_type"),
            _l("dust_severity_band"), _b("dust_flag"), _b("transport_flag"),
        ]),
        "fact_climate_indicator_daily": StructType([
            _s("aoi_key"), _s("date_key"), _d("lst_c"), _d("lst_anomaly_c"),
            _s("lst_baseline_version"), _s("lst_baseline_snapshot_id"), _s("lst_baseline_sha256"),
            _d("sst_c"), _d("sst_anomaly_c"),
            _s("sst_baseline_version"), _s("sst_baseline_snapshot_id"), _s("sst_baseline_sha256"),
            _d("ndwi_mean"),
            _d("tree_cover_loss_ha"), _d("desertification_proxy"),
            _l("lst_anomaly_band"), _b("warming_flag"), _b("desertification_flag"),
        ]),
        "dim_climate_baseline": StructType([
            _s("aoi_key"), _s("measure"), _l("doy"), _d("mean"), _d("std"),
            _l("n_years"), _l("n_observations"), _s("period_start"), _s("period_end"),
            _s("version"), _s("snapshot_id"), _s("source"), _s("unit"), _s("source_cutoff"),
            _s("calendar"), _l("window_days"), _s("candidate_sha256"),
            _s("reviewer"), _s("evidence_ref"), _s("reviewed_at"), _s("published_at"),
        ]),
        "fact_vegetation_health_daily": StructType([
            _s("aoi_key"), _s("date_key"), _d("ndvi_mean"), _d("ndvi_max"),
            _d("evi_mean"), _d("ndvi_trend_30d"), _d("valid_pixel_fraction"),
            _d("evi_valid_pixel_fraction"),
            _l("ndvi_health_band"), _b("crop_stress_applicable"), _b("crop_stress_flag"),
        ]),
    }


def run_gold_spark(seed_path: str | None = None) -> None:  # pragma: no cover - needs Spark
    """Read Silver Parquet, build all Gold marts, write them to ``s3://gold``."""
    from pyspark.sql.utils import AnalysisException

    from transformation.common.spark import build_spark_session, coerce_rows_to_schema
    from transformation.config.settings import settings

    spark = build_spark_session("gold-lakehouse")

    def _read_silver(entity: str) -> list[dict[str, Any]]:
        path = settings.lake.path("silver", f"silver_{entity}")
        try:
            frame = spark.read.parquet(path)
        except AnalysisException:
            print(f"[run_gold] silver source not found, skipping: {entity}")
            return []
        rows = [
            row.asDict(recursive=True)
            for row in frame.toLocalIterator(prefetchPartitions=False)
        ]
        print(f"[run_gold] read silver_{entity}: {len(rows)} row(s)")
        return rows

    silver = {
        entity: _read_silver(entity)
        for entity in ("fire", "vessel", "scene",
                       "index", "air_quality", "aerosol", "atmos_column", "wind",
                       "maritime")
    }
    aois = load_aoi_reference(seed_path)
    overlaps = overlapping_reporting_pairs(aois)
    if overlaps:
        # ADR-12: rollups assume a non-overlapping reporting partition.
        print(f"[run_gold] WARNING overlapping rollup-eligible AOIs: {overlaps}")
    marts = build_marts(silver, aois)
    attribution = marts["fire_aoi_attribution"]
    match_status = Counter(row["match_status"] for row in attribution)
    heat = Counter(row["heat_source_class"] for row in attribution)
    print(
        "[run_gold] fire AOI reconciliation: "
        f"silver_detections={len(attribution)}, "
        f"matched={match_status['matched']}, "
        f"unmatched={match_status['unmatched']}, "
        f"invalid_date={match_status['invalid_date']}, "
        f"reporting_matched={sum(1 for r in attribution if r['reporting_aoi_key'])}, "
        f"persistent_industrial={heat['persistent_industrial']}, "
        f"aoi_attributions={sum(row['match_count'] for row in attribution)}, "
        f"gold_aoi_detections={sum(row['detections'] for row in marts['kpi_wildfire_aoi_daily'])}"
    )

    schemas = _gold_spark_schemas()
    for table, rows in marts.items():
        gold_path = settings.lake.path("gold", table)
        schema = schemas[table]
        frame = spark.createDataFrame(coerce_rows_to_schema(rows, schema), schema=schema)
        frame.write.mode("overwrite").parquet(gold_path)
        print(f"[run_gold] wrote gold/{table}: {len(rows)} row(s) -> {gold_path}")

    spark.stop()


if __name__ == "__main__":  # pragma: no cover
    run_gold_spark()
