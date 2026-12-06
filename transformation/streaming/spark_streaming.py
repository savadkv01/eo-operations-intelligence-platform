"""FIRMS fire-detection streaming transformation.

Kafka(``eo.fire.detections.cleaned``) -> event-time parse -> AOI attribution ->
one-hour tumbling window -> Silver Parquet. FIRMS publication latency is
typically hours, so this is a delayed event-time demonstration, not a
sub-minute alerting service.

PySpark is imported only inside :func:`run`, keeping offline tests lightweight.
"""

from __future__ import annotations

from typing import Any

from ingestion.common.schemas import fire_event_timestamp
from transformation.common.logging_setup import get_logger
from transformation.config.settings import settings

log = get_logger("streaming")

STREAM_TOPIC = "eo.fire.detections.cleaned"
OUTPUT_DATASET = "stream_fire_aoi_1h"
WINDOW_DURATION = "1 hour"
WATERMARK_DELAY = "6 hours"


def extract_fire_fields(record: dict[str, Any]) -> dict[str, Any]:
    """Pure-Python reference for parsing one cleaned FIRMS topic record."""
    def numeric(value: Any) -> float | None:
        if value in (None, ""):
            return None
        try:
            return float(value)
        except (TypeError, ValueError):
            return None

    return {
        "event_time": fire_event_timestamp(record),
        "latitude": numeric(record.get("latitude")),
        "longitude": numeric(record.get("longitude")),
        "frp": numeric(record.get("frp")),
    }


def assign_fire_aois(
    latitude: float | None,
    longitude: float | None,
    aois: list[dict[str, Any]],
) -> list[str]:
    """Return one reporting AOI plus any shared-seed event overlays."""
    from transformation.geospatial.spatial_transform import attributed_aoi_keys

    return attributed_aoi_keys(latitude, longitude, aois)


def parse_fire_json(raw):  # pragma: no cover - requires Spark
    """Parse Kafka's JSON ``value`` using the FIRMS cleaned-record contract."""
    from pyspark.sql import functions as F
    from pyspark.sql.types import StringType, StructField, StructType

    schema = StructType([
        StructField("_event_ts", StringType()),
        StructField("latitude", StringType()),
        StructField("longitude", StringType()),
        StructField("frp", StringType()),
        StructField("acq_date", StringType()),
        StructField("acq_time", StringType()),
        StructField("confidence", StringType()),
    ])
    parsed = raw.select(F.from_json(F.col("value").cast("string"), schema).alias("r"))
    return parsed.select(
        F.col("r._event_ts").alias("event_timestamp"),
        F.col("r.latitude").cast("double").alias("latitude"),
        F.col("r.longitude").cast("double").alias("longitude"),
        F.col("r.frp").cast("double").alias("frp"),
    ).withColumn("event_time", F.to_timestamp("event_timestamp"))


def run() -> None:  # pragma: no cover - requires Spark + Kafka
    """Start the one-hour, AOI-keyed FIRMS event-time aggregation."""
    from pyspark.sql import functions as F
    from pyspark.sql.types import ArrayType, StringType

    from transformation.batch.gold_lakehouse import load_aoi_reference
    from transformation.common.spark import build_spark_session

    spark = build_spark_session("firms-fire-stream")
    spark.sparkContext.setLogLevel("WARN")
    aois = load_aoi_reference()
    if not aois:
        raise RuntimeError("shared AOI reference seed is empty; refusing unkeyed fire output")

    raw = (
        spark.readStream.format("kafka")
        .option("kafka.bootstrap.servers", settings.streaming.bootstrap_servers)
        .option("subscribe", STREAM_TOPIC)
        .option("startingOffsets", "latest")
        .load()
    )
    parsed = parse_fire_json(raw)
    assign_udf = F.udf(
        lambda lat, lon: assign_fire_aois(lat, lon, aois),
        ArrayType(StringType()),
    )
    keyed = (
        parsed.filter(
            F.col("event_time").isNotNull()
            & F.col("latitude").isNotNull()
            & F.col("longitude").isNotNull()
        )
        .withColumn("aoi_keys", assign_udf("latitude", "longitude"))
        .withColumn("aoi_key", F.explode("aoi_keys"))
        .filter(F.col("aoi_key").isNotNull())
    )
    windowed = (
        keyed.withWatermark("event_time", WATERMARK_DELAY)
        .groupBy(F.window("event_time", WINDOW_DURATION), F.col("aoi_key"))
        .agg(
            F.count("*").alias("detections"),
            F.avg("frp").alias("mean_frp"),
            F.max("frp").alias("max_frp"),
        )
        .select(
            F.col("window.start").alias("window_start"),
            F.col("window.end").alias("window_end"),
            "aoi_key",
            "detections",
            "mean_frp",
            "max_frp",
        )
    )

    query = (
        windowed.writeStream.format("parquet")
        .option("path", settings.lake.path("silver", OUTPUT_DATASET))
        .option("checkpointLocation", f"{settings.spark.checkpoint_dir}/{OUTPUT_DATASET}")
        .outputMode("append")
        .trigger(processingTime=settings.streaming.trigger_interval)
        .start()
    )
    log.info("FIRMS streaming query started: %s topic=%s", query.id, STREAM_TOPIC)
    query.processAllAvailable()
    log.info("FIRMS streaming query ready: %s", query.id)
    query.awaitTermination()


if __name__ == "__main__":  # pragma: no cover
    run()
