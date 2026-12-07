"""Offline unit tests for climate Bronze->Silver cleaning (Phase 9b)."""

from __future__ import annotations

import pytest

from transformation.batch.climate_bronze_to_silver import (
    silver_aerosol,
    silver_air_quality,
    silver_atmos_column,
    silver_surface_obs,
    silver_wind,
)
from transformation.cleaning.climate.units import (
    canonical_pollutant_code,
    standardize_pollutant_value,
)

_DXB_AOI = {
    "aoi_key": "AOI-DXB",
    "bbox": [54.9, 24.8, 55.6, 25.4],
    "polygons": [[[[54.9, 24.8], [55.6, 24.8], [55.6, 25.4],
                   [54.9, 25.4], [54.9, 24.8]]]],
}


def test_surface_obs_deduplicates_and_preserves_missing_weather():
    base = {
        "station": "OMDB", "valid": "2026-11-01 01:30", "aoi_id": "AOI-DXB",
        "wxcodes": "-DU HZ", "vsby": "2.5", "metar": "raw",
        "_ingest_ts": "2026-11-02T00:00:00Z",
    }
    newer = {**base, "wxcodes": "M", "_ingest_ts": "2026-11-03T00:00:00Z"}
    result = silver_surface_obs([newer, base])
    assert len(result.rows) == 1
    row = result.rows[0]
    assert row["event_ts"] == "2026-11-01T01:30:00+00:00"
    assert row["visibility_km"] == 2.5 * 1.609344
    assert row["dust_codes"] is None
    assert row["quality_flag"] == "incomplete"
    assert row["metar_raw"] == "raw"


def test_surface_obs_quarantines_invalid_visibility_and_retains_unassigned():
    base = {"station": "OMDB", "valid": "2026-11-01 01:30", "wxcodes": "DU"}
    result = silver_surface_obs([
        {**base, "vsby": "nan"},
        {**base, "vsby": "-1"},
        {**base, "vsby": "M"},
    ])
    assert len(result.quarantine) == 2
    assert result.rows[0]["visibility_km"] is None
    assert result.rows[0]["aoi_id"] is None
    assert result.rows[0]["quality_flag"] == "incomplete"


def test_surface_obs_feeds_experimental_positive_observation():
    from transformation.batch.climate_silver_to_gold import gold_dust_observation_daily

    observations = silver_surface_obs([{
        "station": "OMDB", "valid": "2026-11-01 01:30", "aoi_id": "AOI-DXB",
        "wxcodes": "-DU", "vsby": "2.5", "metar": "raw",
    }])
    assert observations.rows[0]["dust_codes"] == ["DU"]
    assert gold_dust_observation_daily(observations.rows)[0]["dust_observed"] is True


def test_surface_obs_rejects_conflicting_aoi_assignments():
    base = {"station": "OMDB", "valid": "2026-11-01 01:30", "wxcodes": "DU", "vsby": "2"}
    with pytest.raises(ValueError, match="conflicting aoi_id"):
        silver_surface_obs([
            {**base, "aoi_id": "AOI-DXB"}, base, {**base, "aoi_id": "AOI-OTHER"},
        ])


def _aq(param, value, unit, ts, lat=25.1, lon=55.2, loc=123):
    return {
        "location": "Dubai-1", "locationId": loc, "sensorsId": 1,
        "parameter": param, "value": value, "unit": unit,
        "date": {"utc": ts}, "coordinates": {"latitude": lat, "longitude": lon},
        "aoi_id": "AOI-DXB", "_source": "OPENAQ", "_event_ts": ts,
        "_ingest_id": "i1", "_batch_id": "b1",
    }


def _bucket(mean, product, source, aoi="AOI-AUH",
            bbox=(53.3, 23.5, 55.3, 24.7), sample=90, nodata=10, **extra):
    rec = {
        "interval": {"from": "2024-06-01T00:00:00Z", "to": "2024-06-02T00:00:00Z"},
        "outputs": {"index": {"bands": {"B0": {"stats": {
            "mean": mean, "min": mean, "max": mean, "stDev": 0.1,
            "sampleCount": sample, "noDataCount": nodata}}}}},
        "product": product, "aoi_id": aoi, "bbox": list(bbox),
        "_source": source, "_ingest_id": "i1", "_batch_id": "b1",
    }
    rec.update(extra)
    return rec


# --- units -----------------------------------------------------------------

def test_canonical_pollutant_code_maps_aliases():
    assert canonical_pollutant_code("pm25") == "PM25"
    assert canonical_pollutant_code("PM2.5") == "PM25"
    assert canonical_pollutant_code("no2") == "NO2"
    assert canonical_pollutant_code("unknownium") is None


def test_particulate_passthrough_ugm3():
    v, flag = standardize_pollutant_value("PM25", 40.0, "µg/m³")
    assert v == 40.0 and flag == "valid"


def test_no2_ppb_to_ugm3_conversion():
    # 20 ppb NO2 * 46.0055 / 24.45 ~= 37.63 µg/m³
    v, flag = standardize_pollutant_value("NO2", 20.0, "ppb")
    assert flag == "valid"
    assert abs(v - 37.63) < 0.1


def test_co_ppm_to_mgm3_conversion():
    # 1 ppm CO * 28.01 / 24.45 = 1.1456 mg/m³
    v, flag = standardize_pollutant_value("CO", 1.0, "ppm")
    assert flag == "valid"
    assert abs(v - 1.1456) < 0.01


def test_unconvertible_unit_flagged_suspect():
    v, flag = standardize_pollutant_value("O3", 5.0, "DU")
    assert flag == "suspect" and v == 5.0


# --- obs_air_quality -------------------------------------------------------

def test_silver_air_quality_conforms_and_keys():
    rows = silver_air_quality([_aq("pm25", 40.0, "µg/m³", "2024-06-01T00:00:00Z")],
                              [_DXB_AOI]).rows
    assert len(rows) == 1
    r = rows[0]
    assert r["pollutant_code"] == "PM25"
    assert r["value_std"] == 40.0
    assert r["stat_date"] == "2024-06-01"
    assert r["aoi_id"] == "AOI-DXB"  # point-in-polygon tag
    assert r["quality_flag"] == "valid"


def test_silver_air_quality_keeps_unknown_grade_and_provider_name():
    base = _aq("pm25", 40.0, "µg/m³", "2024-06-01T00:00:00Z")
    records = [
        {**base, "is_monitor": True, "provider": {"name": "CPCB"}, "locationId": 1},
        {**base, "is_monitor": False, "locationId": 2},
        {**base, "locationId": 3},
    ]
    rows = {r["location_id"]: r for r in silver_air_quality(records).rows}
    assert (rows["1"]["is_monitor"], rows["1"]["sensor_grade"], rows["1"]["provider"]) == (
        True, "reference", "CPCB"
    )
    assert (rows["2"]["is_monitor"], rows["2"]["sensor_grade"]) == (False, "low_cost")
    assert (rows["3"]["is_monitor"], rows["3"]["sensor_grade"]) == (None, None)


def test_silver_air_quality_rejects_unknown_pollutant():
    result = silver_air_quality([_aq("radon", 1.0, "µg/m³", "2024-06-01T00:00:00Z")])
    assert not result.rows
    assert "unknown:pollutant" in result.quarantine[0]["_reasons"]


def test_silver_air_quality_rejects_negative_value():
    result = silver_air_quality([_aq("pm10", -3.0, "µg/m³", "2024-06-01T00:00:00Z")])
    assert not result.rows
    assert "range:value" in result.quarantine[0]["_reasons"]


def test_silver_air_quality_dedup_keeps_latest():
    a = _aq("pm25", 10.0, "µg/m³", "2024-06-01T00:00:00Z")
    b = _aq("pm25", 99.0, "µg/m³", "2024-06-01T00:00:00Z")  # same key
    rows = silver_air_quality([a, b]).rows
    assert len(rows) == 1


def test_silver_air_quality_outside_aoi_keeps_bronze_fallback():
    rec = _aq("pm25", 12.0, "µg/m³", "2024-06-01T00:00:00Z", lat=0.0, lon=0.0)
    rows = silver_air_quality([rec], [_DXB_AOI]).rows
    assert rows[0]["aoi_id"] == "AOI-DXB"  # fallback to Bronze-stamped request AOI


def test_silver_air_quality_tags_reporting_aoi_not_overlay_or_retired_request():
    overlay = {**_DXB_AOI, "aoi_key": "EMSR-AE-FLOOD-2024", "rollup_eligible": False}
    inside = _aq("pm25", 30.0, "µg/m³", "2024-06-01T00:00:00Z")
    outside = {**_aq("pm25", 30.0, "µg/m³", "2024-06-01T01:00:00Z", lat=0.0, lon=0.0),
               "aoi_id": "AOI-UAE-NAT"}
    rows = {r["event_ts"][:13]: r for r in silver_air_quality(
        [inside, outside], [overlay, _DXB_AOI]).rows}
    assert rows["2024-06-01T00"]["aoi_id"] == "AOI-DXB"   # not the EMS overlay
    assert rows["2024-06-01T01"]["aoi_id"] is None          # retired request AOI


def test_silver_air_quality_flags_stuck_spiking_and_implausible_sensors():
    def series(values, loc):
        return [_aq("pm25", v, "µg/m³", f"2026-11-07T{h:02d}:00:00Z", loc=loc)
                for h, v in enumerate(values)]

    stuck = series([210, 593, 593, 593, 593, 593, 593, 593, 593, 240], loc=50)
    spike = series([120, 125, 980, 130, 128], loc=17)
    implausible = series([1200], loc=9)
    normal = series([150, 150, 150, 160, 170], loc=3)
    # Live Delhi artefacts (2026-11): full-scale plateau and an impossible jump,
    # next to a smooth real severe-smog rise that must be kept.
    plateau = series([25, 992, 992, 992, 992, 82], loc=5598)
    jump = series([0.1, 0.06, 1000, 555.6, 347.8], loc=5586)
    smog = series([733, 877, 994, 1000, 977, 922], loc=5613)
    rows = silver_air_quality(stuck + spike + implausible + normal + plateau + jump + smog).rows
    reason = {(r["location_id"], r["value_std"]): (r["quality_flag"], r["qa_reason"])
              for r in rows}
    assert reason[("50", 593.0)] == ("suspect", "flat_line")
    assert reason[("50", 210.0)] == ("valid", None)
    assert reason[("17", 980.0)] == ("suspect", "spike")
    assert reason[("17", 125.0)] == ("valid", None)
    assert reason[("9", 1200.0)] == ("suspect", "out_of_range")
    assert reason[("5598", 992.0)] == ("suspect", "saturation")
    assert reason[("5586", 1000.0)] == ("suspect", "jump")
    assert reason[("5586", 555.6)] == ("valid", None)
    assert all(r["quality_flag"] == "valid" for r in rows if r["location_id"] in {"3", "5613"})


def test_request_based_silver_quarantines_retired_and_redrawn_aoi_geometry():
    seed = [{"aoi_key": "AOI-AUH", "bbox": [53.3, 23.5, 55.3, 24.7]},
            {"aoi_key": "AOI-ARABIA", "bbox": [42.0, 18.0, 48.0, 29.0]}]
    current = _bucket(0.3, "AOD", "MODIS_AOD", sensor="MODIS")
    redrawn = _bucket(0.4, "AOD", "MODIS_AOD", aoi="AOI-ARABIA",
                      bbox=(42.0, 18.0, 55.0, 30.0), sensor="MODIS")
    retired = _bucket(0.5, "AOD", "MODIS_AOD", aoi="AOI-UAE-NAT",
                      bbox=(51.0, 22.5, 56.5, 26.2), sensor="MODIS")
    result = silver_aerosol([current, redrawn, retired], seed)
    assert [r["aoi_id"] for r in result.rows] == ["AOI-AUH"]
    assert sorted(q["_reasons"][0] for q in result.quarantine) == [
        "retired:aoi", "superseded:aoi_geometry"]


# --- obs_aerosol -----------------------------------------------------------

def test_silver_aerosol_conforms():
    rows = silver_aerosol([_bucket(0.8, "AOD", "MODIS_AOD", sensor="MODIS")]).rows
    assert len(rows) == 1
    r = rows[0]
    assert r["aod_550nm"] == 0.8
    assert r["sensor"] == "MODIS"
    assert r["valid_fraction"] == 0.9
    assert r["quality_flag"] == "valid"


def test_silver_aerosol_rejects_out_of_range_aod():
    result = silver_aerosol([_bucket(7.0, "AOD", "MODIS_AOD", sensor="MODIS")])
    assert not result.rows
    assert "range:aod" in result.quarantine[0]["_reasons"]


def test_silver_aerosol_low_coverage_flagged_suspect():
    rows = silver_aerosol([_bucket(0.6, "AOD", "MODIS_AOD", sensor="VIIRS",
                                   sample=10, nodata=90)]).rows
    assert rows[0]["quality_flag"] == "suspect"


# --- obs_atmos_column ------------------------------------------------------

def test_silver_atmos_column_conforms():
    rows = silver_atmos_column([_bucket(0.00012, "NO2", "TROPOMI")]).rows
    assert len(rows) == 1
    r = rows[0]
    assert r["gas_code"] == "NO2"
    assert r["unit_std"] == "mol/m2"
    assert r["quality_flag"] == "valid"


def test_silver_atmos_column_low_coverage_flag():
    rows = silver_atmos_column([_bucket(0.0001, "SO2", "TROPOMI",
                                        sample=10, nodata=90)]).rows
    assert rows[0]["quality_flag"] == "low_coverage"


def test_silver_atmos_column_rejects_unknown_gas():
    result = silver_atmos_column([_bucket(0.1, "XYZ", "TROPOMI")])
    assert not result.rows
    assert "unknown:gas" in result.quarantine[0]["_reasons"]


def test_silver_wind_conforms_power_speed_and_direction():
    result = silver_wind([
        {"date": "20240601", "parameter": "WS2M", "value": 4.5, "aoi_id": "AOI-DXB",
         "latitude": 25.1, "longitude": 55.2, "_ingest_id": "speed"},
        {"date": "20240601", "parameter": "WD2M", "value": 275.0, "aoi_id": "AOI-DXB",
         "latitude": 25.1, "longitude": 55.2, "_ingest_id": "direction"},
        {"date": "20240601", "parameter": "T2M", "value": 35.0, "aoi_id": "AOI-DXB"},
        {"date": "20240601", "parameter": "WD2M", "value": -999, "aoi_id": "AOI-DXB"},
        {"date": "20240601", "parameter": "WS2M", "value": 151, "aoi_id": "AOI-DXB"},
    ])

    by_parameter = {row["parameter"]: row for row in result.rows}
    assert by_parameter["WS2M"]["value_std"] == 4.5
    assert by_parameter["WS2M"]["unit_std"] == "m/s"
    assert by_parameter["WD2M"]["value_std"] == 275.0
    assert by_parameter["WD2M"]["unit_std"] == "degree"
    assert len(result.quarantine) == 2
    reasons = [reason for row in result.quarantine for reason in row["_reasons"]]
    assert "range:wind_direction" in reasons
    assert "range:wind_speed" in reasons


def test_silver_aerosol_prefers_qa_masked_record_and_flags_legacy_unmasked():
    legacy = _bucket(1.9, "AOD", "MODIS_AOD", sensor="MODIS",
                     collection="MODIS/061/MCD19A2_GRANULES")
    masked = _bucket(0.6, "AOD", "MODIS_AOD", sensor="MODIS",
                     collection="MODIS/061/MCD19A2_GRANULES", qa_mask="maiac_clear_bestqa_v1")
    for order in ([legacy, masked], [masked, legacy]):
        rows = silver_aerosol(order).rows
        assert [(r["aod_550nm"], r["qa_mask"], r["quality_flag"]) for r in rows] == [
            (0.6, "maiac_clear_bestqa_v1", "valid")]
    only_legacy = silver_aerosol([legacy]).rows[0]
    assert only_legacy["quality_flag"] == "suspect"


def test_silver_wind_prefers_utc_days_over_legacy_local_solar_time():
    base = {"date": "20261101", "parameter": "WS2M", "aoi_id": "AOI-DXB"}
    lst = {**base, "value": 3.0}
    utc = {**base, "value": 4.0, "time_standard": "UTC"}
    for order in ([lst, utc], [utc, lst]):
        rows = silver_wind(order).rows
        assert [(r["value_std"], r["time_standard"]) for r in rows] == [(4.0, "UTC")]
