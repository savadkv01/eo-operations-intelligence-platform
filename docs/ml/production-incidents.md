# ML Production Incidents

| ID | Phase | Severity | Symptoms | Detection | Root cause | Resolution | Prevention | MTTD | MTTR |
|---|---|---|---|---|---|---|---|---|---|
| ML-001 | 14 | Sev1 | Predictions stale | Freshness check | No training run | Roll back model and trigger retrain | Freshness alert | 15m | 60m |
| ML-002 | 14 | Sev2 | Feature skew | PSI exceeds threshold | Serving schema drift | Stop promotions | Schema contracts | 1h | 2h |
| ML-003 | 14 | Sev1 | Label leakage | Validation beats production | Future feature copied | Purge dataset and retrain | PIT test | 1d | 1d |
| ML-004 | 14 | Sev2 | Low recall | Metric gate fails | Negative drift | Reject model | Acceptance gate | 1h | 4h |
| ML-005 | 14 | Sev2 | Batch timeout | Runtime/SLA alert | Dataset growth | Partition and cap batch | Batch benchmark | 15m | 1h |
| ML-006 | 14 | Sev2 | Online 5xx | API health | Model load failure | Roll back to last version | Model warm-load test | 5m | 30m |
| ML-007 | 14 | Sev2 | Concept drift | Outcome/label comparison | Distribution changed | Retrain or retire | Outcome monitoring | 1d | 3d |
| ML-008 | 14 | Sev1 | Unauthorized registry write | Audit log | Missing auth | Revoke credentials | Registry RBAC | 5m | 1h |
| ML-009 | 14 | Sev2 | Artifact corruption | SHA mismatch | Partial upload | Restore verified artifact | Hash verification | 10m | 30m |
| ML-010 | 14b | Sev1 | Dust false positives | Precision falls | Proxy label substituted | Block deployment | Independent-label gate | 1d | 2d |
