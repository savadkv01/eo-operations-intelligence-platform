from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression, Ridge
from sklearn.metrics import (
    accuracy_score,
    f1_score,
    mean_absolute_error,
    mean_squared_error,
    precision_score,
    recall_score,
)
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler


def temporal_split(
    frame: pd.DataFrame,
    time_column: str,
    validation_fraction: float,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    if time_column not in frame:
        raise ValueError(f"Missing split column: {time_column}")
    if not 0 < validation_fraction < 1:
        raise ValueError("validation_fraction must be between zero and one")
    ordered = frame.sort_values(time_column).reset_index(drop=True)
    cutoff = max(1, int(len(ordered) * (1 - validation_fraction)))
    return ordered.iloc[:cutoff], ordered.iloc[cutoff:]


def _baseline(train: pd.DataFrame, validation: pd.DataFrame, label: str, task: str):
    if task == "classification":
        value = int(train[label].mode().iloc[0])
        return np.full(len(validation), value)
    value = float(train[label].mean())
    return np.full(len(validation), value)


def run_training(
    frame: pd.DataFrame,
    *,
    label_column: str,
    time_column: str,
    task: str,
    validation_fraction: float,
    acceptance: dict[str, float],
    model_directory: str | Path,
) -> dict[str, Any]:
    if label_column not in frame:
        raise ValueError(f"Missing label: {label_column}")
    if time_column not in frame:
        raise ValueError(f"Missing time column: {time_column}")
    if frame[label_column].isna().any():
        raise ValueError("The label column contains null values")

    train, validation = temporal_split(frame, time_column, validation_fraction)
    feature_columns = [
        column
        for column in frame.columns
        if column not in {label_column, time_column}
    ]
    if not feature_columns:
        raise ValueError("At least one feature column is required")

    numeric = [column for column in feature_columns if pd.api.types.is_numeric_dtype(frame[column])]
    categorical = [column for column in feature_columns if column not in numeric]
    transformers = []
    if numeric:
        transformers.append(("numeric", Pipeline([
            ("impute", SimpleImputer(strategy="median")),
            ("scale", StandardScaler()),
        ]), numeric))
    if categorical:
        transformers.append(("categorical", Pipeline([
            ("impute", SimpleImputer(strategy="most_frequent")),
            ("encode", OneHotEncoder(handle_unknown="ignore")),
        ]), categorical))

    preprocessor = ColumnTransformer(transformers)
    if task == "classification":
        estimator = LogisticRegression(max_iter=500, class_weight="balanced")
    elif task == "regression":
        estimator = Ridge(alpha=1.0)
    else:
        raise ValueError("task must be classification or regression")

    model = Pipeline([("preprocess", preprocessor), ("model", estimator)])
    model.fit(train[feature_columns], train[label_column])
    predicted = model.predict(validation[feature_columns])
    baseline = _baseline(train, validation, label_column, task)

    metrics: dict[str, float]
    if task == "classification":
        metrics = {
            "accuracy": float(accuracy_score(validation[label_column], predicted)),
            "precision": float(precision_score(validation[label_column], predicted, zero_division=0)),
            "recall": float(recall_score(validation[label_column], predicted, zero_division=0)),
            "f1": float(f1_score(validation[label_column], predicted, zero_division=0)),
            "baseline_accuracy": float(accuracy_score(validation[label_column], baseline)),
        }
    else:
        rmse = float(np.sqrt(mean_squared_error(validation[label_column], predicted)))
        metrics = {
            "mae": float(mean_absolute_error(validation[label_column], predicted)),
            "rmse": rmse,
            "baseline_mae": float(mean_absolute_error(validation[label_column], baseline)),
        }

    gates = {}
    for metric_name, minimum in acceptance.items():
        gates[metric_name] = {
            "minimum": float(minimum),
            "actual": float(metrics.get(metric_name, 0.0)),
            "passed": float(metrics.get(metric_name, 0.0)) >= float(minimum),
        }
    accepted = all(gate["passed"] for gate in gates.values())

    destination = Path(model_directory)
    destination.mkdir(parents=True, exist_ok=True)
    joblib.dump(model, destination / "model.joblib")
    (destination / "feature_columns.json").write_text(
        json.dumps(feature_columns, indent=2) + "\n",
        encoding="utf-8",
    )
    (destination / "metrics.json").write_text(
        json.dumps({**metrics, "accepted": accepted, "gates": gates}, indent=2)
        + "\n",
        encoding="utf-8",
    )
    return {**metrics, "accepted": accepted, "gates": gates,
            "feature_columns": feature_columns}
