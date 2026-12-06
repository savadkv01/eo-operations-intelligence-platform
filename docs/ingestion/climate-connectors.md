# Climate / Dust / Air-Quality Connectors (Phase 8b)

Tabular / statistical-API connectors that land the atmospheric column (air
quality, trace gases, aerosols) into Bronze **identically to the existing
sources** — one JSONL record per bucket wrapped in the standard
`BronzeEnvelope`. No binary/NetCDF landing; AOI-bounded requests only (16 GB
budget). Design contracts: [docs/data-modeling/climate/](../data-modeling/climate/README.md).

## Connectors

| Source | Connector | Auth | Grain landed | Bronze `_source` |
| --- | --- | --- | --- | --- |
| OpenAQ (ground air quality) | [ingestion/api/openaq.py](../../ingestion/api/openaq.py) | `OPENAQ_API_KEY` | 1 record / (station, parameter, timestamp) | `OPENAQ` |
| NASA POWER (weather/wind) | [ingestion/api/nasa_power.py](../../ingestion/api/nasa_power.py) | None | 1 record / (AOI, parameter, day) at representative point | `POWER` |
| Sentinel-5P / TROPOMI (trace gases) | [ingestion/api/gee_s5p.py](../../ingestion/api/gee_s5p.py) | Google Earth Engine service account | 1 record / (AOI, product, day bucket) | `TROPOMI` |
| MODIS / VIIRS AOD | [ingestion/api/gee_aod.py](../../ingestion/api/gee_aod.py) | Google Earth Engine service account | 1 record / (AOI, day bucket) | `MODIS_AOD` |

OpenAQ subclasses the Phase 8 base classes and reuses the resilient
[`HttpClient`](../../ingestion/common/http.py) (retry/backoff + `RateLimiter`).
On-demand runs use the source's last successful date window with a three-day
overlap; the request-page budget scales with the range and reports any cap.

### Sentinel-2 scenes and indices

The full-run ingestion driver uses Google Earth Engine's
`COPERNICUS/S2_SR_HARMONIZED` collection for AOI-bounded Sentinel-2 scene
metadata and daily NDVI/NDWI/NBR statistics. The connectors preserve the
existing `SENTINELHUB` and `SENTINELHUB_STATS` Bronze source codes and
Silver-compatible record shapes, so downstream schemas remain unchanged.
Index statistics use a 250 m reduction scale and mask no-data, saturated,
cloud-shadow, cloud, cirrus, and snow SCL classes. GEE access was confirmed
live; the Sentinel Hub OAuth token endpoint issues a token, but the account's
Catalog API returns `403 Invalid or expired account`. Sentinel Hub remains
available as an optional backend after account access is restored.

### Atmospheric backend: Google Earth Engine (free) vs Sentinel Hub

Sentinel-5P (trace gases) and MODIS/VIIRS AOD are sourced from **Google Earth
Engine (GEE)** — free for non-commercial / research use — because their
collections (`sentinel-5p-l2`, MODIS AOD) are **not entitled** on the free /
CDSE Sentinel Hub plan (the commercial Sentinel Hub carries them but is paid
after a 30-day trial). The GEE connectors
([`gee_s5p.py`](../../ingestion/api/gee_s5p.py),
[`gee_aod.py`](../../ingestion/api/gee_aod.py)) extend
[`EarthEngineStatsConnector`](../../ingestion/api/gee.py), which runs one
`reduceRegion` per UTC day over the AOI and emits the **identical
Statistical-API bucket shape** the Silver cleaners already consume — so the
source codes stay `TROPOMI` / `MODIS_AOD` and every Silver / Gold / serving / BI
layer downstream is unchanged.

The original Sentinel-Hub-based connectors
([`tropomi.py`](../../ingestion/api/tropomi.py),
[`modis_aod.py`](../../ingestion/api/modis_aod.py)) are retained for operators
who hold a paid Sentinel Hub subscription; swap the connector class in the DAG /
runner to use them.

## Configuration

AOIs, pollutant lists, and product lists are centralized in
[`ingestion/config/settings.py`](../../ingestion/config/settings.py)
(`settings.climate`):

- **AOIs** — named bounding boxes `[min_lon, min_lat, max_lon, max_lat]` for the
  UAE primary AOIs and the upwind dust-source corridors (from
  [Phase 5b AOI strategy](../source-data-analysis/climate/02-aoi-strategy.md)).
- **`openaq_pollutants`** — `pm25, pm10, o3, no2, co, so2`.
- **`tropomi_products`** — `NO2, SO2, CO, O3, CH4, AER_AI`.
- OpenAQ location discovery paginates within a configurable location cap; cap
  and measurement-page truncation are logged so station coverage is observable.
- NASA POWER tasks request daily `WS2M` and `WD2M` at each configured AOI
  bounding-box centroid. These are representative point observations, not AOI
  spatial averages.
- The manual POWER DAG uses a per-AOI successful watermark with a seven-day
  overlap. For a historical backfill, trigger it with `dag_run.conf` containing
  ISO dates, for example `{"start":"2024-06-01","end":"2024-06-30"}`; Silver
  deduplication retains one row per AOI, parameter, and date.

Credentials (no secrets in code — set in `.env` / `infrastructure/env/.env`):

```dotenv
OPENAQ_API_KEY=            # free key: https://docs.openaq.org
# Google Earth Engine (free, non-commercial) — Sentinel-5P + MODIS AOD backend
GEE_PROJECT=              # Google Cloud project with the Earth Engine API enabled
GEE_SERVICE_ACCOUNT=      # service-account email
GEE_KEY_FILE=             # path to the service-account JSON key
# Optional: only needed to fall back to the paid Sentinel Hub backend
SENTINELHUB_CLIENT_ID=
SENTINELHUB_CLIENT_SECRET=
```

> **Enabling GEE (free).** Create a Google Cloud project, enable the *Earth
> Engine API*, register the project for Earth Engine (non-commercial), create a
> service account, grant it the *Earth Engine Resource Viewer* role, and
> download its JSON key. The connectors authenticate with
> `ee.ServiceAccountCredentials` — no interactive login on the runner.

> **AOD collection note.** `GeeAodConnector` defaults to
> `MODIS/061/MCD19A2_GRANULES` band `Optical_Depth_055` (scaled ×0.001 to the
> physical 0–5 range); `COLLECTION` / `BAND` are configurable per account /
> sensor. Sentinel-5P products map to their NRTI/OFFL collections in
> `GeeS5pConnector.PRODUCTS`.

> **Freshness and late arrivals.** NO₂ uses the faster
> `COPERNICUS/S5P/NRTI/L3_NO2` collection and falls back to the OFFL collection
> for days without NRTI imagery. Other configured Sentinel-5P products use
> OFFL; CH₄ is OFFL-only. Manual ingestion windows overlap the last successful
> range (seven days for TROPOMI/MODIS AOD) to capture late-published data;
> downstream Silver deduplicates by its natural key. OpenAQ sensor queries use
> the v3 `datetime_from` / `datetime_to` filters. Failed or capped requests do
> not advance the per-source watermark. These policies improve ingestion
> coverage but do not waive the source freshness SLAs in
> [quality-kpis.md](../../quality/monitoring/quality-kpis.md).

## Pre-flight verification

Reachability/credential checks are registered in
[`tools/datasource-preflight/sources.py`](../../tools/datasource-preflight/sources.py):

```bash
cd tools/datasource-preflight
python preflight.py --only openaq tropomi modis gee   # subset
python preflight.py                                    # all sources
```

Missing credentials produce `SKIP` (not `FAIL`), matching the existing tool
behavior.

## Running a connector (batch → Bronze)

Connectors are sink-agnostic; the shared
[`run_connector_to_bronze`](../../ingestion/batch/ingest_task.py) task lands
envelopes via `LandingZoneWriter`:

```python
from ingestion.api.openaq import OpenAqConnector
from ingestion.batch.ingest_task import run_connector_to_bronze

run_connector_to_bronze(OpenAqConnector(), aoi_id="AOI-DXB",
                        date_from="2024-06-01", date_to="2024-06-07")
```

```python
from ingestion.api.gee_s5p import GeeS5pConnector
run_connector_to_bronze(GeeS5pConnector(), aoi_id="AOI-AUH", product="NO2",
                        datetime_range="2024-06-01T00:00:00Z/2024-06-07T23:59:59Z")
```

```python
from ingestion.api.gee_aod import GeeAodConnector
run_connector_to_bronze(GeeAodConnector(), aoi_id="AOI-DESERT", sensor="MODIS",
                        datetime_range="2024-06-01T00:00:00Z/2024-06-07T23:59:59Z")
```

Objects land under `s3://bronze/<SOURCE>/ingest_date=YYYY-MM-DD/<batch_id>/part-*.jsonl`.

## Orchestration (Airflow, manual)

All listed DAGs have `schedule=None` and use retry + exponential backoff via
`_defaults.DEFAULT_ARGS`. Successful date windows are persisted per AOI/product
in `metadata.pipeline_watermark`; the first trigger keeps each DAG's existing
bounded lookback.

| DAG id | Connector | Tasks |
| --- | --- | --- |
| `ingest_openaq` | OpenAQ | one per urban AOI |
| `ingest_nasa_power` | NASA POWER | one per configured AOI representative point |
| `ingest_tropomi` | TROPOMI | one per (AOI × product) |
| `ingest_modis_aod` | MODIS/VIIRS AOD | one per AOI (incl. dust corridors) |
| `ingest_gee_sentinel2` | Sentinel-2 via GEE | scenes, NDVI, then NDWI over the Dubai AOI |

Files: [ingestion/batch/dags/](../../ingestion/batch/dags/) —
`openaq_ingest_dag.py`, `tropomi_ingest_dag.py`, `modis_aod_ingest_dag.py`,
`gee_sentinel2_ingest_dag.py`.

## Tests

Offline unit tests (mocked `HttpClient`, no network) cover record shaping,
`_event_ts`, AOI/param handling, unit stamping, and pagination:

```bash
cd ingestion
make test        # or: python -m pytest tests/test_openaq.py tests/test_tropomi.py tests/test_modis_aod.py
```

## Scope

In scope (Strategy A — tabular/statistical): OpenAQ, TROPOMI, MODIS/VIIRS AOD.
Deferred (out of scope, not implemented here): CAMS/ERA5 raw NetCDF, geostationary
SEVIRI/Himawari. Transformations are Phase 9b — this phase only lands raw Bronze.
