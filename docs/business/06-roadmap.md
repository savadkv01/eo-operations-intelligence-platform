# 06 Roadmap

## Executive Summary

This roadmap defines how the Earth-observation business scope evolves from a focused MVP into broader environmental and maritime intelligence. The sequence emphasizes business maturity first: prove decision value in Earth observation operations, then expand into reusable intelligence services and knowledge-centric workflows.

## Roadmap Principles

1. Start with use cases that have visible outcomes and accessible data.
2. Expand only after each version establishes credible business value.
3. Keep the roadmap aligned to the active EO and environmental scope; SSA operations are transferred to a separate project.

## Regional Model

| Region | Roadmap role |
| --- | --- |
| `UAE-GULF` | Primary programme region; includes the UAE AOIs and upwind dust corridors |
| `INDIA` | Active regional tier for urban air quality, agriculture, and dust monitoring |
| `US-LEGACY` | Historical reference only; not an active regional expansion target |

AOI membership and source details are maintained in the [data inventory](../../DATA-INVENTORY.md).

## Version 1.0

| Dimension | Scope |
| --- | --- |
| Business Features | Wildfire monitoring, flood monitoring, illegal fishing detection, disaster impact prioritization, EO change detection, image metadata quality |
| Technical Features | Common data foundation for event monitoring, searchable metadata catalog, standard operational reporting |
| AI Features | Event detection, prioritization, alert scoring, scene triage support |
| Expected Complexity | Moderate and realistic for an MVP on constrained hardware |

## Version 2.0

| Dimension | Scope |
| --- | --- |
| Business Features | Add drought and crop stress analytics and climate, dust, and air-quality monitoring |
| Technical Features | Broader dataset harmonization, reusable business-domain templates, improved cross-use-case reporting |
| AI Features | Spatiotemporal forecasting, multi-label classification, cross-event pattern discovery |
| Expected Complexity | Moderate to high due to broader data variety and evaluation needs |

## Version 3.0

| Dimension | Scope |
| --- | --- |
| Business Features | Expand into maritime vessel anomaly monitoring and climate emissions intelligence |
| Technical Features | Multi-domain data fusion, entity-centric analysis views, stronger evidence traceability |
| AI Features | Vessel behavior modeling, anomaly scoring, emissions hotspot detection, richer summarization |
| Expected Complexity | High because the platform starts serving multiple operational personas |

## Version 4.0 — Transferred to the SSA project

| Dimension | Scope |
| --- | --- |
| Business Features | Space-weather support and mission-planning intelligence |
| Technical Features | Cross-domain event correlation, scenario analysis, portfolio-level KPI management |
| AI Features | Forecast-driven prioritization, optimization support, knowledge retrieval for mission context |
| Disposition | Transferred to the separate SSA project; not an EO-platform roadmap commitment |

## Version 5.0 — Transferred to the SSA project

| Dimension | Scope |
| --- | --- |
| Business Features | Telemetry-driven operations, health scoring, and advanced mission support |
| Technical Features | Multi-layer decision support, broader governance, mission-history intelligence |
| AI Features | Time-series anomaly detection, predictive maintenance, RAG-enhanced operational copilots |
| Disposition | Transferred to the separate SSA project; not an EO-platform roadmap commitment |

## Concrete Expansion Initiative — Climate, Dust & Air-Quality

The Version 2.0–3.0 environmental themes (drought/crop stress, EO change detection, and climate emissions intelligence) crosswalk to three extension use cases: **UC-C1 climate-change monitoring**, **UC-C2 dust-storm monitoring**, and **UC-C3 air-quality monitoring**. The crosswalk to the original portfolio is in [04-use-case-ranking.md](./04-use-case-ranking.md). The initiative reuses existing platform patterns with no architectural change and is scoped to tabular/statistical-API sources only.

| Included (Strategy A) | Deferred |
| --- | --- |
| OpenAQ, Sentinel-5P/TROPOMI (via Sentinel Hub Statistical API), MODIS/VIIRS AOD; indicators derived from already-ingested LST/NDVI/SST/forest data | CAMS & ERA5 raw NetCDF (need blob-landing); geostationary SEVIRI/Himawari (exceeds 16 GB budget) |

Delivery: extension prompt phases `05b`–`12b` then `13b`–`16b` in [.github/prompts/](../../.github/prompts/). The dataset-level roadmap is in [../domain-research/09-roadmap-expansion.md](../domain-research/09-roadmap-expansion.md).

## Roadmap Trade-Offs

| Option | Why It Was Not Chosen as the Starting Point |
| --- | --- |
| Start directly with spacecraft telemetry | High prestige but low feasibility with public data; this work now belongs to the separate SSA project |
| Start with launch analytics | Sparse data and weak repeatability for a strong portfolio demo |
| Start with satcom optimization | Valuable but harder to demonstrate credibly without proprietary service data |

## Key Recommendation

Roadmap progress should be judged by business expansion, stakeholder adoption, and evidence quality rather than by the number of algorithms or tools added. The EO platform should grow from a reliable event-monitoring base into broader environmental and maritime decision support. Versions 4.0 and 5.0 are outside this repository's scope.

## Cross References

- The MVP baseline is defined in [05-mvp-definition.md](./05-mvp-definition.md).
- Ranked use cases are listed in [04-use-case-ranking.md](./04-use-case-ranking.md).
- The regional AOI definitions are maintained in the [data inventory](../../DATA-INVENTORY.md).
