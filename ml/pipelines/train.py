from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any

import yaml
import pandas as pd

from ml.registry.local_registry import register_local_model
from ml.training.core import run_training


def load_config(path: str | Path) -> dict[str, Any]:
    with Path(path).open("r", encoding="utf-8") as handle:
        return yaml.safe_load(handle)


def load_training_data(path: str | Path) -> pd.DataFrame:
    source = Path(path)
    if not source.exists():
        raise FileNotFoundError(
            f"Training data is not configured or unavailable: {source}"
        )
    if source.suffix == ".csv":
        return pd.read_csv(source)
    if source.suffix == ".parquet":
        return pd.read_parquet(source)
    raise ValueError("Training data must be CSV or Parquet")


def main(argv: list[str] | None = None) -> dict[str, Any]:
    parser = argparse.ArgumentParser(description="Train a Phase 14 ML model")
    parser.add_argument("--config", required=True)
    args = parser.parse_args(argv)

    config = load_config(args.config)
    experiment = config["experiment"]
    frame = load_training_data(config["data"]["input"])
    directory = Path(config["registry"]["directory"])

    metrics = run_training(
        frame,
        label_column=experiment["label_column"],
        time_column=experiment["time_column"],
        task=experiment["task"],
        validation_fraction=experiment["validation_fraction"],
        acceptance=config["acceptance"],
        model_directory=directory,
    )
    registry = register_local_model(
        directory,
        name=experiment["name"],
        version="1",
        stage=config["registry"]["stage"] if metrics["accepted"] else "Rejected",
        metrics=metrics,
        manifest={
            "config": str(args.config),
                "data_hash": hashlib.sha256(
                    pd.util.hash_pandas_object(frame, index=True).values.tobytes()
                ).hexdigest(),
            "readiness": config["readiness"],
        },
    )
    print(json.dumps({
        "training": metrics,
        "registry": registry,
    }, indent=2, default=str))
    return registry


if __name__ == "__main__":
    main()
