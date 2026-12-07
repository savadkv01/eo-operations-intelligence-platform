"""Thermal source scaling and quality-mask tests."""

import pytest

from ingestion.api.gee_thermal import GeeLstConnector, GeeSstConnector


def test_lst_celsius_conversion_does_not_offset_standard_deviation():
    stats = {
        "mean": 300.0, "min": 290.0, "max": 310.0, "stDev": 5.0,
        "sampleCount": 1, "noDataCount": 0,
    }
    connector = GeeLstConnector(stats_fn=lambda **_kwargs: dict(stats))
    records, _ = connector.fetch_raw(datetime_range="2026-11-01/2026-11-01")
    result = records[0]["outputs"]["index"]["bands"]["B0"]["stats"]
    assert result["mean"] == pytest.approx(26.85)
    assert result["min"] == pytest.approx(16.85)
    assert result["max"] == pytest.approx(36.85)
    assert result["stDev"] == 5.0


@pytest.mark.parametrize(("qc", "accepted"), [(0, True), (4, True), (1, False), (2, False), (3, False)])
def test_lst_accepts_only_good_mandatory_qa_bits(monkeypatch, qc, accepted):
    class Pixel:
        def __init__(self, value):
            self.value = value
        def bitwiseAnd(self, mask):
            return Pixel(self.value & mask)
        def eq(self, value):
            return Pixel(self.value == value)
        def updateMask(self, mask):
            return Pixel(self.value if mask.value else None)
        def rename(self, _name):
            return self

    class Image:
        def select(self, band):
            return Pixel(qc if band == "QC_Day" else 15000)

    class Collection:
        def filterDate(self, *_args):
            return self
        def filterBounds(self, *_args):
            return self
        def map(self, fn):
            self.pixel = fn(Image())
            return self
        def size(self):
            return type("N", (), {"getInfo": lambda _self: 1})()
        def mean(self):
            return self.pixel

    class FakeEE:
        Geometry = type("G", (), {"Rectangle": staticmethod(lambda _bbox: object())})
        ImageCollection = staticmethod(lambda _collection: Collection())
        Image = staticmethod(lambda image: image)

    connector = GeeLstConnector()
    monkeypatch.setattr(connector, "_ee_client", lambda: FakeEE)
    monkeypatch.setattr(connector, "_ensure_init", lambda: None)
    monkeypatch.setattr(
        connector, "_summarize_image",
        lambda image, _geometry, _ee: {"mean": image.value} if image.value is not None else None,
    )
    result = connector._ee_reduce_region(
        band="LST_Day_1km", collection="MODIS/061/MOD11A1",
        bbox=[0, 0, 1, 1], time_from="2026-11-01", time_to="2026-11-02",
    )
    assert (result is not None) is accepted


def test_sst_live_ingestion_rejects_unverified_ice_mask():
    with pytest.raises(RuntimeError, match="ice-mask semantics"):
        GeeSstConnector().fetch_raw(datetime_range="2026-11-01/2026-11-01")


def test_sst_cannot_bypass_mask_gate_with_injected_stats_or_empty_range():
    connector = GeeSstConnector(stats_fn=lambda **_: {"mean": 25.0})
    for window in ("2026-11-01/2026-11-01", "2026-11-02/2026-11-01"):
        with pytest.raises(RuntimeError, match="ice-mask semantics"):
            connector.fetch_raw(datetime_range=window)
