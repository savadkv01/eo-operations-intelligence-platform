from datetime import datetime, timezone

import pytest

from transformation.cleaning.climate.dust_observations import (
    DustObservationPolicy,
    build_dust_observation_daily,
)
from transformation.cleaning.climate.surface_obs import clean_surface_obs


def _silver_row(
    station="OMDB",
    event_ts="2026-05-01T00:00:00+00:00",
    *,
    aoi_id="AOI-DXB",
    stat_date="2026-05-01",
    dust_codes=None,
    visibility_km=2.0,
):
    return {
        "station": station,
        "event_ts": event_ts,
        "aoi_id": aoi_id,
        "stat_date": stat_date,
        "dust_codes": dust_codes,
        "visibility_km": visibility_km,
    }


def test_188_missing_wxcodes_reports_remain_unknown_not_negative():
    rows = []
    for index in range(188):
        cleaned = clean_surface_obs({
            "station": "OMDB",
            "valid": datetime(2026, 5, 1, tzinfo=timezone.utc)
            .replace(minute=index % 60, hour=index // 60),
            "wxcodes": "M",
            "vsby": 2.0,
            "aoi_id": "AOI-DXB",
        })
        assert not cleaned.rejected
        rows.append(cleaned.record)

    result = build_dust_observation_daily(rows)

    assert len(result) == 1
    assert result[0]["report_count"] == 188
    assert result[0]["dust_report_count"] == 0
    assert result[0]["dust_observed"] is None
    assert result[0]["label_status"] == "unknown"
    assert result[0]["label_approval_status"] == "unapproved"
    assert result[0]["label_gate_status"] == "blocked"


def test_positive_candidate_requires_dust_code_and_measured_visibility():
    result = build_dust_observation_daily([
        _silver_row(dust_codes=["BLDU"], visibility_km=5.0),
        _silver_row(
            station="OMDW",
            event_ts="2026-05-01T01:00:00+00:00",
            dust_codes=["DU"],
            visibility_km=None,
        ),
    ])

    row = result[0]
    assert row["dust_observed"] is True
    assert row["dust_report_count"] == 1
    assert row["station_count"] == 2
    assert row["label_source"] == "IEM_METAR"
    assert ":positive-only" in row["label_version"]


def test_configured_threshold_is_versioned_and_does_not_make_negative():
    result = build_dust_observation_daily(
        [_silver_row(dust_codes=["SA"], visibility_km=3.0)],
        policy=DustObservationPolicy(min_dust_reports=2, version="review-candidate-2"),
    )[0]

    assert result["dust_observed"] is None
    assert result["label_status"] == "unknown"
    assert "review-candidate-2:n=2:visibility_km=5:positive-only" == result["label_version"]


def test_haze_only_and_visibility_above_threshold_remain_unknown():
    rows = [
        _silver_row(dust_codes=[], visibility_km=1.0),
        _silver_row(
            station="OMDW",
            event_ts="2026-05-01T01:00:00+00:00",
            dust_codes=["DS"],
            visibility_km=5.01,
        ),
    ]

    row = build_dust_observation_daily(rows)[0]

    assert row["dust_report_count"] == 0
    assert row["dust_observed"] is None
    assert row["label_status"] == "unknown"


def test_duplicate_natural_key_is_counted_once_and_conflicts_are_rejected():
    row = _silver_row(dust_codes=["DU"], visibility_km=2.0)
    result = build_dust_observation_daily([row, row])
    assert result[0]["report_count"] == 1
    assert result[0]["dust_report_count"] == 1

    with pytest.raises(ValueError, match="Conflicting duplicate"):
        build_dust_observation_daily([
            row,
            {**row, "dust_codes": [], "visibility_km": 10.0},
        ])


@pytest.mark.parametrize("aoi_id", [None, "", "   ", 42])
def test_missing_or_invalid_aoi_is_rejected(aoi_id):
    with pytest.raises(ValueError, match="aoi_id"):
        build_dust_observation_daily([_silver_row(aoi_id=aoi_id)])


@pytest.mark.parametrize("stat_date", [None, "", "not-a-date", "2026-05-02"])
def test_missing_invalid_or_mismatched_stat_date_is_rejected(stat_date):
    with pytest.raises(ValueError, match="stat_date"):
        build_dust_observation_daily([_silver_row(stat_date=stat_date)])


def test_timezone_naive_silver_event_timestamp_is_rejected():
    with pytest.raises(ValueError, match="timezone-aware"):
        build_dust_observation_daily([
            _silver_row(event_ts="2026-05-01T00:00:00"),
        ])


def test_explicit_non_utc_offset_is_normalized_before_date_validation():
    result = build_dust_observation_daily([
        _silver_row(
            event_ts="2026-05-01T01:00:00+02:00",
            stat_date="2026-04-30",
            dust_codes=["DU"],
        ),
    ])

    assert result[0]["date_key"] == "2026-04-30"
    assert result[0]["dust_observed"] is True


@pytest.mark.parametrize(
    "kwargs",
    [
        {"min_dust_reports": 0},
        {"min_dust_reports": 1.5},
        {"visibility_threshold_km": 0},
        {"visibility_threshold_km": float("inf")},
        {"visibility_threshold_km": "5"},
        {"version": ""},
    ],
)
def test_invalid_label_policy_is_rejected(kwargs):
    with pytest.raises(ValueError):
        DustObservationPolicy(**kwargs)
