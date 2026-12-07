from datetime import datetime, timezone

import pandas as pd
import pytest

from feature_store.training.dust_labels import build_future_dust_label_candidates


def _entities(issue_timestamp="2026-05-01T23:59:00Z"):
    return pd.DataFrame([{
        "aoi_key": "AOI-DXB",
        "event_timestamp": issue_timestamp,
    }])


def _label(date_key, dust_observed=True, *, source="IEM_METAR", aoi_key="AOI-DXB"):
    return {
        "aoi_key": aoi_key,
        "date_key": date_key,
        "dust_observed": dust_observed,
        "label_status": "positive" if dust_observed else "unknown",
        "label_source": source,
        "label_version": "iem-metar-positive-only-v1:n=1:visibility_km=5:positive-only",
        "label_approval_status": "unapproved",
        "label_gate_status": "blocked",
    }


@pytest.mark.parametrize(
    ("calendar_day_offset", "target_date"),
    [(1, "2026-05-02"), (2, "2026-05-03")],
)
def test_aligns_only_future_calendar_day_metar_candidates(calendar_day_offset, target_date):
    result = build_future_dust_label_candidates(
        _entities(),
        pd.DataFrame([_label(target_date)]),
        calendar_day_offset=calendar_day_offset,
    )

    assert len(result) == 1
    assert result.iloc[0]["candidate_label"] == 1
    assert result.iloc[0]["target_date"] == target_date
    assert result.iloc[0]["calendar_day_offset"] == calendar_day_offset
    assert result.iloc[0]["label_source"] == "IEM_METAR"
    assert result.iloc[0]["label_approval_status"] == "unapproved"
    assert result.iloc[0]["label_gate_status"] == "blocked"
    assert "label" not in result.columns


def test_multiple_issue_times_on_one_utc_day_match_one_daily_label():
    entities = pd.DataFrame([
        {"aoi_key": "AOI-DXB", "event_timestamp": "2026-05-01T01:00:00Z"},
        {"aoi_key": "AOI-DXB", "event_timestamp": "2026-05-01T23:59:00Z"},
    ])

    result = build_future_dust_label_candidates(
        entities,
        pd.DataFrame([_label("2026-05-02")]),
        calendar_day_offset=1,
    )

    assert len(result) == 2
    assert set(result["target_date"]) == {"2026-05-02"}
    assert set(result["calendar_day_offset"]) == {1}


def test_unknown_missing_weather_is_omitted_not_converted_to_negative():
    result = build_future_dust_label_candidates(
        _entities(),
        pd.DataFrame([_label("2026-05-02", dust_observed=None)]),
        calendar_day_offset=1,
    )

    assert result.empty
    assert "candidate_label" in result.columns


def test_rejects_negative_or_non_independent_labels():
    with pytest.raises(ValueError, match="Negative dust labels"):
        build_future_dust_label_candidates(
            _entities(),
            pd.DataFrame([_label("2026-05-02", dust_observed=False)]),
            calendar_day_offset=1,
        )

    with pytest.raises(ValueError, match="IEM_METAR"):
        build_future_dust_label_candidates(
            _entities(),
            pd.DataFrame([_label("2026-05-02", source="PRODUCT_RULE")]),
            calendar_day_offset=1,
        )


def test_dust_candidates_cannot_bypass_the_blocked_readiness_gate():
    row = _label("2026-05-02")
    row["label_gate_status"] = "approved"

    with pytest.raises(ValueError, match="remain blocked"):
        build_future_dust_label_candidates(
            _entities(),
            pd.DataFrame([row]),
            calendar_day_offset=1,
        )


@pytest.mark.parametrize("calendar_day_offset", [0, 3])
def test_only_one_or_two_calendar_day_offsets_are_supported(calendar_day_offset):
    with pytest.raises(ValueError, match="1 or 2"):
        build_future_dust_label_candidates(
            _entities(),
            pd.DataFrame([_label("2026-05-02")]),
            calendar_day_offset=calendar_day_offset,
        )


def test_target_date_uses_utc_issue_day():
    entities = _entities("2026-05-02T00:30:00+02:00")
    labels = pd.DataFrame([_label("2026-05-02")])

    result = build_future_dust_label_candidates(
        entities,
        labels,
        calendar_day_offset=1,
    )

    assert result.iloc[0]["target_date"] == "2026-05-02"
    assert result.iloc[0]["event_timestamp"] == pd.Timestamp(
        datetime(2026, 5, 1, 22, 30, tzinfo=timezone.utc)
    )


def test_rejects_timezone_naive_issue_timestamp():
    with pytest.raises(ValueError, match="timezone-aware"):
        build_future_dust_label_candidates(
            _entities("2026-05-01T23:59:00"),
            pd.DataFrame([_label("2026-05-02")]),
            calendar_day_offset=1,
        )


@pytest.mark.parametrize("aoi_key", [None, "", "   ", 42])
def test_rejects_missing_or_invalid_aoi_keys(aoi_key):
    entities = pd.DataFrame([{
        "aoi_key": aoi_key,
        "event_timestamp": "2026-05-01T23:59:00Z",
    }])
    with pytest.raises(ValueError, match="AOI"):
        build_future_dust_label_candidates(
            entities,
            pd.DataFrame([_label("2026-05-02")]),
            calendar_day_offset=1,
        )


@pytest.mark.parametrize("aoi_key", [None, "", "   ", 42])
def test_rejects_missing_or_invalid_label_aoi_keys(aoi_key):
    with pytest.raises(ValueError, match="AOI"):
        build_future_dust_label_candidates(
            _entities(),
            pd.DataFrame([_label("2026-05-02", aoi_key=aoi_key)]),
            calendar_day_offset=1,
        )


@pytest.mark.parametrize("date_key", [None, "", "2026-13-01", "2026-05-02T00:00:00Z"])
def test_rejects_missing_or_invalid_observation_date_keys(date_key):
    with pytest.raises(ValueError, match="ISO date"):
        build_future_dust_label_candidates(
            _entities(),
            pd.DataFrame([_label(date_key)]),
            calendar_day_offset=1,
        )
