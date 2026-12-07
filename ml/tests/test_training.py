from datetime import datetime, timedelta, timezone

import pandas as pd

from ml.monitoring.drift import psi
from ml.training.core import run_training


def test_temporal_training_and_inference_contract(tmp_path):
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    rows = []
    for index in range(30):
        rows.append({
            "event_timestamp": (start + timedelta(days=index)).isoformat(),
            "aod_mean": 0.2 + (index % 5) * 0.05,
            "wind_speed_mean": 4.0 + (index % 7),
            "label": index % 4 == 0,
        })
    frame = pd.DataFrame(rows)

    result = run_training(
        frame,
        label_column="label",
        time_column="event_timestamp",
        task="classification",
        validation_fraction=0.25,
        acceptance={"f1": 0.0, "recall": 0.0},
        model_directory=tmp_path,
    )

    assert result["feature_columns"] == ["aod_mean", "wind_speed_mean"]
    assert result["accepted"] is True
    assert (tmp_path / "model.joblib").exists()
    assert (tmp_path / "feature_columns.json").exists()
    assert (tmp_path / "metrics.json").exists()


def test_rejects_missing_label(tmp_path):
    frame = pd.DataFrame({"event_timestamp": ["2026-01-01"], "feature": [1.0]})
    try:
        run_training(
            frame,
            label_column="label",
            time_column="event_timestamp",
            task="regression",
            validation_fraction=0.2,
            acceptance={},
            model_directory=tmp_path,
        )
    except ValueError as exc:
        assert "Missing label" in str(exc)
    else:
        raise AssertionError("Missing label must fail")


def test_psi_smoke():
    reference = pd.Series([1.0, 1.2, 1.1, 0.9, 1.0])
    shifted = pd.Series([5.0, 5.2, 5.1, 4.9, 5.0])
    assert psi(reference, shifted) >= 0.0
