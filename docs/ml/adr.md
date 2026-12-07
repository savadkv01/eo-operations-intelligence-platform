# ML Architecture Decision Records

## ADR-ML-01: Use Tabular scikit-learn Baselines

Choose: scikit-learn pipelines.
Why: deterministic, low-memory, suitable for readiness-gated tabular MVP.
Alternative: PyTorch; rejected for the MVP due to higher complexity and no image
or sequence workload proving a benefit.
Trade-off: limited nonlinear and representation learning.

## ADR-ML-02: Temporal Validation

Choose: chronological splits with embargo.
Why: daily EO observations are autocorrelated and entity-random splits leak.
Alternative: random split; rejected.
Trade-off: fewer rows in validation and higher variance.

## ADR-ML-03: Local Registry with MLflow

Choose: portable local JSON/joblib registry plus Docker MLflow.
Why: tests and offline runs remain available without infrastructure.
Alternative: MLflow-only; rejected for offline reproducibility.
Trade-off: two metadata implementations until promotion automation.

## ADR-ML-04: Independent Climate Labels

Choose: reject product-rule proxies as dust/forecast targets.
Why: independent positive evidence is required to measure precision and recall.
Alternative: self-label with `dust_flag`; rejected due to circular validation.
Trade-off: climate dust model remains blocked longer.
