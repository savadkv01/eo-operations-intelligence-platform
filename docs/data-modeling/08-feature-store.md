# 08 - Feature Store Design

> **Phase 6 - Data Modeling** · Document 08 of 18

## Scope

Conceptual feature store sourcing from Silver/Gold; Feast-style offline+online split.

## Feature Groups

| Group | Features |
| --- | --- |
| EO fire risk | ndvi, dryness, frp_trend, weather_idx |
| EO spectral index | ndvi_mean, ndwi_mean, nbr_mean, valid_pixel_fraction (from Silver `obs_index`) |

## Online vs Offline

| Store | Source | Latency | Use |
| --- | --- | --- | --- |
| Offline | Parquet/DuckDB Gold (Iceberg at scale) | minutes | training, backfill |
| Online | PostgreSQL/Redis | ms | inference serving |

## Reuse Strategy

- Satellite, orbit, and space-weather feature groups were transferred to the separate SSA project. Active feature sources use EO and environmental entities; point-in-time joins prevent leakage.

## Cross References

- [04-gold-layer.md](04-gold-layer.md) · [09-vector-model.md](09-vector-model.md)
