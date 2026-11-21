"""Phase 13b climate, dust, air-quality and EO-context feature views.

Every view is AOI x day, sourced from one certified Phase 11 serving product
(``feature_store/materialize/gold_sync.py``). ``event_timestamp`` is the time a
value became knowable: the end of the observation day plus the source's
publication lag (``_CLIMATE_VIEW_SPECS[..].availability_lag_hours``), so
point-in-time joins never see a daily aggregate before the day closed or before
its upstream product was published (ADR-FS-13b-01).
"""

from datetime import timedelta

from feast import FeatureView, Field
from feast.infra.offline_stores.contrib.postgres_offline_store.postgres_source import (
    PostgreSQLSource,
)
from feast.types import Bool, Float32, Int64, String

from entities import aoi
from feature_store.governance import CLIMATE_FEATURE_VERSION
from feature_store.readiness import FEATURE_READINESS


def _source(table: str) -> PostgreSQLSource:
    return PostgreSQLSource(
        name=f"{table}_source",
        query=f"SELECT * FROM feast.{table}",
        timestamp_field="event_timestamp",
        created_timestamp_column="created_timestamp",
    )


def _meta_fields() -> list[Field]:
    return [
        Field(name="feature_date", dtype=String),
        Field(name="region", dtype=String),
        Field(name="source_published_at", dtype=String),
        Field(name="data_nature", dtype=String),
        Field(name="readiness_status", dtype=String),
    ]


def _tags(view_name: str) -> dict[str, str]:
    readiness = FEATURE_READINESS[view_name]
    return {
        "readiness": readiness.status,
        "use": readiness.use,
        "version": CLIMATE_FEATURE_VERSION,
        "grain": "aoi_day",
    }


air_quality_aoi_daily = FeatureView(
    name="air_quality_aoi_daily",
    entities=[aoi],
    ttl=timedelta(days=2),
    schema=[
        Field(name="pm25_mean", dtype=Float32),
        Field(name="pm25_max", dtype=Float32),
        Field(name="pm10_mean", dtype=Float32),
        Field(name="pm10_max", dtype=Float32),
        Field(name="station_count", dtype=Int64),
        Field(name="pm_coverage", dtype=String),
        Field(name="aqi_standard", dtype=String),
        Field(name="aqi_pm25", dtype=Float32),
        Field(name="aqi_pm10", dtype=Float32),
        Field(name="aqi_band", dtype=String),
        Field(name="exceedance_flag", dtype=Bool),
        Field(name="pm25_7d_mean", dtype=Float32),
        Field(name="pm25_30d_mean", dtype=Float32),
        Field(name="pm25_change_per_day", dtype=Float32),
        Field(name="pm10_7d_mean", dtype=Float32),
        Field(name="pm10_30d_mean", dtype=Float32),
        Field(name="pm10_change_per_day", dtype=Float32),
        Field(name="days_since_previous_observation", dtype=Int64),
        *_meta_fields(),
    ],
    source=_source("source_air_quality_daily"),
    tags=_tags("air_quality_aoi_daily"),
    description=(
        "Surface PM2.5/PM10 and AQI per AOI/day (OpenAQ ground stations, QA-valid "
        "readings only). Rows exist only on days with a surface observation; AQI "
        "bands are scoped by aqi_standard (US EPA for UAE-GULF, CPCB NAQI for INDIA)."
    ),
)

trace_gas_column_aoi_daily = FeatureView(
    name="trace_gas_column_aoi_daily",
    entities=[aoi],
    ttl=timedelta(days=10),
    schema=[
        Field(name="no2_column_mean", dtype=Float32),
        Field(name="so2_column_mean", dtype=Float32),
        Field(name="co_column_mean", dtype=Float32),
        Field(name="o3_column_mean", dtype=Float32),
        Field(name="no2_column_7d_mean", dtype=Float32),
        Field(name="no2_column_change_per_day", dtype=Float32),
        Field(name="days_since_previous_observation", dtype=Int64),
        *_meta_fields(),
    ],
    source=_source("source_trace_gas_daily"),
    tags=_tags("trace_gas_column_aoi_daily"),
    description=(
        "Sentinel-5P TROPOMI tropospheric/total column densities (mol/m2) per AOI/day. "
        "Columns are not surface concentrations; CH4 is not provided by the serving "
        "contract."
    ),
)

dust_aoi_daily = FeatureView(
    name="dust_aoi_daily",
    entities=[aoi],
    ttl=timedelta(days=7),
    schema=[
        Field(name="aod_mean", dtype=Float32),
        Field(name="aod_max", dtype=Float32),
        Field(name="uv_aerosol_index_mean", dtype=Float32),
        Field(name="smoke_fraction", dtype=Float32),
        Field(name="dust_fraction", dtype=Float32),
        Field(name="aerosol_type", dtype=String),
        Field(name="wind_speed_mean", dtype=Float32),
        Field(name="wind_dir_dominant", dtype=Float32),
        Field(name="wind_u_ms", dtype=Float32),
        Field(name="wind_v_ms", dtype=Float32),
        Field(name="corridor_aod_max", dtype=Float32),
        Field(name="valid_fraction", dtype=Float32),
        Field(name="dust_severity_band", dtype=Int64),
        Field(name="dust_flag", dtype=Bool),
        Field(name="transport_flag", dtype=Bool),
        Field(name="aod_7d_mean", dtype=Float32),
        Field(name="aod_30d_mean", dtype=Float32),
        Field(name="aod_change_per_day", dtype=Float32),
        Field(name="wind_speed_7d_mean", dtype=Float32),
        Field(name="wind_speed_change_per_day", dtype=Float32),
        Field(name="dust_flag_7d_sum", dtype=Int64),
        Field(name="days_since_previous_observation", dtype=Int64),
        *_meta_fields(),
    ],
    source=_source("source_dust_daily"),
    tags=_tags("dust_aoi_daily"),
    description=(
        "MODIS MAIAC AOD with aerosol-model smoke/dust fractions, OMI/TROPOMI UV "
        "aerosol index and NASA POWER wind (u/v components for transport models). "
        "No transport score is inferred from missing wind observations."
    ),
)

climate_indicator_aoi_daily = FeatureView(
    name="climate_indicator_aoi_daily",
    entities=[aoi],
    ttl=timedelta(days=45),
    schema=[
        Field(name="lst_c", dtype=Float32),
        Field(name="lst_anomaly_c", dtype=Float32),
        Field(name="sst_c", dtype=Float32),
        Field(name="sst_anomaly_c", dtype=Float32),
        Field(name="ndvi_mean", dtype=Float32),
        Field(name="evi_mean", dtype=Float32),
        Field(name="ndwi_mean", dtype=Float32),
        Field(name="tree_cover_loss_ha", dtype=Float32),
        Field(name="desertification_proxy", dtype=Float32),
        Field(name="lst_anomaly_band", dtype=Int64),
        Field(name="warming_flag", dtype=Bool),
        Field(name="desertification_flag", dtype=Bool),
        Field(name="lst_anomaly_7d_mean", dtype=Float32),
        Field(name="lst_anomaly_change_per_day", dtype=Float32),
        Field(name="ndvi_30d_mean", dtype=Float32),
        Field(name="ndvi_change_per_day", dtype=Float32),
        Field(name="days_since_previous_observation", dtype=Int64),
        *_meta_fields(),
    ],
    source=_source("source_climate_indicator_daily"),
    tags=_tags("climate_indicator_aoi_daily"),
    description=(
        "AOI/day climate indicators (LST/SST anomalies, NDWI, desertification proxy) "
        "from the Phase 11b serving product, subject to the readiness gate."
    ),
)

vegetation_health_aoi_daily = FeatureView(
    name="vegetation_health_aoi_daily",
    entities=[aoi],
    ttl=timedelta(days=45),
    schema=[
        Field(name="ndvi_mean", dtype=Float32),
        Field(name="ndvi_max", dtype=Float32),
        Field(name="evi_mean", dtype=Float32),
        Field(name="ndvi_trend_30d", dtype=Float32),
        Field(name="valid_pixel_fraction", dtype=Float32),
        Field(name="ndvi_health_band", dtype=Int64),
        Field(name="crop_stress_flag", dtype=Bool),
        Field(name="crop_stress_applicable", dtype=Bool),
        Field(name="ndvi_30d_mean", dtype=Float32),
        Field(name="ndvi_change_per_day", dtype=Float32),
        Field(name="days_since_previous_observation", dtype=Int64),
        *_meta_fields(),
    ],
    source=_source("source_vegetation_health_daily"),
    tags=_tags("vegetation_health_aoi_daily"),
    description=(
        "Sentinel-2 NDVI per AOI/day (cloud-masked scenes only). crop_stress_flag "
        "is meaningful only where crop_stress_applicable is true (cropland AOIs)."
    ),
)

CLIMATE_FEATURE_VIEWS = [
    air_quality_aoi_daily,
    trace_gas_column_aoi_daily,
    dust_aoi_daily,
    climate_indicator_aoi_daily,
    vegetation_health_aoi_daily,
]
