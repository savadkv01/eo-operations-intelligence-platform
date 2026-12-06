# 10 - Data Relationships

> **Phase 6 - Data Modeling** · Document 10 of 18

## Core Relationships

Satellite operations, telemetry, launch, and space-weather relationships were
transferred to the separate SSA project and are not active EO model entities.

| Relationship | Cardinality |
| --- | --- |
| Fire detection ↔ AOI / geographic reference | many-to-many |
| Fire detection ↔ Observation date | many-to-one |
| Vessel ↔ AOI (geo) | many-to-many |
| Vessel activity ↔ Observation date | many-to-one |
| Scene ↔ AOI (geo) | many-to-one |
| Scene ↔ Provider | many-to-one |

## ER Diagram

```mermaid
erDiagram
    fact_fire_detection }o--o{ dim_geo : observes
    fact_fire_detection }o--|| dim_date : observed_on
    dim_vessel ||--o{ fact_vessel_activity : reports
    dim_geo ||--o{ fact_vessel_activity : locates
    fact_vessel_activity }o--|| dim_date : observed_on
    dim_provider ||--o{ fact_scene_catalog : supplies
    dim_geo ||--o{ fact_scene_catalog : frames
```

## Cross References

- [03-silver-layer.md](03-silver-layer.md) · [05-star-schemas.md](05-star-schemas.md)
