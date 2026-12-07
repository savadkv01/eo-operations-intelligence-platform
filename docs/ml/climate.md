# Phase 14b — Climate / Dust / Air-Quality ML

## Use-Case Gates

| Use case | Label | Status |
|---|---|---|
| AOD → PM2.5 regression | Paired OpenAQ PM2.5 | Configured; blocked until paired dataset is certified |
| Dust-event forecast | Independent METAR/IEM observed dust | Blocked by positive-label gate |
| Heatwave forecast | Independent LST anomaly/observed event | Deferred; LST unavailable |
| Dust/smoke CV | Sentinel-2 controlled tiles | Deferred for 16 GB feasibility |

## Leakage and Splits

- Labels use only the issue horizon and are excluded from feature columns.
- Validation is time-ordered with an embargo equal to the forecast horizon.
- Region/AOI is included in the entity split only by the base PIT utilities;
  cross-AOI leakage is prevented by per-AOI temporal datasets.

## Commands

```powershell
python -m ml.pipelines.climate_train --config ml/config/climate-aod-pm.yaml
python -m ml.pipelines.climate_train --config ml/config/climate-dust.yaml
```
