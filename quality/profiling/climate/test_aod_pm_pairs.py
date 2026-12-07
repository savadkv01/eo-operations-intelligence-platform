import pytest

from quality.profiling.climate.aod_pm_pairs import (
    OWNER_GATE_STATUS,
    build_pair_profile,
    _decode_rows,
)


def _aod(day, *, support="station_buffer", mean=0.4, valid_fraction=0.75,
         station_id="station-1", coordinate_status="unknown", site="IN-PB-HR"):
    return {
        "interval": {"from": f"{day}T00:00:00Z", "to": f"{day}T00:00:00Z"},
        "aoi_id": site,
        "station_id": station_id,
        "sensor": "MODIS",
        "unit": "unitless",
        "spatial_support": support,
        "station_coordinate_validity": coordinate_status,
        "aod_observation_status": "valid" if mean is not None else "no_valid_pixels",
        "valid_fraction": valid_fraction,
        "outputs": {
            "index": {"bands": {"B0": {"stats": {"mean": mean}}}},
        },
    }


def _pm(day, *, monitor=True, station_id="station-1", parameter="pm25",
        value=18.0, site="IN-PB-HR"):
    return {
        "aoi_id": site,
        "locationId": station_id,
        "is_monitor": monitor,
        "sensor_grade": "reference" if monitor is True else None,
        "parameter": {"name": parameter, "units": "µg/m³"},
        "value": value,
        "period": {"datetimeFrom": {"utc": f"{day}T03:00:00+03:00"}},
    }


def test_profile_pairs_station_buffer_by_site_station_and_utc_day_only():
    profile = build_pair_profile(
        pm_rows=[
            _pm("2026-03-01"),
            _pm("2026-03-01", monitor=None, parameter="pm10"),
            _pm("2026-03-02", monitor=False),
        ],
        aod_rows=[
            _aod("2026-03-01", valid_fraction=0.8),
            _aod("2026-03-02", support="aoi_mean", site="IN-PB-HR"),
            _aod("2026-03-03", station_id="station-without-pm"),
        ],
    )

    assert profile["owner_gate"]["status"] == OWNER_GATE_STATUS
    assert "not evaluated" in profile["owner_gate"]["reason"]
    assert profile["input_quality"]["aod_rejected_rows"] == {
        "not_station_buffer_support": 1
    }
    profiles = profile["profiles"]
    paired = next(
        row for row in profiles
        if row["parameter"] == "pm25"
        and row["month"] == "2026-03"
        and row["sensor_grade_proxy"] == "isMonitor_true_proxy"
    )
    assert paired["station_day_overlaps"] == 1
    assert paired["valid_station_day_pair_count"] == 1
    assert paired["aod_valid_fraction_mean"] == 0.8
    assert paired["sensor_grade_proxy"] == "isMonitor_true_proxy"
    assert paired["source_sensor_grade_unverified"] == "reference"
    assert paired["coordinate_validity_status"] == "unknown"
    assert not any("certified" in key for key in paired)

    missing_aod = next(
        row for row in profiles
        if row["sensor_grade_proxy"] == "isMonitor_false_proxy"
    )
    assert missing_aod["station_days_without_aod"] == 1
    unmatched_aod = next(
        row for row in profiles if row["parameter"] == "no_matching_pm"
    )
    assert unmatched_aod["aod_station_days_without_pm"] == 1


def test_profile_keeps_unknown_monitor_and_coordinate_status_unknown():
    profile = build_pair_profile(
        pm_rows=[_pm("2026-04-01", monitor=None)],
        aod_rows=[_aod("2026-04-01", coordinate_status="unknown")],
    )
    paired = profile["profiles"][0]
    assert paired["sensor_grade_proxy"] == "unknown"
    assert paired["source_sensor_grade_unverified"] is None
    assert paired["coordinate_validity_status"] == "unknown"


def test_profile_rejects_aoi_average_even_when_station_identifier_is_present():
    profile = build_pair_profile(
        pm_rows=[_pm("2026-05-01")],
        aod_rows=[_aod("2026-05-01", support="aoi_mean")],
    )
    assert profile["input_quality"]["aod_rejected_rows"][
        "not_station_buffer_support"
    ] == 1
    assert profile["profiles"][0]["station_day_overlaps"] == 0
    assert profile["profiles"][0]["station_days_without_aod"] == 1


def test_missing_aoi_identity_is_rejected_not_joined_to_unknown_site():
    pm = _pm("2026-06-01")
    aod = _aod("2026-06-01")
    pm.pop("aoi_id")
    aod.pop("aoi_id")

    profile = build_pair_profile([pm], [aod])

    assert profile["input_quality"]["pm_rejected_rows"] == {
        "missing_aoi_identity": 1
    }
    assert profile["input_quality"]["aod_rejected_rows"] == {
        "missing_aoi_identity": 1
    }
    assert profile["profiles"] == []


def test_only_pm25_and_pm10_are_profiled():
    profile = build_pair_profile(
        pm_rows=[
            _pm("2026-07-01", parameter="pm25"),
            _pm("2026-07-01", parameter="pm2.5"),
            _pm("2026-07-01", parameter="pm10"),
            _pm("2026-07-01", parameter="o3"),
        ],
        aod_rows=[],
    )

    assert profile["input_quality"]["pm_rejected_rows"] == {
        "unsupported_parameter": 1
    }
    assert {row["parameter"] for row in profile["profiles"]} == {"pm25", "pm10"}
    assert sum(row["pm_measurement_count"] for row in profile["profiles"]) == 3


def test_missing_pm_values_are_overlaps_but_not_valid_pairs():
    profile = build_pair_profile(
        pm_rows=[_pm("2026-08-01", value=None)],
        aod_rows=[_aod("2026-08-01")],
    )

    pair = profile["profiles"][0]
    assert pair["station_day_overlaps"] == 1
    assert pair["valid_station_day_pair_count"] == 0
    assert pair["pm_measurement_count"] == 1
    assert pair["pm_valid_value_count"] == 0
    assert pair["pm_missing_value_count"] == 1
    assert pair["overlaps_without_valid_pm"] == 1


def test_missing_pm_rows_do_not_inflate_valid_pair_count_within_day_overlap():
    profile = build_pair_profile(
        pm_rows=[
            _pm("2026-08-02", value=15.0),
            _pm("2026-08-02", value=None),
        ],
        aod_rows=[_aod("2026-08-02")],
    )

    pair = profile["profiles"][0]
    assert pair["station_day_overlaps"] == 1
    assert pair["pm_measurement_count"] == 2
    assert pair["pm_valid_value_count"] == 1
    assert pair["pm_missing_value_count"] == 1
    assert pair["valid_station_day_pair_count"] == 1


@pytest.mark.parametrize(
    "text",
    [
        '[{"id": 1}, 42]',
        '{"results": [{"id": 1}, null]}',
        '{"id": 1}\n[]',
        '{"id": 1}\nnot-json',
    ],
)
def test_profile_loader_rejects_malformed_json_rows(text):
    with pytest.raises(ValueError):
        _decode_rows(text, "fixture.json")
