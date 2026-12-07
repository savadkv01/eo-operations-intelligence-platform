"""OpenAQ connector tests — mocked HttpClient, no network.

OpenAQ v3 has no flat bbox measurements endpoint; the connector makes one
``/v3/locations`` call (stations + their sensors) followed by one
``/v3/sensors/{id}/measurements`` call per matching sensor.
"""

from ingestion.api.openaq import OpenAqConnector


class SequencedHttp:
    """Returns queued JSON payloads in order (locations call, then per-sensor calls)."""

    def __init__(self, *payloads):
        self._payloads = list(payloads)
        self.calls = []

    def get_json(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return self._payloads.pop(0) if self._payloads else {"results": []}


def _location(loc_id, name, sensors, lat=25.1, lon=55.2):
    return {
        "id": loc_id, "name": name,
        "coordinates": {"latitude": lat, "longitude": lon},
        "sensors": sensors,
    }


def _sensor(sensor_id, param_name):
    return {"id": sensor_id, "parameter": {"name": param_name}}


def _measurement(value, ts, param_name="pm25", units="µg/m³"):
    return {
        "value": value,
        "parameter": {"name": param_name, "units": units},
        "period": {"datetimeFrom": {"utc": ts}},
        "coordinates": None,
    }


def test_openaq_shapes_one_record_per_measurement():
    locations = {"results": [
        _location(1, "Dubai-1", [_sensor(10, "pm25"), _sensor(11, "no2")]),
    ]}
    pm25 = {"results": [_measurement(12.0, "2024-06-01T00:00:00Z", "pm25")]}
    no2 = {"results": [_measurement(20.0, "2024-06-01T00:00:00Z", "no2")]}
    conn = OpenAqConnector(http=SequencedHttp(locations, pm25, no2), api_key="k")
    envelopes = conn.ingest(
        aoi_id="AOI-DXB", pollutants=["pm25", "no2"], limit=1000,
        date_from="2026-10-30", date_to="2026-10-31",
    )
    assert len(envelopes) == 2
    assert envelopes[0]._source == "OPENAQ"
    assert envelopes[0].payload["parameter"]["name"] == "pm25"
    assert envelopes[0]._event_ts == "2024-06-01T00:00:00Z"
    assert conn.http.calls[1][1]["params"]["datetime_from"] == "2026-10-30T00:00:00Z"
    assert conn.http.calls[1][1]["params"]["datetime_to"] == "2026-10-31T23:59:59Z"
    assert "date_from" not in conn.http.calls[1][1]["params"]


def test_openaq_paginates_until_a_short_page():
    locations = {"results": [
        _location(1, "Dubai-1", [_sensor(10, "pm25")]),
    ]}
    page_one = {"results": [_measurement(12.0, "2026-10-30T00:00:00Z")]}
    page_two = {"results": [_measurement(13.0, "2026-10-31T00:00:00Z")]}
    conn = OpenAqConnector(
        http=SequencedHttp(locations, page_one, page_two, {"results": []}),
        api_key="k",
    )
    envelopes = conn.ingest(
        aoi_id="AOI-DXB", pollutants=["pm25"], limit=1, max_pages=5,
    )
    assert [envelope._event_ts for envelope in envelopes] == [
        "2026-10-30T00:00:00Z", "2026-10-31T00:00:00Z",
    ]
    assert [call[1]["params"]["page"] for call in conn.http.calls[1:]] == [1, 2, 3]


def test_openaq_stamps_aoi_and_bbox_context():
    locations = {"results": [_location(1, "Dubai-1", [_sensor(10, "o3")])]}
    measurements = {"results": [_measurement(30.0, "2024-06-02T00:00:00Z", "o3")]}
    conn = OpenAqConnector(http=SequencedHttp(locations, measurements), api_key="k")
    envelopes = conn.ingest(aoi_id="AOI-DXB", pollutants=["o3"], limit=1000)
    rec = envelopes[0].payload
    assert rec["aoi_id"] == "AOI-DXB"
    assert rec["bbox"] == [54.9, 24.8, 55.6, 25.4]  # Dubai AOI from settings
    assert rec["locationId"] == 1
    assert rec["sensorsId"] == 10


def test_openaq_custom_bbox_overrides_aoi_lookup():
    locations = {"results": [_location(1, "Dubai-1", [_sensor(10, "co")])]}
    measurements = {"results": [_measurement(0.4, "2024-06-03T00:00:00Z", "co")]}
    conn = OpenAqConnector(http=SequencedHttp(locations, measurements), api_key="k")
    envelopes = conn.ingest(bbox=[10.0, 10.0, 11.0, 11.0], pollutants=["co"], limit=1000)
    assert envelopes[0].payload["bbox"] == [10.0, 10.0, 11.0, 11.0]


def test_openaq_skips_sensors_outside_requested_pollutants():
    locations = {"results": [_location(1, "Dubai-1", [_sensor(10, "temperature")])]}
    conn = OpenAqConnector(http=SequencedHttp(locations), api_key="k")
    envelopes = conn.ingest(aoi_id="AOI-DXB", pollutants=["pm25"])
    assert envelopes == []


def test_openaq_falls_back_to_station_coordinates_when_measurement_lacks_them():
    locations = {"results": [_location(1, "Dubai-1", [_sensor(10, "pm10")], lat=25.5, lon=55.5)]}
    measurements = {"results": [_measurement(40.0, "2024-06-01T00:00:00Z", "pm10")]}
    conn = OpenAqConnector(http=SequencedHttp(locations, measurements), api_key="k")
    envelopes = conn.ingest(aoi_id="AOI-DXB", pollutants=["pm10"])
    coords = envelopes[0].payload["coordinates"]
    assert coords == {"latitude": 25.5, "longitude": 55.5}


def test_openaq_empty_locations_returns_no_records():
    conn = OpenAqConnector(http=SequencedHttp({"results": []}), api_key="k")
    envelopes = conn.ingest(aoi_id="AOI-DXB")
    assert envelopes == []


def test_openaq_paginates_station_locations_up_to_configured_cap():
    first_location = {"results": [
        _location(1, "Dubai-1", [_sensor(10, "pm25")]),
    ]}
    second_location = {"results": [
        _location(2, "Dubai-2", [_sensor(20, "pm25")]),
    ]}
    conn = OpenAqConnector(
        http=SequencedHttp(
            first_location,
            {"results": [_measurement(12.0, "2026-10-30T00:00:00Z")]},
            second_location,
            {"results": [_measurement(13.0, "2026-10-30T00:00:00Z")]},
        ),
        api_key="k",
    )

    envelopes = conn.ingest(
        aoi_id="AOI-DXB", pollutants=["pm25"],
        max_locations=2, location_page_size=1,
    )

    location_calls = [
        call for call in conn.http.calls if call[0] == conn.LOCATIONS_URL
    ]
    assert [call[1]["params"]["page"] for call in location_calls] == [1, 2]
    assert [envelope.payload["locationId"] for envelope in envelopes] == [1, 2]


def test_openaq_measurement_paging_does_not_skip_location_pages():
    first_location = {"results": [
        _location(1, "Delhi-1", [_sensor(10, "pm25")]),
    ]}
    second_location = {"results": [
        _location(2, "Delhi-2", [_sensor(20, "pm25")]),
    ]}
    conn = OpenAqConnector(
        http=SequencedHttp(
            first_location,
            {"results": [_measurement(12.0, "2026-10-30T00:00:00Z")]},
            {"results": []},
            second_location,
            {"results": [_measurement(13.0, "2026-10-30T00:00:00Z")]},
        ),
        api_key="k",
    )

    conn.fetch_raw(
        aoi_id="IN-PB-HR", pollutants=["pm25"], limit=1,
        max_locations=2, location_page_size=1,
    )

    location_calls = [
        call for call in conn.http.calls if call[0] == conn.LOCATIONS_URL
    ]
    assert [call[1]["params"]["page"] for call in location_calls] == [1, 2]


def test_openaq_monitor_filter_and_metadata_are_preserved():
    location = _location(1, "Punjab monitor", [_sensor(10, "pm25")])
    location["isMonitor"] = True
    location["provider"] = {"name": "CPCB"}
    conn = OpenAqConnector(
        http=SequencedHttp(
            {"results": [location]},
            {"results": [_measurement(12.0, "2026-10-30T00:00:00Z")]},
        ),
        api_key="k",
    )

    records, _ = conn.fetch_raw(
        aoi_id="IN-PB-HR", pollutants=["pm25"], monitors_only=True,
    )

    location_params = conn.http.calls[0][1]["params"]
    assert location_params["monitor"] is True
    assert records[0]["is_monitor"] is True
    assert records[0]["sensor_grade"] == "reference"
    assert records[0]["provider"] == {"name": "CPCB"}


def test_openaq_unknown_monitor_metadata_does_not_invent_grade():
    location = _location(1, "unknown", [_sensor(10, "pm25")])
    conn = OpenAqConnector(
        http=SequencedHttp(
            {"results": [location]},
            {"results": [_measurement(12.0, "2026-10-30T00:00:00Z")]},
        ),
        api_key="k",
    )
    records, _ = conn.fetch_raw(aoi_id="AOI-DXB", pollutants=["pm25"])
    assert records[0]["is_monitor"] is None
    assert records[0]["sensor_grade"] is None


def test_openaq_defaults_start_date_from_requested_end_date():
    locations = {"results": [_location(1, "Dubai-1", [_sensor(10, "o3")])]}
    measurements = {"results": [_measurement(30.0, "2026-10-31T00:00:00Z", "o3")]}
    conn = OpenAqConnector(http=SequencedHttp(locations, measurements), api_key="k")
    conn.ingest(aoi_id="AOI-DXB", pollutants=["o3"], date_to="2026-10-31")
    params = conn.http.calls[1][1]["params"]
    assert params["datetime_from"] == "2026-10-30T00:00:00Z"
    assert params["datetime_to"] == "2026-10-31T23:59:59Z"


def test_openaq_request_budget_drops_oldest_days_not_newest():
    # D-02: a 9-day range in 3-day windows with a 2-request budget must keep the
    # newest days and record the oldest complete day in the coverage note.
    locations = {"results": [_location(1, "Delhi-1", [_sensor(10, "pm25")])]}
    newest = {"results": [_measurement(250.0, "2026-11-14T00:00:00Z")]}
    middle = {"results": [_measurement(240.0, "2026-11-11T00:00:00Z")]}
    conn = OpenAqConnector(http=SequencedHttp(locations, newest, middle), api_key="k")
    envelopes = conn.ingest(aoi_id="AOI-DXB", pollutants=["pm25"], limit=1000,
                            max_pages=2, window_days=3,
                            date_from="2026-11-06", date_to="2026-11-14")
    windows = [(c[1]["params"]["datetime_from"][:10], c[1]["params"]["datetime_to"][:10])
               for c in conn.http.calls[1:]]
    assert windows == [("2026-11-12", "2026-11-14"), ("2026-11-09", "2026-11-11")]
    assert len(envelopes) == 2
    assert conn.coverage_notes == [
        "OpenAQ AOI-DXB: sensor 10 capped at 2 requests; "
        "newest-first, complete days 2026-11-09..2026-11-14"]
def test_openaq_hours_resolution_uses_hourly_endpoint_and_stamps_records():
    locations = {"results": [_location(1, "Delhi-1", [_sensor(10, "pm25")])]}
    hours = {"results": [_measurement(80.0, "2026-01-01T00:00:00Z")]}
    conn = OpenAqConnector(http=SequencedHttp(locations, hours), api_key="k")
    records, _ = conn.fetch_raw(aoi_id="IN-DEL-NCR", pollutants=["pm25"], date_from="2026-01-01",
                                date_to="2026-01-30", window_days=30, resolution="hours")
    assert conn.http.calls[1][0].endswith("/sensors/10/hours")
    assert len(conn.http.calls) == 2
    assert records[0]["openaq_resolution"] == "hours"
