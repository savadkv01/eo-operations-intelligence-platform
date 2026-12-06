from ingestion.quality.validators import DuplicateTracker, validate_record


def test_missing_required_field_fails():
    record = {"longitude": "55.2", "acq_date": "2026-06-01"}
    outcome = validate_record(record, schema="firms_fire")
    assert not outcome.valid
    assert any("latitude" in e for e in outcome.errors)


def test_geospatial_out_of_range_fails():
    record = {"timestamp": "2024-06-01T00:00:00Z", "latitude": 120.0, "longitude": 10.0}
    outcome = validate_record(record)
    assert not outcome.valid
    assert "geospatial" in outcome.rule_hits


def test_bad_timestamp_fails():
    record = {"timestamp": "not-a-date"}
    outcome = validate_record(record)
    assert not outcome.valid
    assert "timestamp" in outcome.rule_hits


def test_duplicate_detection():
    dedup = DuplicateTracker()
    rec = {"timestamp": "2024-06-01T00:00:00Z"}
    first = validate_record(rec, checksum="abc", dedup=dedup)
    second = validate_record(rec, checksum="abc", dedup=dedup)
    assert first.valid
    assert not second.valid and "duplicate" in second.rule_hits


def test_firms_detection_schema_accepts_csv_numeric_values_and_acquisition_time():
    record = {
        "latitude": "25.1",
        "longitude": "55.2",
        "acq_date": "2026-06-01",
        "acq_time": "1042",
        "confidence": "nominal",
        "frp": "0.5",
    }

    outcome = validate_record(record, schema="firms_fire")

    assert outcome.valid, outcome.errors


def test_firms_detection_schema_rejects_bad_coordinates_time_and_negative_frp():
    record = {
        "latitude": "91",
        "longitude": "55.2",
        "acq_date": "2026-06-01",
        "acq_time": "2460",
        "confidence": "high",
        "frp": "-0.1",
    }

    outcome = validate_record(record, schema="firms_fire")

    assert not outcome.valid
    assert any("latitude" in error for error in outcome.errors)
    assert any("acq_time" in error for error in outcome.errors)
    assert any("frp" in error for error in outcome.errors)


def test_firms_detection_schema_rejects_malformed_original_event_timestamp():
    outcome = validate_record({
        "latitude": 25.1,
        "longitude": 55.2,
        "acq_date": "2026-06-01",
        "_event_ts": "not-an-event-time",
    }, schema="firms_fire")

    assert not outcome.valid
    assert any("_event_ts" in error for error in outcome.errors)
