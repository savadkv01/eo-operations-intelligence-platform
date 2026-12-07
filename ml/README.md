# Machine Learning (Phase 14)

The ML package provides a reproducible, readiness-gated training and inference
stack for the platform. It uses scikit-learn, local artifacts, and optional
MLflow tracking/registry. All source data must pass feature-store readiness
before a training run.

## Use

```powershell
python -m pip install -r ml/requirements.txt
python -m ml.pipelines.train --config ml/config/base.yaml
python -m ml.pipelines.infer --config ml/config/base.yaml --input ml/data/example-input.parquet
```

## Layout

- `pipelines/`: config-driven training and batch/online inference
- `training/`: split, model, metric, and acceptance logic
- `registry/`: MLflow and local registry adapters
- `monitoring/`: drift and feature-baseline utilities
- `config/`: reusable experiment and inference settings
- `tests/`: unit and smoke tests
- `climate/`: Phase 14b adapters and use-case configs

## Safety

The trainer refuses blocked feature views and unsupported label leakage patterns.
The default configuration is deliberately disabled until a domain-approved,
independent, point-in-time dataset is supplied.

