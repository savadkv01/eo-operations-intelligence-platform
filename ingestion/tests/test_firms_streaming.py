from __future__ import annotations

from datetime import date
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import Mock

from ingestion.config.settings import settings
from ingestion.streaming.consumers import raw_ingest_consumer, validation_consumer
from ingestion.streaming.producers import api_bridge_producer


class _FakeS3:
    def __init__(self, objects):
        self.objects = objects

    def get_paginator(self, _operation):
        return self

    def paginate(self, *, Bucket, Prefix):
        contents = [
            {"Key": key}
            for key in self.objects
            if key.startswith(Prefix)
        ]
        return [{"Contents": contents}]

    def get_object(self, *, Bucket, Key):
        return {"Body": BytesIO(self.objects[Key])}


def _envelope(event_ts, payload):
    import json

    return (
        json.dumps({"_source": "FIRMS", "_event_ts": event_ts, "payload": payload}) + "\n"
    ).encode()


def test_bronze_replay_orders_records_stably_and_keeps_original_event_times():
    first = {
        "acq_date": "2026-06-01", "acq_time": "1042", "latitude": "25",
        "longitude": "55", "frp": "4.2",
    }
    second = {
        "acq_date": "2026-06-01", "acq_time": "0830", "latitude": "24",
        "longitude": "54", "frp": "1.5",
    }
    client = _FakeS3({
        "FIRMS/ingest_date=2026-06-01/z.jsonl": _envelope("2026-06-01T10:42:00Z", first),
        "FIRMS/ingest_date=2026-06-02/a.jsonl": _envelope("2026-06-01T08:30:00Z", second),
    })

    rows = api_bridge_producer.read_recent_bronze_records(
        days=2, client=client, as_of=date(2026, 6, 2),
    )
    replayed_again = api_bridge_producer.read_recent_bronze_records(
        days=2, client=client, as_of=date(2026, 6, 2),
    )

    assert replayed_again == rows
    assert [row["latitude"] for row in rows] == ["24", "25"]
    assert [row["_event_ts"] for row in rows] == [
        "2026-06-01T08:30:00Z", "2026-06-01T10:42:00Z",
    ]


def test_bronze_replay_reads_an_explicit_backfill_date_range():
    client = _FakeS3({
        "FIRMS/ingest_date=2026-05-31/a.jsonl": _envelope("2026-05-30T10:42:00Z", {}),
        "FIRMS/ingest_date=2026-06-01/b.jsonl": _envelope("2026-05-31T08:30:00Z", {}),
        "FIRMS/ingest_date=2026-06-02/c.jsonl": _envelope("2026-06-02T08:30:00Z", {}),
    })

    rows = api_bridge_producer.read_recent_bronze_records(
        client=client, start_date="2026-06-01", end_date="2026-06-02",
    )

    assert len(rows) == 2
    assert [row["_event_ts"] for row in rows] == [
        "2026-05-31T08:30:00Z", "2026-06-02T08:30:00Z",
    ]


def test_replay_publishes_to_fire_raw_topic_without_rewriting_event_time(monkeypatch):
    records = [{"latitude": "25", "longitude": "55", "_event_ts": "2026-06-01T10:42:00Z"}]
    monkeypatch.setattr(api_bridge_producer, "read_recent_bronze_records", lambda **_kwargs: records)
    producer = Mock()

    sent = api_bridge_producer.run(mode="replay", producer=producer, s3_client=object())

    assert sent == 1
    producer.send.assert_called_once_with(
        "eo.fire.detections.raw", key="25|55||||", value=records[0],
    )
    producer.flush.assert_called_once()
    producer.close.assert_called_once()


def test_firms_topics_are_registered_with_raw_cleaned_and_single_partition_dlq():
    topics = settings.kafka.all_topics

    assert topics[settings.kafka.topic_fire_raw] == settings.kafka.num_partitions
    assert topics[settings.kafka.topic_fire_cleaned] == settings.kafka.num_partitions
    assert topics[settings.kafka.topic_fire_dlq] == 1


def test_live_bridge_publishes_connector_event_time_unchanged():
    record = {"latitude": "25", "longitude": "55", "acq_date": "2026-06-01", "acq_time": "1042"}
    connector = Mock()
    connector.ingest.return_value = [
        SimpleNamespace(payload=record, _event_ts="2026-06-01T10:42:00Z"),
    ]
    producer = Mock()

    sent = api_bridge_producer.run(mode="live", connector=connector, producer=producer)

    assert sent == 1
    connector.ingest.assert_called_once()
    published = producer.send.call_args.kwargs["value"]
    assert published["_event_ts"] == "2026-06-01T10:42:00Z"


def test_raw_consumer_lands_firms_envelope_with_source_event_time(monkeypatch):
    record = {
        "latitude": "25", "longitude": "55", "acq_date": "2026-06-01",
        "acq_time": "1042", "_event_ts": "2026-06-01T10:42:00Z",
    }
    consumer = Mock()
    consumer.__iter__ = lambda _self: iter([SimpleNamespace(value=record)])
    monkeypatch.setattr(raw_ingest_consumer, "create_consumer", lambda *_args, **_kwargs: consumer)
    writer = Mock()

    assert raw_ingest_consumer.run(batch_size=1, max_batches=1, writer=writer) == 1

    source, _batch_id, envelopes = writer.write_batch.call_args.args
    assert source == "FIRMS"
    assert envelopes[0]._source == "FIRMS"
    assert envelopes[0]._event_ts == record["_event_ts"]
    consumer.commit.assert_called_once()
    consumer.close.assert_called_once()


def test_raw_consumer_timeout_flushes_final_partial_batch(monkeypatch):
    records = [{"record": index} for index in range(3)]
    consumer = Mock()
    consumer.__iter__ = lambda _self: iter(
        [SimpleNamespace(value=record) for record in records]
    )
    create_consumer = Mock(return_value=consumer)
    monkeypatch.setattr(raw_ingest_consumer, "create_consumer", create_consumer)
    logger = Mock()
    monkeypatch.setattr(raw_ingest_consumer, "log", logger)
    writer = Mock()

    written = raw_ingest_consumer.run(
        batch_size=2,
        max_batches=2,
        writer=writer,
        consumer_timeout_ms=5_000,
    )

    assert written == 3
    create_consumer.assert_called_once_with(
        [settings.kafka.topic_fire_raw],
        group_id=raw_ingest_consumer.GROUP_ID,
        consumer_timeout_ms=5_000,
    )
    assert [len(call.args[2]) for call in writer.write_batch.call_args_list] == [2, 1]
    assert consumer.commit.call_count == 2
    consumer.close.assert_called_once()
    logger.info.assert_called_once_with("raw consumer wrote %d records in %d batches", 3, 2)


def test_validation_consumer_routes_valid_fire_and_invalid_frp_to_cleaned_and_dlq(monkeypatch):
    valid = {
        "latitude": "25.1", "longitude": "55.2", "acq_date": "2026-06-01",
        "acq_time": "1042", "confidence": "nominal", "frp": "2.5",
        "_event_ts": "2026-06-01T10:42:00Z",
    }
    invalid = {**valid, "frp": "-1"}
    consumer = Mock()
    consumer.__iter__ = lambda _self: iter([
        SimpleNamespace(value=valid), SimpleNamespace(value=invalid),
    ])
    monkeypatch.setattr(validation_consumer, "create_consumer", lambda *_args, **_kwargs: consumer)
    producer = Mock()

    stats = validation_consumer.run(max_records=2, producer=producer)

    assert stats == {"valid": 1, "invalid": 1}
    producer.send.assert_any_call("eo.fire.detections.cleaned", key="25.1|55.2|2026-06-01|1042||", value=valid)
    assert producer.send.call_args_list[-1].args[0] == "eo.fire.detections.dlq"
    assert consumer.commit.call_count == 2
    consumer.close.assert_called_once()
