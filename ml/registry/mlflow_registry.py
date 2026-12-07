from __future__ import annotations

from typing import Any


def register_mlflow_model(
    *,
    tracking_uri: str,
    experiment_name: str,
    model_directory: str,
    metrics: dict[str, float],
    parameters: dict[str, Any],
) -> dict[str, Any]:
    """Register with MLflow when the service is available.

    The local registry remains the portable fallback, so tests and laptop runs
    do not require Docker or a live MLflow server.
    """
    try:
        import mlflow
        import mlflow.sklearn
        import joblib
    except ImportError as exc:
        raise RuntimeError("MLflow dependencies are not installed") from exc

    mlflow.set_tracking_uri(tracking_uri)
    mlflow.set_experiment(experiment_name)
    with mlflow.start_run() as run:
        mlflow.log_params(parameters)
        mlflow.log_metrics(metrics)
        mlflow.sklearn.log_model(
            joblib.load(f"{model_directory}/model.joblib"),
            "model",
        )
        return {"run_id": run.info.run_id, "status": "registered"}
