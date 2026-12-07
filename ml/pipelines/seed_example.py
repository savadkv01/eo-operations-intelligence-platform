from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd


def build_example(rows: int = 100) -> pd.DataFrame:
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    return pd.DataFrame([
        {
            "event_timestamp": (start + timedelta(days=index)).isoformat(),
            "detections": index % 11,
            "max_frp": 10.0 + (index % 7) * 3.5,
            "days_since_previous_observation": index % 5,
            "label": int((index % 11 >= 7)),
        }
        for index in range(rows)
    ])


def main() -> None:
    parser = argparse.ArgumentParser(description="Create a synthetic ML smoke dataset")
    parser.add_argument("--output", default="ml/data/example-training.parquet")
    parser.add_argument("--rows", type=int, default=100)
    args = parser.parse_args()
    if args.rows < 20:
        raise ValueError("rows must be at least 20")
    destination = Path(args.output)
    destination.parent.mkdir(parents=True, exist_ok=True)
    build_example(args.rows).to_parquet(destination, index=False)
    print(destination)


if __name__ == "__main__":
    main()
