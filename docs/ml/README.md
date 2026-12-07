# Phase 14 — Machine Learning

## Status

Phase 14 provides the reusable training, evaluation, registry, inference, and
drift-monitoring implementation. Phase 14b adds climate-specific configs and
independent-label gates.

## Architecture

```mermaid
flowchart LR
  FS["Feast feature store"] --> DS["PIT training dataset"]
  DS --> SPLIT["Temporal / group split"]
  SPLIT --> TRAIN["Sklearn training pipeline"]
  TRAIN --> GATE["Acceptance gate"]
  GATE -->|pass| REG["Local registry / MLflow"]
  GATE -->|reject| QUAR["Rejected artifact"]
  REG --> BATCH["Batch inference"]
  REG --> ONLINE["Online adapter"]
  MON["PSI / metrics / freshness"] --> RET["Retrain decision"]
```

## Decision Summary

| Choice | Why |
|---|---|
| scikit-learn | Fits 16 GB RAM, deterministic, and sufficient for tabular baselines |
| Temporal split | Prevents daily autocorrelation from leaking validation events |
| Local registry | Keeps offline runs reproducible; MLflow remains the Docker registry |
| Rejected stage | Failed acceptance gates never become deployable |
| PSI monitoring | Lightweight numeric-feature drift detection |

## Commands

```powershell
python -m pip install -r ml/requirements.txt
python -m ml.pipelines.train --config ml/config/base.yaml
python -m ml.pipelines.infer --model ml/models/base/model.joblib --input data.csv --output predictions.parquet
```
