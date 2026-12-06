"""Run an offline Bronze-to-Gold EO fire demonstration with synthetic records."""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timedelta, timezone

from transformation.batch.bronze_to_silver import silver_fire
from transformation.batch.silver_to_gold import gold_earth_observation
from transformation.cleaning.validation_framework import expect_not_null, expect_unique, run_checkpoint
from transformation.common.io import unwrap_bronze, write_json, write_ndjson
from transformation.common.lineage import LineageRecord, new_run_id
from transformation.common.logging_setup import get_logger
from transformation.config.settings import settings

log = get_logger("demo")
OUTPUT_DIR = settings.local_output


def run(records: int = 60) -> dict:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    run_id = new_run_id("demo")
    start = datetime(2026, 6, 1, tzinfo=timezone.utc)
    bronze = []
    for i in range(records):
        event = start + timedelta(minutes=i)
        bronze.append(unwrap_bronze({
            "_source": "FIRMS_DEMO", "_ingest_id": f"demo-{i}", "_batch_id": run_id,
            "payload": {
                "latitude": 24.0 + (i % 10) / 10, "longitude": 54.0 + (i % 10) / 10,
                "acq_date": event.date().isoformat(), "acq_time": event.strftime("%H%M"),
                "satellite": "N", "instrument": "VIIRS", "confidence": "nominal",
                "bright_ti4": 320.0 + i % 10, "frp": 12.5 + i % 10,
            },
        }))

    silver = silver_fire(bronze)
    checkpoint = run_checkpoint(
        silver.rows,
        [expect_not_null("event_ts"), expect_not_null("fire_key"),
         expect_unique(["fire_key"])],
        name="silver_fire",
    )
    gold = gold_earth_observation(silver.rows)
    write_ndjson(OUTPUT_DIR / "silver_fire.jsonl", silver.rows)
    write_ndjson(OUTPUT_DIR / "quarantine.jsonl", silver.quarantine)
    write_json(OUTPUT_DIR / "gold_eo_daily.json", gold)

    lineage = LineageRecord(
        run_id=run_id, job="demo", layer_from="bronze", layer_to="gold",
        inputs=["fire"], outputs=["silver_fire", "kpi_eo_daily"],
        rows_in=silver.rows_in, rows_out=len(silver.rows), rows_rejected=len(silver.quarantine),
    ).complete()
    write_json(OUTPUT_DIR / "lineage.json", lineage.to_dict())
    summary = {
        "run_id": run_id, "silver": {"fire": len(silver.rows)},
        "quarantined": lineage.rows_rejected, "gold": {"eo_daily_rows": len(gold)},
        "checkpoint_passed": checkpoint.passed, "checkpoint_failures": checkpoint.failures,
        "output_dir": str(OUTPUT_DIR),
    }
    log.info("transformation demo complete: %s", summary)
    print(json.dumps(summary, indent=2))
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Infra-free EO transformation demo")
    parser.add_argument("--records", type=int, default=60)
    args = parser.parse_args()
    run(args.records)


if __name__ == "__main__":
    main()
