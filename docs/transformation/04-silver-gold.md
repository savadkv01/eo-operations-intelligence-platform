# 04 - Silver → Gold Transformation Design

> **Phase 9 - Data Transformation** · Document 04 of 19

## Purpose

Gold is curated, business-ready analytics: aggregates, KPIs, and dashboard-shaped wide tables built from Silver. Gold avoids runtime joins and is the contract for BI, APIs, and RAG. Aligns with [docs/data-modeling/04-gold-layer.md](../data-modeling/04-gold-layer.md).

## Flow

```mermaid
flowchart LR
    SV["Silver tables"] --> STG["dbt staging (thin cast/rename)"]
    STG --> AGG["aggregate per grain"]
    AGG --> KPI["KPI computation"]
    KPI --> GD["Gold marts (table)"]
    GD --> T["dbt tests (grain, ranges)"]
```

## Active Gold Datasets

Gold facts, dimensions, and KPI tables are documented in the
[active data-modeling inventory](../data-modeling/04-gold-layer.md). Satellite
health, launch, and space-weather marts were transferred to the separate SSA
project; their historical ADR remains unchanged.

## KPI Consistency

The pure-Python Gold functions and the dbt SQL implement the **same KPI definitions** so dashboards and ad-hoc Python agree. dbt tests enforce grain uniqueness and value ranges.

## Cross References

- [transformation/batch/silver-to-gold.md](../../transformation/batch/silver-to-gold.md) · [09-aggregation.md](09-aggregation.md) · [data-modeling/05-star-schemas.md](../data-modeling/05-star-schemas.md)
