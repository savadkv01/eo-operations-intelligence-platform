"""GEE MODIS/VIIRS Aerosol Optical Depth connector — free Sentinel Hub alternative.

Lands the same ``obs_aerosol`` Bronze buckets as
:class:`ingestion.api.modis_aod.ModisAodConnector`, sourced from Google Earth
Engine's MODIS MAIAC AOD collection (``MODIS/061/MCD19A2_GRANULES``, band
``Optical_Depth_055``) instead of the Sentinel Hub Statistical API, whose MODIS
AOD collection is account-dependent / not entitled on the free plan.

The MAIAC band stores AOD scaled by 1000 as an integer, so ``VALUE_SCALE=0.001``
converts it back to the physical 0–5 range the Silver ``clean_aerosol`` cleaner
expects. Source code is kept as ``MODIS_AOD`` so all downstream layers are
unchanged.
"""

from __future__ import annotations

from datetime import timedelta
import math
from typing import Any

from ingestion.api.gee import EarthEngineStatsConnector
from ingestion.config.settings import settings


class GeeAodConnector(EarthEngineStatsConnector):
    source_code = "MODIS_AOD"
    rate_limit_per_s = 2
    #: MAIAC native grid ~ 1 km.
    SCALE_M = 1000.0
    #: MCD19A2 Optical_Depth_055 scale factor (raw = AOD * 1000).
    VALUE_SCALE = 0.001

    #: Default AOD collection + band (configurable per sensor / account).
    COLLECTION = "MODIS/061/MCD19A2_GRANULES"
    BAND = "Optical_Depth_055"
    #: MAIAC per-pixel QA: keep only AOD_QA bits 0-2 == 1 (clear) and bits
    #: 8-11 == 0 (best-quality AOD). Records are stamped with this mask id.
    QA_BAND = "AOD_QA"
    QA_MASK = "maiac_clear_bestqa_v1"
    #: AOD_QA bits 13-14 = MAIAC aerosol model (0 background, 1 smoke, 2 dust).
    #: Each bucket reports the share of QA-passing pixels retrieved with the smoke
    #: and dust models, so Gold can tell smoke from mineral dust (L5 / D-07).
    AEROSOL_MODEL = "maiac_aod_qa_bits13_14_v1"
    AEROSOL_MODEL_SHIFT = 13
    SMOKE_MODEL = 1
    DUST_MODEL = 2
    #: Sensors this connector can source AOD from (stamped onto the record).
    SENSORS = ("MODIS", "VIIRS")

    def fetch_raw(self, *, aoi_id: str = "AOI-DXB",
                  bbox: list[float] | None = None,
                  sensor: str = "MODIS",
                  datetime_range: str = "2024-06-01T00:00:00Z/2024-06-07T23:59:59Z",
                  collection: str | None = None,
                  band: str | None = None,
                  **_: Any) -> tuple[list[dict[str, Any]], str]:
        sensor_code = sensor.upper()
        if sensor_code not in self.SENSORS:
            raise ValueError(
                f"unknown sensor {sensor!r}; choose from {list(self.SENSORS)}"
            )
        aoi = bbox or settings.climate.bbox(aoi_id)
        coll = collection or self.COLLECTION
        aod_band = band or self.BAND
        buckets = self._daily_buckets(
            band=aod_band, collection=coll, bbox=aoi, datetime_range=datetime_range
        )
        records: list[dict[str, Any]] = []
        for bucket in buckets:
            enriched = dict(bucket)
            enriched["product"] = "AOD"
            enriched["aoi_id"] = aoi_id
            enriched["bbox"] = aoi
            enriched["collection"] = coll
            enriched["sensor"] = sensor_code
            enriched["unit"] = "unitless"
            if coll == self.COLLECTION:
                enriched["qa_mask"] = self.QA_MASK
                enriched["aerosol_model"] = self.AEROSOL_MODEL
            records.append(enriched)
        return records, "json"

    def fetch_station_buffers(
        self,
        *,
        stations: list[dict[str, Any]],
        aoi_id: str,
        bbox: list[float] | None = None,
        datetime_range: str = "2024-06-01T00:00:00Z/2024-06-07T23:59:59Z",
        buffer_m: float = 10_000,
    ) -> tuple[list[dict[str, Any]], str]:
        """Return one MAIAC AOD bucket per station and UTC day.

        ``stations`` must contain source-provided IDs and coordinates, either
        as OpenAQ location records or as ``station_id``/``latitude``/
        ``longitude`` mappings. Coordinates are used only to construct the
        requested buffer; their temporal validity is never inferred. When
        explicit coordinate-validity dates are supplied, they are preserved
        and checked, but remain caller-declared rather than independently
        verified.

        Each day with imagery is reduced for all station buffers in one
        ``reduceRegions`` request. Unlike :meth:`fetch_raw`, these records have
        station-buffer spatial support and must not be interpreted as AOI
        averages. Days without imagery are emitted with null AOD so missingness
        remains visible.
        """
        if not aoi_id:
            raise ValueError("aoi_id is required for station-buffer AOD")
        if not math.isfinite(float(buffer_m)) or buffer_m <= 0:
            raise ValueError("buffer_m must be a positive finite distance")
        sensor_code = "MODIS"
        coll = self.COLLECTION
        aod_band = self.BAND

        aoi = bbox or settings.climate.bbox(aoi_id)
        if len(aoi) != 4:
            raise ValueError("bbox must contain [west, south, east, north]")
        west, south, east, north = (float(value) for value in aoi)
        if not (-180 <= west < east <= 180 and -90 <= south < north <= 90):
            raise ValueError("bbox coordinates are invalid")

        station_rows = self._normalize_station_metadata(stations, aoi)
        if not station_rows:
            return [], "json"

        start_s, _, end_s = datetime_range.partition("/")
        start = self._parse_day(start_s).date()
        end = self._parse_day(end_s or start_s).date()
        if end < start:
            raise ValueError("datetime_range end precedes start")

        records: list[dict[str, Any]] = []
        day = start
        while day <= end:
            day_start = day.strftime("%Y-%m-%dT00:00:00Z")
            day_end = (day + timedelta(days=1)).strftime("%Y-%m-%dT00:00:00Z")
            daily_stats = self._ee_reduce_station_buffers(
                band=aod_band,
                collection=coll,
                bbox=aoi,
                time_from=day_start,
                time_to=day_end,
                stations=station_rows,
                buffer_m=float(buffer_m),
            )
            for station in station_rows:
                stats = daily_stats.get(station["station_id"]) if daily_stats else None
                valid_count = _as_int(stats.get("sampleCount")) if stats else 0
                total_count = _as_int(stats.get("totalPixelCount")) if stats else None
                mean = _as_float(stats.get("mean")) if stats else None
                no_data_count = (
                    max(total_count - valid_count, 0)
                    if total_count is not None and valid_count is not None
                    else None
                )
                valid_fraction = (
                    round(valid_count / total_count, 6)
                    if valid_count is not None and total_count
                    else None
                )
                if daily_stats is None:
                    status = "no_imagery"
                elif station["station_id"] not in daily_stats:
                    status = "missing_reduction_result"
                elif valid_count == 0:
                    status = "no_valid_pixels"
                elif mean is None:
                    status = "missing_summary"
                else:
                    status = "valid"
                properties = station["properties"]
                record = {
                    "interval": {"from": day_start, "to": day_end},
                    "outputs": {
                        "index": {
                            "bands": {
                                "B0": {
                                    "stats": {
                                        "mean": mean,
                                        "min": _as_float(stats.get("min")) if stats else None,
                                        "max": _as_float(stats.get("max")) if stats else None,
                                        "stDev": _as_float(stats.get("stDev")) if stats else None,
                                        "sampleCount": valid_count or 0,
                                        "noDataCount": no_data_count,
                                        "smokeFraction": (
                                            _as_float(stats.get("smokeFraction")) if stats else None
                                        ),
                                        "dustFraction": (
                                            _as_float(stats.get("dustFraction")) if stats else None
                                        ),
                                    }
                                }
                            }
                        }
                    },
                    "product": "AOD",
                    "aoi_id": aoi_id,
                    "bbox": aoi,
                    "collection": coll,
                    "sensor": sensor_code,
                    "unit": "unitless",
                    "qa_mask": self.QA_MASK,
                    "aerosol_model": self.AEROSOL_MODEL,
                    "spatial_support": "station_buffer",
                    "pairing_grain": "station_id_utc_day",
                    "station_id": station["station_id"],
                    "locationId": properties["location_id"],
                    "station_name": properties["station_name"],
                    "coordinates": {
                        "latitude": properties["latitude"],
                        "longitude": properties["longitude"],
                    },
                    "station_coordinate_source": properties["coordinate_source"],
                    "station_coordinate_validity": _coordinate_validity_for_day(
                        properties["coordinate_valid_from"],
                        properties["coordinate_valid_to"],
                        day.isoformat(),
                    ),
                    "station_coordinate_valid_from": properties["coordinate_valid_from"],
                    "station_coordinate_valid_to": properties["coordinate_valid_to"],
                    "coordinate_validity_evidence": properties["coordinate_validity_evidence"],
                    "buffer_radius_m": float(buffer_m),
                    "is_monitor": properties["is_monitor"],
                    "monitor_status_source": properties["monitor_status_source"],
                    "aod_observation_status": status,
                    "valid_fraction": valid_fraction,
                    "sample_count": valid_count or 0,
                    "total_pixel_count": total_count,
                    "smoke_fraction": (
                        _as_float(stats.get("smokeFraction")) if stats else None
                    ),
                    "dust_fraction": (
                        _as_float(stats.get("dustFraction")) if stats else None
                    ),
                }
                records.append(record)
            day += timedelta(days=1)
        return records, "json"

    @staticmethod
    def _normalize_station_metadata(
        stations: list[dict[str, Any]],
        bbox: list[float],
    ) -> list[dict[str, Any]]:
        """Validate caller-supplied station identity and coordinates."""
        normalized: list[dict[str, Any]] = []
        seen: set[str] = set()
        west, south, east, north = (float(value) for value in bbox)
        for station in stations:
            if not isinstance(station, dict):
                raise ValueError("each station must be a metadata mapping")
            station_id = (
                station.get("station_id")
                or station.get("location_id")
                or station.get("locationId")
                or station.get("id")
            )
            if station_id is None or str(station_id).strip() == "":
                raise ValueError("each station requires a source-provided station ID")
            station_id = str(station_id)
            if station_id in seen:
                raise ValueError(f"duplicate station ID: {station_id}")
            seen.add(station_id)

            coordinates = station.get("coordinates") or {}
            latitude = _as_float(
                coordinates.get("latitude", station.get("latitude"))
                if isinstance(coordinates, dict)
                else station.get("latitude")
            )
            longitude = _as_float(
                coordinates.get("longitude", station.get("longitude"))
                if isinstance(coordinates, dict)
                else station.get("longitude")
            )
            if latitude is None or longitude is None:
                raise ValueError(f"station {station_id} requires explicit coordinates")
            if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
                raise ValueError(f"station {station_id} has invalid coordinates")
            if not (west <= longitude <= east and south <= latitude <= north):
                raise ValueError(f"station {station_id} coordinates fall outside the AOI bbox")

            valid_from = station.get("station_coordinate_valid_from")
            if valid_from is None:
                valid_from = station.get("coordinates_valid_from")
            valid_to = station.get("station_coordinate_valid_to")
            if valid_to is None:
                valid_to = station.get("coordinates_valid_to")
            valid_from = _iso_date_or_none(valid_from)
            valid_to = _iso_date_or_none(valid_to)
            if valid_from and valid_to and valid_to < valid_from:
                raise ValueError(f"station {station_id} coordinate-validity interval is reversed")
            normalized.append({
                "station_id": station_id,
                "properties": {
                    "location_id": station.get("locationId", station.get("id", station_id)),
                    "station_name": station.get("station_name", station.get("name")),
                    "latitude": latitude,
                    "longitude": longitude,
                    "coordinate_source": (
                        station.get("station_coordinate_source")
                        or station.get("coordinate_source")
                        or "caller_supplied_metadata"
                    ),
                    "coordinate_valid_from": valid_from,
                    "coordinate_valid_to": valid_to,
                    "coordinate_validity_evidence": station.get(
                        "coordinate_validity_evidence"
                    ),
                    "is_monitor": station.get("is_monitor", station.get("isMonitor")),
                    "monitor_status_source": station.get("monitor_status_source"),
                },
            })
        return normalized

    def _ee_reduce_station_buffers(
        self,
        *,
        band: str,
        collection: str,
        bbox: list[float],
        time_from: str,
        time_to: str,
        stations: list[dict[str, Any]],
        buffer_m: float,
    ) -> dict[str, dict[str, Any]] | None:  # pragma: no cover - live GEE path
        """Reduce all source-provided station buffers in one request for a day."""
        ee = self._ee_client()
        self._ensure_init()
        aoi_geometry = ee.Geometry.Rectangle(bbox)
        image_collection = (
            ee.ImageCollection(collection)
            .filterDate(time_from, time_to)
            .filterBounds(aoi_geometry)
        )
        if not self._retry_gee_call(lambda: image_collection.size().getInfo()):
            return None

        features = []
        for station in stations:
            props = station["properties"]
            geometry = ee.Geometry.Point([props["longitude"], props["latitude"]]).buffer(
                buffer_m
            )
            features.append(ee.Feature(geometry, {"station_id": station["station_id"]}))
        station_features = ee.FeatureCollection(features)
        qa_band = self.QA_BAND

        def masked(image: Any) -> Any:
            image = ee.Image(image)
            qa = image.select(qa_band)
            model = self.maiac_aerosol_model(qa)
            aod = image.select(band).multiply(self.VALUE_SCALE).rename("index")
            aod = aod.updateMask(self.maiac_qa_ok(ee, qa))
            smoke = model.eq(self.SMOKE_MODEL).rename("smoke").updateMask(
                self.maiac_qa_ok(ee, qa)
            )
            dust = model.eq(self.DUST_MODEL).rename("dust").updateMask(
                self.maiac_qa_ok(ee, qa)
            )
            return aod.addBands(smoke).addBands(dust)

        composite = image_collection.map(masked).mean()
        projection = image_collection.first().select(band).projection()
        total = ee.Image.constant(1).rename("total").reproject(projection)
        reducer_image = composite.addBands(total)
        reducer = (
            ee.Reducer.mean()
            .combine(ee.Reducer.minMax(), sharedInputs=True)
            .combine(ee.Reducer.stdDev(), sharedInputs=True)
            .combine(ee.Reducer.count(), sharedInputs=True)
        )
        reduced = self._retry_gee_call(
            lambda: reducer_image.reduceRegions(
                collection=station_features,
                reducer=reducer,
                scale=self.SCALE_M,
                crs=projection,
                tileScale=4,
            ).getInfo()
        ) or {}
        output: dict[str, dict[str, Any]] = {}
        for feature in reduced.get("features", []):
            props = feature.get("properties", {})
            station_id = str(props.get("station_id"))
            valid_count = _as_int(props.get("index_count")) or 0
            total_count = _as_int(props.get("total_count"))
            output[station_id] = {
                "mean": props.get("index_mean"),
                "min": props.get("index_min"),
                "max": props.get("index_max"),
                "stDev": props.get("index_stdDev"),
                "sampleCount": valid_count,
                "totalPixelCount": total_count,
                "smokeFraction": props.get("smoke_mean"),
                "dustFraction": props.get("dust_mean"),
            }
        return output

    @staticmethod
    def maiac_qa_ok(ee: Any, qa: Any) -> Any:
        """Per-pixel boolean: MAIAC cloud mask clear AND best-quality AOD."""
        cloud = qa.bitwiseAnd(0b111)
        aod_qa = qa.rightShift(8).bitwiseAnd(0b1111)
        return cloud.eq(1).And(aod_qa.eq(0))

    @classmethod
    def maiac_aerosol_model(cls, qa: Any) -> Any:
        """Per-pixel MAIAC aerosol model code (AOD_QA bits 13-14)."""
        return qa.rightShift(cls.AEROSOL_MODEL_SHIFT).bitwiseAnd(0b11)

    def _ee_reduce_region(self, *, band: str, collection: str,
                          bbox: list[float], time_from: str,
                          time_to: str) -> dict[str, Any] | None:  # pragma: no cover
        if collection != self.COLLECTION:
            return super()._ee_reduce_region(band=band, collection=collection, bbox=bbox,
                                             time_from=time_from, time_to=time_to)
        ee = self._ee_client()
        self._ensure_init()
        geom = ee.Geometry.Rectangle(bbox)
        coll = (ee.ImageCollection(collection)
                .filterDate(time_from, time_to)
                .filterBounds(geom))
        if not self._retry_gee_call(lambda: coll.size().getInfo()):
            return None
        qa_band = self.QA_BAND

        def masked(image: Any) -> Any:
            image = ee.Image(image)
            qa = image.select(qa_band)
            model = self.maiac_aerosol_model(qa)
            return (image.select(band).rename("index")
                    .addBands(model.eq(self.SMOKE_MODEL).rename("smoke"))
                    .addBands(model.eq(self.DUST_MODEL).rename("dust"))
                    .updateMask(self.maiac_qa_ok(ee, qa)))

        composite = coll.map(masked).mean()
        stats = self._summarize_image(composite.select("index"), geom, ee)
        if stats is None:
            return None
        fractions = self._retry_gee_call(
            lambda: composite.select(["smoke", "dust"]).reduceRegion(
                reducer=ee.Reducer.mean(),
                geometry=geom,
                scale=self.SCALE_M,
                bestEffort=True,
                maxPixels=self.MAX_PIXELS,
            ).getInfo()
        ) or {}
        stats["smokeFraction"] = fractions.get("smoke")
        stats["dustFraction"] = fractions.get("dust")
        return stats


def _as_float(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def _as_int(value: Any) -> int | None:
    number = _as_float(value)
    return int(number) if number is not None else None


def _iso_date_or_none(value: Any) -> str | None:
    if value in (None, ""):
        return None
    from datetime import date

    try:
        return date.fromisoformat(str(value)[:10]).isoformat()
    except ValueError as exc:
        raise ValueError(f"coordinate validity dates must be ISO dates: {value!r}") from exc


def _coordinate_validity_for_day(
    valid_from: str | None,
    valid_to: str | None,
    day: str,
) -> str:
    if valid_from is None and valid_to is None:
        return "unknown"
    if valid_from is None or valid_to is None:
        return "incomplete_declared_interval"
    if valid_from <= day <= valid_to:
        return "within_declared_interval"
    return "outside_declared_interval"
