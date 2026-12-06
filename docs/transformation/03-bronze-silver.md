# 03 - Bronze → Silver Transformation Design

> **Phase 9 - Data Transformation** · Document 03 of 19

## Purpose

Silver is the first layer where data is **guaranteed clean**: typed, range-checked, timestamp-normalized, geospatially normalized, deduplicated, and conformed to the Phase 6 contract ([docs/data-modeling/03-silver-layer.md](../data-modeling/03-silver-layer.md)). Bronze stays raw and immutable.

## Transformation Flow

```mermaid
flowchart LR
    BZ["Bronze envelope"] --> UW["unwrap payload + provenance"]
    UW --> RF["require keys"]
    RF --> TS["normalize timestamp (UTC ISO-8601)"]
    TS --> RC["range checks"]
    RC --> GN["geo normalize (WGS84 + grid key)"]
    GN --> ST["structure / flatten"]
    ST --> DD["deduplicate (latest by event_ts)"]
    DD --> SV["Silver"]
    RF -. fail .-> Q["Quarantine"]
    RC -. fail .-> Q
    TS -. fail .-> Q
```

## Standard Silver Processing Steps

Satellite telemetry, orbit, and space-weather transformation rules were
transferred to the separate SSA project; the active Silver entities are listed
in [the data-modeling contract](../data-modeling/03-silver-layer.md).

| Step | Rule | Code |
| --- | --- | --- |
| Data cleaning | coerce types, correct units/casing | [cleaning_rules.py](../../transformation/cleaning/cleaning_rules.py) |
| Deduplication | window by natural key, keep latest `event_ts` | `deduplicate()` |
| Timestamp normalization | parse → UTC ISO-8601; reject unparseable | `normalize_timestamp()` |
| Geospatial normalization | clamp lat, wrap lon, snap to 0.25° grid, add `geo_key` | `normalize_position()` |

## Quarantine

Rejected records are written to the quarantine dataset with `_entity`, `_reasons`, and the original `payload` for reconciliation (see [12-data-quality.md](12-data-quality.md), [15-error-handling.md](15-error-handling.md)).

## Cross References

- [transformation/batch/bronze-to-silver.md](../../transformation/batch/bronze-to-silver.md) · [07-cleaning-framework.md](07-cleaning-framework.md) · [10-geospatial.md](10-geospatial.md)
