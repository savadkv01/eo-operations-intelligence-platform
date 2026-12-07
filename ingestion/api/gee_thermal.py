"""Google Earth Engine thermal connectors for MODIS LST and NOAA OISST SST."""

from __future__ import annotations

from typing import Any

from ingestion.api.gee import EarthEngineStatsConnector
from ingestion.config.settings import settings


class GeeLstConnector(EarthEngineStatsConnector):
    source_code = "MODIS_LST"
    COLLECTION = "MODIS/061/MOD11A1"
    BAND = "LST_Day_1km"
    QC_BAND = "QC_Day"
    SCALE_M = 1000.0
    VALUE_SCALE = 0.02

    @staticmethod
    def kelvin_to_celsius(value: float) -> float:
        return round(value - 273.15, 4)

    def _ee_reduce_region(self, *, band: str, collection: str,
                          bbox: list[float], time_from: str,
                          time_to: str) -> dict[str, Any] | None:
        ee = self._ee_client()
        self._ensure_init()
        geometry = ee.Geometry.Rectangle(bbox)
        images = (ee.ImageCollection(collection)
                  .filterDate(time_from, time_to)
                  .filterBounds(geometry))

        def good_quality(image: Any) -> Any:
            image = ee.Image(image)
            mask = image.select(self.QC_BAND).bitwiseAnd(3).eq(0)
            return image.select(band).updateMask(mask).rename("index")

        masked = images.map(good_quality)
        if not self._retry_gee_call(lambda: masked.size().getInfo()):
            return None
        return self._summarize_image(masked.mean().rename("index"), geometry, ee)

    def fetch_raw(
        self,
        *,
        aoi_id: str = "AOI-DXB",
        bbox: list[float] | None = None,
        datetime_range: str = "2024-06-01T00:00:00Z/2024-06-07T23:59:59Z",
        **_: Any,
    ) -> tuple[list[dict[str, Any]], str]:
        aoi = bbox or settings.climate.bbox(aoi_id)
        buckets = self._daily_buckets(
            band=self.BAND,
            collection=self.COLLECTION,
            bbox=aoi,
            datetime_range=datetime_range,
        )
        records = []
        for bucket in buckets:
            stats = bucket["outputs"]["index"]["bands"]["B0"]["stats"]
            for key in ("mean", "min", "max"):
                if stats.get(key) is not None:
                    stats[key] = self.kelvin_to_celsius(stats[key])
            enriched = dict(bucket)
            enriched.update({
                "index": "LST",
                "aoi_id": aoi_id,
                "bbox": aoi,
                "collection": self.COLLECTION,
                "unit": "degC",
                "qa_mask": "QC_Day_bits0_1_clear",
            })
            records.append(enriched)
        return records, "json"


class GeeSstConnector(EarthEngineStatsConnector):
    source_code = "NOAA_OISST"
    COLLECTION = "NOAA/CDR/OISST/V2_1"
    BAND = "sst"
    SCALE_M = 25000.0
    VALUE_SCALE = 0.01

    def _ee_reduce_region(self, *, band: str, collection: str,
                          bbox: list[float], time_from: str,
                          time_to: str) -> dict[str, Any] | None:
        raise RuntimeError(
            "OISST ice-mask semantics are not verified; SST ingestion is disabled"
        )

    def fetch_raw(
        self,
        *,
        aoi_id: str = "AOI-GULF",
        bbox: list[float] | None = None,
        datetime_range: str = "2024-06-01T00:00:00Z/2024-06-07T23:59:59Z",
        **_: Any,
    ) -> tuple[list[dict[str, Any]], str]:
        raise RuntimeError(
            "OISST ice-mask semantics are not verified; SST ingestion is disabled"
        )
