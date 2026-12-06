"""Validation consumer: ``eo.fire.detections.raw`` -> ``cleaned`` or DLQ.

Reads raw FIRMS detections, runs the shared fire schema and timestamp checks,
and routes valid records to the cleaned topic or invalid records to the DLQ.

Implements the validation consumer (Task 2.5) and the error-handling / DLQ
strategy (Task 10).
"""

from __future__ import annotations

import argparse

from ingestion.common.envelope import build_envelope
from ingestion.common.kafka_io import create_consumer, create_producer
from ingestion.common.logging_setup import get_logger
from ingestion.config.settings import settings
from ingestion.quality.quarantine import Quarantine
from ingestion.quality.validators import DuplicateTracker, validate_record

log = get_logger("consumer.validation")

GROUP_ID = "firms-fire-validator"


def run(max_records: int | None = None, producer=None) -> dict[str, int]:
    consumer = create_consumer([settings.kafka.topic_fire_raw], group_id=GROUP_ID)
    producer = producer or create_producer()
    quarantine = Quarantine(producer=producer, dlq_topic=settings.kafka.topic_fire_dlq)
    dedup = DuplicateTracker()
    stats = {"valid": 0, "invalid": 0}
    processed = 0
    try:
        for message in consumer:
            record = message.value
            env = build_envelope(source="FIRMS", payload=record, batch_id="validate",
                                 event_ts=record.get("_event_ts"))
            outcome = validate_record(record, schema="firms_fire",
                                      checksum=env._checksum, dedup=dedup)
            if outcome.valid:
                key = "|".join(str(record.get(field, "")) for field in (
                    "latitude", "longitude", "acq_date", "acq_time", "satellite", "instrument",
                ))
                producer.send(settings.kafka.topic_fire_cleaned, key=key, value=record)
                stats["valid"] += 1
            else:
                quarantine.send("FIRMS", record, outcome.errors,
                                key=str(record.get("latitude", "")))
                stats["invalid"] += 1
            consumer.commit()
            processed += 1
            if max_records and processed >= max_records:
                break
    finally:
        producer.flush()
        consumer.close()
    log.info("validation done: %s", stats)
    return stats


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Validate FIRMS detections -> cleaned/DLQ")
    parser.add_argument("--max", type=int, default=None)
    args = parser.parse_args()
    run(args.max)
