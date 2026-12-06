from ingestion.common.schemas import fire_event_timestamp
from transformation.batch.gold_lakehouse import load_aoi_reference
from transformation.streaming.spark_streaming import (
    OUTPUT_DATASET,
    STREAM_TOPIC,
    WINDOW_DURATION,
    WATERMARK_DELAY,
    assign_fire_aois,
    extract_fire_fields,
)


def test_firms_stream_parser_preserves_original_event_time_and_numeric_fields():
    record = {
        "_event_ts": "2026-06-01T10:42:00Z",
        "acq_date": "2026-06-01",
        "acq_time": "1042",
        "latitude": "25.1",
        "longitude": "55.2",
        "frp": "18.4",
    }

    fields = extract_fire_fields(record)

    assert fields == {
        "event_time": "2026-06-01T10:42:00Z",
        "latitude": 25.1,
        "longitude": 55.2,
        "frp": 18.4,
    }
    assert fire_event_timestamp(record) == record["_event_ts"]


def test_firms_stream_uses_shared_aoi_reference_for_reporting_and_overlays():
    aois = load_aoi_reference()

    assigned = assign_fire_aois(25.0, 55.0, aois)

    assert assigned
    assert "AOI-DXB" in assigned or "AOI-COAST" in assigned


def test_stream_contract_is_hourly_firms_aoi_output():
    assert STREAM_TOPIC == "eo.fire.detections.cleaned"
    assert OUTPUT_DATASET == "stream_fire_aoi_1h"
    assert WINDOW_DURATION == "1 hour"
    assert WATERMARK_DELAY == "6 hours"
