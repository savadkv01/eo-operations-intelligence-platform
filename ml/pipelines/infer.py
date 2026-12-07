from __future__ import annotations

import argparse
import json
from pathlib import Path

import joblib
import pandas as pd


def predict(model_path: str, input_path: str, output_path: str | None = None) -> dict:
    model = joblib.load(model_path)
    input_file = Path(input_path)
    if input_file.suffix == ".csv":
        frame = pd.read_csv(input_file)
    elif input_file.suffix == ".parquet":
        frame = pd.read_parquet(input_file)
    else:
        raise ValueError("Input must be CSV or Parquet")

    feature_columns = json.loads(
        (Path(model_path).parent / "feature_columns.json").read_text(encoding="utf-8")
    )
    missing = set(feature_columns).difference(frame.columns)
    if missing:
        raise ValueError(f"Missing inference features: {sorted(missing)}")
    result = frame.copy()
    result["prediction"] = model.predict(frame[feature_columns])
    if output_path:
        destination = Path(output_path)
        destination.parent.mkdir(parents=True, exist_ok=True)
        if destination.suffix == ".csv":
            result.to_csv(destination, index=False)
        else:
            result.to_parquet(destination, index=False)
    return {"row_count": len(result), "output_path": output_path}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", required=True)
    parser.add_argument("--input", required=True)
    parser.add_argument("--output")
    args = parser.parse_args()
    print(json.dumps(predict(args.model, args.input, args.output), indent=2))


if __name__ == "__main__":
    main()
