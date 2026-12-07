from datetime import datetime, timezone

import pytest

from feature_store.quality.drift import drift_status, population_stability_index
from feature_store.quality.validation import (
    profile_rows,
    validate_numeric_bounds,
    validate_rows,
)
from feature_store.readiness import FEATURE_READINESS, may_materialize


def test_readiness_blocks_unreconciled_and_empty_domains():
    assert FEATURE_READINESS["wildfire_aoi_daily"].status == "restricted"
    assert FEATURE_READINESS["spectral_index_daily"].status == "blocked"
    assert FEATURE_READINESS["spectral_index_daily"].use == "not_available"
    assert not may_materialize(
        FEATURE_READINESS["spectral_index_daily"].status,
        allow_restricted=True,
    )
    assert not may_materialize(
        FEATURE_READINESS["wildfire_aoi_daily"].status,
        allow_restricted=False,
    )


def test_restricted_feature_views_require_explicit_scope():
    assert not may_materialize("restricted", allow_restricted=False)
    assert may_materialize("restricted", allow_restricted=True)
    assert not may_materialize("blocked", allow_restricted=True)


def test_quality_profile_and_contract_validation_report_missing_critical_values():
    rows = [
        {
            "scene_key": "SCENE-001",
            "event_timestamp": datetime(2026, 10, 31, tzinfo=timezone.utc),
            "cloud_cover": 35.4,
        },
        {
            "scene_key": "SCENE-002",
            "event_timestamp": datetime(2026, 10, 31, tzinfo=timezone.utc),
            "cloud_cover": None,
        },
    ]

    profile = profile_rows(rows, ["cloud_cover"])
    assert profile["row_count"] == 2
    assert profile["null_rates"]["cloud_cover"] == 0.5
    assert validate_rows(
        rows,
        entity_field="scene_key",
        critical_fields=["cloud_cover"],
        max_null_rate=0.1,
    ) == ["cloud_cover null rate 0.5000 exceeds 0.1000"]


def test_numeric_bounds_and_drift_checks():
    assert validate_numeric_bounds(
        [{"metric_value": 0.8}, {"metric_value": 1.2}],
        {"metric_value": (0.0, 1.0)},
    ) == ["metric_value at row 1 is outside [0.0, 1.0]: 1.2"]
    score = population_stability_index([1, 1, 2, 2, 3, 3], [10, 10, 11, 11, 12, 12])
    assert score > 0.2
    assert drift_status(score) == "warn"
    assert drift_status(0.01) == "pass"
    with pytest.raises(ValueError, match="non-empty"):
        population_stability_index([], [1.0])
