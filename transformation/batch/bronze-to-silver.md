# Design — Bronze → Silver (batch)

> Code: [bronze_to_silver.py](bronze_to_silver.py) · Spec: [docs/transformation/03-bronze-silver.md](../../docs/transformation/03-bronze-silver.md)

## Contract

Input: unwrapped Bronze records (source payload + provenance columns). Output: `SilverResult(rows, quarantine)` per entity.

| Entity | Function | Dedup key | Required keys |
| --- | --- | --- | --- |
| Fire | `silver_fire` | `fire_key` | latitude, longitude, acquisition time |
| Vessel | `silver_vessel` | `vessel_key` | vessel identity |
| Scene | `silver_scene` | `scene_key` | scene identity |
| Spectral index | `silver_index` | `index_key` | index identity and date |

## Pipeline (per record)

1. `require_fields` → reject `null:*`
2. `normalize_timestamp` → UTC ISO-8601 (reject unparseable)
3. range checks where applicable → reject out-of-range
4. normalize geographic coordinates where applicable
5. conform source fields and `deduplicate` by entity key

Rejected rows → quarantine with `_entity`, `_reasons`, original `payload`.

## Spark entrypoint

`run_spark(entity)` reuses the same cleaners as the offline path. It reads
`s3a://bronze/...` and writes `s3a://silver/...` Parquet. Requires infrastructure.
