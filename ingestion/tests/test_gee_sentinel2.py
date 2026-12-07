"""GEE Sentinel-2 connectors use injected metadata/statistics functions offline."""

import pytest

from ingestion.api.gee_sentinel2 import (
    GeeSentinel2IndexConnector,
    GeeSentinel2SceneConnector,
)
from transformation.batch.bronze_to_silver import silver_index, silver_scene


def _canned_stats(**kwargs):
    return {
        "mean": 0.42, "min": 0.1, "max": 0.8, "stDev": 0.12,
        "sampleCount": 75, "noDataCount": 25,
    }


def test_scene_connector_stamps_stac_metadata_and_event_time():
    seen = {}

    def scene_fn(**kwargs):
        seen.update(kwargs)
        return [{
            "type": "Feature",
            "id": "S2A_20261029",
            "collection": "sentinel-2-l2a",
            "bbox": kwargs["bbox"],
            "properties": {
                "datetime": "2026-10-29T07:02:45Z",
                "eo:cloud_cover": 19.5,
                "platform": "sentinel-2",
                "provider": "Google Earth Engine",
            },
        }]

    connector = GeeSentinel2SceneConnector(scene_fn=scene_fn)
    envelope = connector.ingest(
        bbox=[54.9, 24.8, 55.6, 25.4],
        datetime_range="2026-10-20T00:00:00Z/2026-10-30T23:59:59Z",
        limit=10,
    )[0]
    assert envelope._source == "SENTINELHUB"
    assert envelope._event_ts == "2026-10-29T07:02:45Z"
    assert envelope.payload["collection"] == "sentinel-2-l2a"
    assert seen["limit"] == 10
    silver_record = dict(envelope.payload, _source=envelope._source)
    assert silver_scene([silver_record]).rows[0]["cloud_cover"] == 19.5


def test_index_connector_emits_silver_compatible_buckets():
    connector = GeeSentinel2IndexConnector(stats_fn=_canned_stats)
    envelope = connector.ingest(
        index="NDVI", bbox=[54.9, 24.8, 55.6, 25.4],
        datetime_range="2026-10-29T00:00:00Z/2026-10-29T23:59:59Z",
    )[0]
    assert envelope._source == "SENTINELHUB_STATS"
    assert envelope._event_ts == "2026-10-29T00:00:00Z"
    assert envelope.payload["collection"] == "COPERNICUS/S2_SR_HARMONIZED"
    result = silver_index([envelope.payload])
    assert len(result.rows) == 1
    assert result.rows[0]["valid_pixel_fraction"] == 0.75


def test_index_connector_rejects_unknown_index():
    with pytest.raises(ValueError, match="unknown index"):
        GeeSentinel2IndexConnector(stats_fn=_canned_stats).ingest(index="AOD")


def test_ndwi_records_carry_permanent_water_mask_through_silver():
    def masked_stats(**kwargs):
        return {**_canned_stats(**kwargs), "waterFraction": 0.04,
                "permanentWaterFraction": 0.55}

    envelope = GeeSentinel2IndexConnector(stats_fn=masked_stats).ingest(
        index="NDWI", bbox=[54.9, 24.8, 55.6, 25.4],
        datetime_range="2026-10-29T00:00:00Z/2026-10-29T23:59:59Z",
    )[0]
    assert envelope.payload["water_mask"] == GeeSentinel2IndexConnector.WATER_MASK
    row = silver_index([envelope.payload]).rows[0]
    assert (row["water_fraction"], row["permanent_water_fraction"]) == (0.04, 0.55)

    ndvi = GeeSentinel2IndexConnector(stats_fn=masked_stats).ingest(
        index="NDVI", bbox=[54.9, 24.8, 55.6, 25.4],
        datetime_range="2026-10-29T00:00:00Z/2026-10-29T23:59:59Z",
    )[0]
    assert "water_mask" not in ndvi.payload


def test_scene_connector_rejects_nonpositive_limit():
    with pytest.raises(ValueError, match="limit must be positive"):
        GeeSentinel2SceneConnector(scene_fn=lambda **kwargs: []).ingest(limit=0)


def test_index_band_order_passes_first_minus_second_to_earth_engine(monkeypatch):
    from ingestion.api.gee_sentinel2 import GeeSentinel2IndexConnector

    calls = []

    class Chain:
        def __getattr__(self, _name):
            return lambda *_a, **_k: self

    class FakeImage(Chain):
        def normalizedDifference(self, bands):
            calls.append(list(bands))
            return Chain()

    class FakeCollection(Chain):
        def map(self, fn):
            fn(FakeImage())
            return self

        def size(self):
            return type("N", (), {"getInfo": lambda _s: 0})()

    class FakeEE:
        Geometry = type("G", (), {"Rectangle": staticmethod(lambda _b: object())})
        ImageCollection = staticmethod(lambda _c: FakeCollection())
        Image = staticmethod(lambda image: image)

    conn = GeeSentinel2IndexConnector.__new__(GeeSentinel2IndexConnector)
    monkeypatch.setattr(conn, "_ee_client", lambda: FakeEE, raising=False)
    monkeypatch.setattr(conn, "_ensure_init", lambda: None, raising=False)
    for band in ("NDVI", "NDWI"):
        conn._ee_reduce_region(band=band, collection="c", bbox=[0, 0, 1, 1],
                               time_from="2026-11-01", time_to="2026-11-02")

    # NDVI = (NIR B8 - Red B4); McFeeters NDWI = (Green B3 - NIR B8).
    assert calls == [["B8", "B4"], ["B3", "B8"]]


@pytest.mark.parametrize(
    ("bands", "scl", "expected"),
    [
        ({"B8": 6000, "B4": 2000, "B2": 1000}, 4, 2.5 * 0.4 / 2.05),
        ({"B8": 10000, "B4": 0, "B2": 0}, 4, 1.0),
        ({"B8": 6000, "B4": 2000, "B2": 1000}, 9, None),
    ],
)
def test_evi_reflectance_scaling_clamp_and_scl_mask(monkeypatch, bands, scl, expected):
    class Pixel:
        def __init__(self, value):
            self.value = value
        def neq(self, other):
            return Pixel(self.value != other)
        def And(self, other):
            return Pixel(self.value and other.value)
        def subtract(self, other):
            return Pixel(self.value - (other.value if isinstance(other, Pixel) else other))
        def multiply(self, other):
            return Pixel(self.value * other)
        def divide(self, other):
            return Pixel(self.value / (other.value if isinstance(other, Pixel) else other))
        def add(self, other):
            return Pixel(self.value + (other.value if isinstance(other, Pixel) else other))
        def rename(self, _name):
            return self
        def clamp(self, low, high):
            return Pixel(max(low, min(high, self.value)))
        def updateMask(self, mask):
            return Pixel(self.value if mask.value else None)

    class Image:
        def __init__(self, values):
            self.values = values
        def select(self, name):
            return Pixel(self.values[name])
        def divide(self, divisor):
            return Image({name: value / divisor for name, value in self.values.items()})

    class Collection:
        def filterDate(self, *_args):
            return self
        def filterBounds(self, *_args):
            return self
        def map(self, fn):
            self.result = fn(Image({**bands, "SCL": scl}))
            return self
        def size(self):
            return type("N", (), {"getInfo": lambda _self: 1})()
        def mean(self):
            return self.result

    class FakeEE:
        Geometry = type("G", (), {"Rectangle": staticmethod(lambda _bbox: object())})
        ImageCollection = staticmethod(lambda _collection: Collection())
        Image = staticmethod(lambda image: image)

    connector = GeeSentinel2IndexConnector()
    monkeypatch.setattr(connector, "_ee_client", lambda: FakeEE)
    monkeypatch.setattr(connector, "_ensure_init", lambda: None)
    monkeypatch.setattr(
        connector, "_summarize_image",
        lambda image, _geometry, _ee: {"mean": image.value} if image.value is not None else None,
    )
    result = connector._ee_reduce_region(
        band="EVI", collection="c", bbox=[0, 0, 1, 1],
        time_from="2026-01-01", time_to="2026-01-02",
    )
    if expected is None:
        assert result is None
    else:
        assert result["mean"] == pytest.approx(expected)


def test_evi_skips_days_without_valid_acquisitions():
    connector = GeeSentinel2IndexConnector(
        stats_fn=lambda **kwargs: _canned_stats()
        if kwargs["time_from"].startswith("2026-01-02") else None,
    )
    records, _ = connector.fetch_raw(
        index="EVI", datetime_range="2026-01-01/2026-01-03",
    )
    assert [r["interval"]["from"] for r in records] == ["2026-01-02T00:00:00Z"]
