from __future__ import annotations

import argparse
import json
from pathlib import Path

from ml.pipelines.train import load_config, load_training_data
from ml.registry.local_registry import register_local_model
from ml.training.core import run_training


def main(argv: list[str] | None = None) -> dict:
    parser = argparse.ArgumentParser(description="Train Phase 14b climate models")
    parser.add_argument("--config", required=True)
    args = parser.parse_args(argv)
    config = load_config(args.config)
    experiment = config["experiment"]

    if "observed_dust_flag" in experiment["label_column"]:
        readiness = config["readiness"]
        if "dust_aoi_daily" in readiness["blocked_views"]:
            raise ValueError(
                "Dust classification is blocked: observed independent dust labels "
                "have not passed the positive-label gate."
            )

    frame = load_training_data(config["data"]["input"])
    directory = Path(config["registry"]["directory"])
    result = run_training(
        frame,
        label_column=experiment["label_column"],
        time_column=experiment["time_column"],
        task=experiment["task"],
        validation_fraction=experiment["validation_fraction"],
        acceptance=config["acceptance"],
        model_directory=directory,
    )
    record = register_local_model(
        directory,
        name=experiment["name"],
        version="1",
        stage=config["registry"]["stage"] if result["accepted"] else "Rejected",
        metrics=result,
        manifest={"config": args.config, "phase": "14b",
                  "readiness": config["readiness"]},
    )
    print(json.dumps(record, indent=2))
    return record


if __name__ == "__main__":
    main()
