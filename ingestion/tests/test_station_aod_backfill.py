import io
import json
from datetime import date
from types import SimpleNamespace

import pytest
from botocore.exceptions import ClientError

from ingestion.scripts.station_aod_backfill import SOURCE, backfill, fetch_pm_stations


STATION = {
    "id": 13,
    "coordinates": {"latitude": 28.744, "longitude": 77.12},
    "sensors": [{"parameter": {"name": "pm25"}}],
}


class MemoryWriter:
    bucket = "bronze"

    def __init__(self):
        self.client = self
        self.objects = {}

    def get_object(self, *, Bucket, Key):
        if Key not in self.objects:
            raise ClientError({"Error": {"Code": "NoSuchKey"}}, "GetObject")
        return {"Body": io.BytesIO(self.objects[Key])}

    def write_raw_object(self, key, body, content_type):
        self.objects[key] = body
        return key


class FakeOpenAQ:
    LOCATIONS_URL = "locations"
    api_key = None

    def __init__(self):
        self.http = self

    def get_json(self, url, params, headers):
        return {"results": [STATION]}


class FakeAod:
    def __init__(self, status="valid"):
        self.calls = 0
        self.status = status

    def fetch_station_buffers(self, *, stations, aoi_id, bbox, datetime_range):
        self.calls += 1
        day = datetime_range.split("/")[0]
        return ([{"interval": {"from": f"{day}T00:00:00Z"},
                  "aod_observation_status": self.status,
                  "spatial_support": "station_buffer",
                  "station_id": str(station["id"])}
                 for station in stations], "json")


def test_backfill_is_separate_resumable_and_preserves_station_snapshot():
    writer, aod = MemoryWriter(), FakeAod()
    options = dict(aoi_id="IN-DEL-NCR", start=date(2025, 11, 20),
                   end=date(2025, 11, 20), run_id="manual_test",
                   writer=writer, openaq=FakeOpenAQ(), aod=aod)
    backfill(**options)
    backfill(**options)
    assert aod.calls == 1
    data_keys = [key for key in writer.objects if key.startswith(f"{SOURCE}/")]
    assert len(data_keys) == 1
    envelope = json.loads(writer.objects[data_keys[0]])
    assert envelope["_source"] == SOURCE
    assert envelope["_batch_id"] == "manual_test"
    assert envelope["payload"]["spatial_support"] == "station_buffer"


def test_incomplete_reduction_is_not_landed():
    writer = MemoryWriter()
    with pytest.raises(ValueError, match="Incomplete station-buffer"):
        backfill(aoi_id="IN-DEL-NCR", start=date(2025, 11, 20),
                 end=date(2025, 11, 20), run_id="manual_test", writer=writer,
                 openaq=FakeOpenAQ(), aod=FakeAod("missing_reduction_result"))
    assert not any(key.startswith(f"{SOURCE}/") for key in writer.objects)


def test_station_metadata_requires_pm_sensors():
    connector = FakeOpenAQ()
    connector.http = SimpleNamespace(get_json=lambda *args, **kwargs: {"results": []})
    with pytest.raises(ValueError, match="No PM stations"):
        fetch_pm_stations(connector, "IN-DEL-NCR")
