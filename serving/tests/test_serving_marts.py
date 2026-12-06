"""Data-product + serving-model tests (Task 4 deliverable: view tests).

These run offline (pure-Python) against the exact Gold field names produced by
``transformation.batch.silver_to_gold`` so the serving contracts stay pinned to
real Gold output.
"""

from __future__ import annotations

from serving.marts import serving_marts as sm


# --- MVP Earth-observation products ---------------------------------------- #

def test_wildfire_enriches_and_bands_severity():
    wildfire = [{"aoi_key": "EMS-A", "date_key": "2026-06-01",
                 "detections": 12, "mean_frp": 40.0, "max_frp": 120.0}]
    aoi_dim = [{"aoi_key": "EMS-A", "aoi_name": "Attica Fire", "area_km2": 55.0}]
    validation = [{"aoi_key": "EMS-A", "event_type": "fire",
                   "event_date": "2026-06-01", "corroborated": True}]

    rows = sm.serve_wildfire_daily(wildfire, aoi_dim, validation)
    assert len(rows) == 1
    r = rows[0]
    assert r["aoi_name"] == "Attica Fire"
    assert r["area_km2"] == 55.0
    assert r["severity"] == "extreme"        # max_frp >= 100
    assert r["ems_corroborated"] is True


def test_wildfire_corroboration_is_limited_to_ems_event_date():
    rows = sm.serve_wildfire_daily(
        [{"aoi_key": "EMS-A", "date_key": "2026-06-02", "detections": 1}],
        validation_rows=[{
            "aoi_key": "EMS-A", "event_type": "fire",
            "event_date": "2026-06-01", "corroborated": True,
        }],
    )

    assert rows[0]["ems_corroborated"] is False


def test_wildfire_missing_dim_and_frp_is_safe():
    rows = sm.serve_wildfire_daily(
        [{"aoi_key": "X", "date_key": "2026-06-01", "detections": 1}])
    r = rows[0]
    assert r["aoi_name"] is None
    assert r["severity"] == "unknown"
    assert r["ems_corroborated"] is False
    assert r["publication_status"] == "blocked"


def test_wildfire_freshness_current_stale_and_empty():
    from datetime import datetime, timezone

    now = datetime(2026, 11, 1, 20, 0, tzinfo=timezone.utc)
    current = sm.wildfire_freshness([{"event_ts": "2026-11-01T15:00:00Z"}], now)
    stale = sm.wildfire_freshness([{"event_ts": "2026-10-31T14:20:00+00:00"}], now)
    empty = sm.wildfire_freshness([], now)

    assert (current["freshness_status"], current["publication_status"]) == ("current", "exploratory")
    assert current["observation_age_hours"] == 5.0
    assert (stale["freshness_status"], stale["publication_status"]) == ("stale", "blocked")
    assert (empty["freshness_status"], empty["publication_status"]) == ("no_observations", "blocked")


def test_wildfire_rows_carry_blocked_status_when_firms_is_stale():
    from datetime import datetime, timezone

    gate = sm.wildfire_freshness([{"event_ts": "2026-10-31T14:20:00Z"}],
                                 datetime(2026, 11, 14, tzinfo=timezone.utc))
    r = sm.serve_wildfire_daily([{"aoi_key": "A", "date_key": "2026-10-31", "detections": 4}],
                                freshness=gate)[0]
    assert (r["freshness_status"], r["publication_status"]) == ("stale", "blocked")
    assert r["latest_observation_ts"] == "2026-10-31T14:20:00+00:00"


def test_flood_flag_and_corroboration():
    flood = [{"aoi_key": "EMS-F", "date_key": "2026-06-02",
              "ndwi_mean": 0.2, "ndwi_max": 0.4,
              "valid_pixel_fraction": 0.9, "flood_flag": True}]
    validation = [{"aoi_key": "EMS-F", "event_type": "flood",
                   "event_date": "2026-06-02", "corroborated": True}]
    rows = sm.serve_flood_daily(flood, None, validation)
    assert rows[0]["flood_flag"] is True
    assert rows[0]["ems_corroborated"] is True


def test_flood_corroboration_ignores_wrong_event_type():
    validation = [{"aoi_key": "EMS-F", "event_type": "fire", "corroborated": True}]
    rows = sm.serve_flood_daily(
        [{"aoi_key": "EMS-F", "date_key": "d", "flood_flag": False}], None, validation)
    assert rows[0]["ems_corroborated"] is False


def test_vessel_review_priority_from_suspicious():
    vessels = [
        {"vessel_key": "V1", "date_key": "d", "transmissions": 3, "suspicious_flag": True},
        {"vessel_key": "V2", "date_key": "d", "transmissions": 5, "suspicious_flag": False},
    ]
    rows = sm.serve_vessel_activity(vessels)
    by_key = {r["vessel_key"]: r for r in rows}
    assert by_key["V1"]["review_priority"] == "high"
    assert by_key["V2"]["review_priority"] == "normal"
    assert {(r["signal_basis"], r["domain_review_status"]) for r in rows} == {
        ("identity_completeness_heuristic", "pending")}


def test_scene_catalog_quality_bands_follow_cloud_cover():
    scenes = [
        {"scene_key": "S1", "completeness_score": 1.0, "cloud_cover": 4.0, "is_searchable": True},
        {"scene_key": "S2", "completeness_score": 1.0, "cloud_cover": 25.0, "is_searchable": True},
        {"scene_key": "S3", "completeness_score": 1.0, "cloud_cover": 60.0, "is_searchable": True},
        {"scene_key": "S4", "completeness_score": 0.5, "cloud_cover": 2.0, "is_searchable": True},
        {"scene_key": "S5", "completeness_score": 1.0, "cloud_cover": None, "is_searchable": True},
        {"scene_key": "S6", "completeness_score": 0.99, "cloud_cover": 1.0, "is_searchable": False},
    ]
    bands = {r["scene_key"]: r["quality_band"] for r in sm.serve_scene_catalog(scenes)}
    assert bands == {"S1": "gold", "S2": "silver", "S3": "bronze", "S4": "bronze",
                     "S5": "listed", "S6": "unlisted"}


def test_aoi_validation_trust_label():
    rows = sm.serve_aoi_validation([
        {"aoi_key": "A", "event_type": "fire", "corroborated": True, "evidence_days": 3},
        {"aoi_key": "B", "event_type": "flood", "corroborated": False, "evidence_days": 0},
        {"aoi_key": "C", "event_type": "fire", "is_ems_activation": False,
         "signal_present": True, "corroborated": False},
        {"aoi_key": "D", "event_type": "flood", "is_ems_activation": False,
         "signal_present": False, "corroborated": False},
    ])
    trust = {r["aoi_key"]: r["trust"] for r in rows}
    assert trust == {"A": "corroborated", "B": "unconfirmed",
                     "C": "signal_only", "D": "no_signal"}


def test_flood_flag_is_tri_state():
    rows = sm.serve_flood_daily([
        {"aoi_key": "A", "date_key": "d", "flood_flag": True, "water_fraction": 0.08},
        {"aoi_key": "B", "date_key": "d", "flood_flag": False, "water_fraction": 0.0},
        {"aoi_key": "C", "date_key": "d", "flood_flag": None, "ndwi_mean": 0.15},
    ])
    status = {r["aoi_key"]: (r["flood_flag"], r["flood_status"]) for r in rows}
    assert status == {"A": (True, "positive"), "B": (False, "negative"),
                      "C": (None, "not_evaluated")}


def test_output_is_deterministically_sorted():
    vessels = [
        {"vessel_key": "V2", "date_key": "d"},
        {"vessel_key": "V1", "date_key": "d"},
    ]
    keys = [r["vessel_key"] for r in sm.serve_vessel_activity(vessels)]
    assert keys == ["V1", "V2"]


def test_wildfire_freshness_is_judged_per_region():
    from datetime import datetime, timezone

    now = datetime(2026, 11, 14, 12, tzinfo=timezone.utc)
    attribution = [
        {"event_ts": "2026-11-14T08:00:00Z", "region": "INDIA"},
        {"event_ts": "2026-10-31T14:20:00Z", "region": "UAE-GULF"},
    ]
    gates = {r: sm.wildfire_freshness(attribution, now, region=r)
             for r in ("INDIA", "UAE-GULF", "US-LEGACY")}
    aoi_dim = [{"aoi_key": "IN-PB-HR", "region": "INDIA"},
               {"aoi_key": "AOI-UAE-NAT", "region": "UAE-GULF"}]
    rows = {r["aoi_key"]: r for r in sm.serve_wildfire_daily(
        [{"aoi_key": "IN-PB-HR", "date_key": "2026-11-14", "detections": 9},
         {"aoi_key": "AOI-UAE-NAT", "date_key": "2026-10-31", "detections": 2}],
        aoi_dim, freshness_by_region=gates)}

    assert (rows["IN-PB-HR"]["region"], rows["IN-PB-HR"]["publication_status"]) == (
        "INDIA", "exploratory")
    assert rows["AOI-UAE-NAT"]["publication_status"] == "blocked"
    assert gates["US-LEGACY"]["freshness_status"] == "no_observations"


def test_maritime_activity_enriches_region_and_keeps_unpublished_null():
    rows = sm.serve_maritime_activity_daily(
        [{"aoi_key": "IN-MUM", "date_key": "2026-11-12", "fishing_hours": None,
          "fishing_status": "not_published", "sar_detections": 4.0, "sar_status": "measured"}],
        [{"aoi_key": "IN-MUM", "aoi_name": "Mumbai metropolitan", "region": "INDIA"}])
    assert (rows[0]["region"], rows[0]["fishing_hours"], rows[0]["fishing_status"]) == (
        "INDIA", None, "not_published")
