"""FIRMS-to-Kafka bridge with deterministic replay from Bronze.

FIRMS publishes in satellite-pass bursts with latency measured in hours. Replay
mode republishes recent Bronze detections in stable event-time order without
changing their acquisition timestamps.
"""

from __future__ import annotations

import argparse
import json
from datetime import date, datetime, timedelta, timezone
from typing import Any

from ingestion.api.nasa_firms import FirmsConnector
from ingestion.common.schemas import fire_event_timestamp
from ingestion.common.kafka_io import create_producer
from ingestion.common.logging_setup import get_logger
from ingestion.config.settings import settings

log = get_logger("producer.api_bridge")


def _minio_client():
    import boto3
    from botocore.config import Config

    return boto3.client(
        "s3",
        endpoint_url=settings.minio.endpoint,
        aws_access_key_id=settings.minio.access_key,
        aws_secret_access_key=settings.minio.secret_key,
        region_name=settings.minio.region,
        config=Config(s3={"addressing_style": "path"}),
    )


def _fire_key(record: dict[str, Any]) -> str:
    return "|".join(str(record.get(field, "")) for field in (
        "latitude", "longitude", "acq_date", "acq_time", "satellite", "instrument",
    ))


def read_recent_bronze_records(*, days: int = 2, client=None,
                               as_of: date | None = None,
                               start_date: date | str | None = None,
                               end_date: date | str | None = None) -> list[dict[str, Any]]:
    """Read FIRMS Bronze envelopes for an inclusive ingest-date range."""
    if days < 1:
        raise ValueError("replay days must be at least 1")
    client = client or _minio_client()
    if start_date is None and end_date is None:
        end = as_of or datetime.now(timezone.utc).date()
        start = end - timedelta(days=days - 1)
    else:
        if start_date is None or end_date is None:
            raise ValueError("both replay start_date and end_date are required")
        start = date.fromisoformat(start_date) if isinstance(start_date, str) else start_date
        end = date.fromisoformat(end_date) if isinstance(end_date, str) else end_date
        if start > end:
            raise ValueError(f"replay start date {start} is after end date {end}")

    objects: list[dict[str, Any]] = []
    ingest_date = start
    while ingest_date <= end:
        prefix = f"FIRMS/ingest_date={ingest_date}/"
        paginator = client.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=settings.minio.bucket_bronze, Prefix=prefix):
            objects.extend(page.get("Contents", []))
        ingest_date += timedelta(days=1)

    records: list[tuple[str, str, int, dict[str, Any]]] = []
    for obj in sorted(objects, key=lambda item: item["Key"]):
        body = client.get_object(Bucket=settings.minio.bucket_bronze, Key=obj["Key"])["Body"].read()
        for line_number, line in enumerate(body.decode("utf-8").splitlines()):
            if not line.strip():
                continue
            envelope = json.loads(line)
            payload = envelope.get("payload", envelope)
            if not isinstance(payload, dict):
                raise ValueError(f"FIRMS Bronze payload must be an object: {obj['Key']}")
            record = dict(payload)
            original_event_ts = envelope.get("_event_ts") or fire_event_timestamp(record)
            if original_event_ts:
                record["_event_ts"] = original_event_ts
            records.append((
                str(original_event_ts or ""),
                obj["Key"],
                line_number,
                record,
            ))
    records.sort(key=lambda entry: (entry[0], entry[1], entry[2]))
    return [entry[3] for entry in records]


def run(
    source: str = "firms",
    *,
    mode: str = "live",
    producer=None,
    connector=None,
    s3_client=None,
    replay_days: int = 2,
    replay_start_date: date | str | None = None,
    replay_end_date: date | str | None = None,
    area: str = "42,18,96,36",
    days: int = 2,
    max_records: int | None = None,
) -> int:
    """Publish live FIRMS detections or replay existing Bronze records."""
    if source != "firms":
        raise SystemExit(f"unknown source {source!r}; choose from ['firms']")
    if mode not in {"live", "replay"}:
        raise ValueError("mode must be 'live' or 'replay'")

    if mode == "live":
        connector = connector or FirmsConnector()
        records = []
        for envelope in connector.ingest(
            source=settings.climate.firms_source,
            area=area,
            days=days,
            max_records=settings.climate.firms_max_records_per_request,
        ):
            record = dict(envelope.payload)
            event_ts = envelope._event_ts or fire_event_timestamp(record)
            if event_ts:
                record["_event_ts"] = event_ts
            records.append(record)
    else:
        records = read_recent_bronze_records(
            days=replay_days, client=s3_client,
            start_date=replay_start_date, end_date=replay_end_date,
        )

    if max_records is not None:
        records = records[:max_records]

    producer = producer or create_producer()
    sent = 0
    try:
        for record in records:
            producer.send(settings.kafka.topic_fire_raw, key=_fire_key(record), value=record)
            sent += 1
    finally:
        producer.flush()
        producer.close()
    log.info("published %d FIRMS records in %s mode -> %s", sent, mode, settings.kafka.topic_fire_raw)
    return sent


def main() -> None:
    parser = argparse.ArgumentParser(description="FIRMS -> Kafka bridge / Bronze replay")
    parser.add_argument("--source", default="firms", choices=["firms"])
    parser.add_argument("--mode", choices=["live", "replay"], default="live")
    parser.add_argument("--days", type=int, default=2, help="FIRMS live API look-back days")
    parser.add_argument("--replay-days", type=int, default=2, help="recent Bronze ingest dates to replay")
    parser.add_argument("--replay-start-date", default=None, help="inclusive Bronze ingest date")
    parser.add_argument("--replay-end-date", default=None, help="inclusive Bronze ingest date")
    parser.add_argument("--area", default="42,18,96,36", help="FIRMS west,south,east,north area")
    parser.add_argument("--max", type=int, default=None, help="optional maximum records to publish")
    args = parser.parse_args()
    run(args.source, mode=args.mode, days=args.days, replay_days=args.replay_days,
        replay_start_date=args.replay_start_date, replay_end_date=args.replay_end_date,
        area=args.area, max_records=args.max)


if __name__ == "__main__":
    main()
