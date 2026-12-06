# 10 - Geospatial Transformation Design

> **Phase 9 - Data Transformation** · Document 10 of 19

## Purpose

Normalize coordinates, build spatial keys, and prepare AOI and grid-based joins for Earth-observation and environmental datasets.

## Coordinate Transformation Strategy

| Step | Rule | Code |
| --- | --- | --- |
| Datum | all coordinates conformed to **WGS84 / EPSG:4326** | (ingestion + Silver) |
| Longitude wrap | wrap into [-180, 180) | `normalize_lon` |
| Latitude clamp | clamp to [-90, 90] | `clamp_lat` |
| Grid snap | round to 0.25° cell | `snap_to_grid` |
| Spatial key | `geo_key = "<grid_lat>:<grid_lon>"` | `geo_key` |

Code: [transformation/geospatial/spatial_transform.py](../../transformation/geospatial/spatial_transform.py)

## Spatial Normalization

A 0.25° grid (~27 km at the equator) keeps marts compact while preserving useful resolution. Spatial observations receive deterministic grid keys for aggregation and AOI attribution.

## Geospatial Joins (conceptual)

EO observations join on AOI and grid keys for the offline/laptop path. At cluster scale, true polygon/point joins can use Spark + Apache Sedona without changing the platform's region and AOI contracts.

## Cross References

- [transformation/geospatial/spatial-transformation.md](../../transformation/geospatial/spatial-transformation.md) · [data-modeling/07-geospatial-model.md](../data-modeling/07-geospatial-model.md) · [09-aggregation.md](09-aggregation.md)
