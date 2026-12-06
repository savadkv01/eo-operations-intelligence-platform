# Phase 5 - Earth Observation Source Data Analysis

Deep technical analysis of candidate data sources for the Earth Observation Operations Intelligence platform. This phase covers data structure, behavior, limitations, and usability — not ingestion or architecture design.

## Documents

| # | Document | Purpose |
| --- | --- | --- |
| 01 | [Dataset Inventory](./01-dataset-inventory.md) | 45 datasets across 8 categories |
| 02 | [Dataset Profiling](./02-dataset-profiling.md) | Deep per-dataset profiles |
| 03 | [Structure Analysis](./03-data-structure-analysis.md) | Archetypes and schema patterns |
| 04 | [Quality Assessment](./04-data-quality-assessment.md) | Quality risks per category |
| 05 | [Use-Case Mapping](./05-use-case-mapping.md) | Datasets to Phase 1 problems |
| 06 | [Transformation Complexity](./06-transformation-complexity.md) | Low/Med/High effort |
| 07 | [Data Relationships](./07-data-relationships.md) | Relationship graph |
| 08 | [Freshness Strategy](./08-freshness-strategy.md) | Real-time to static tiers |
| 09 | [Data Risks](./09-data-risks.md) | Constraints and mitigations |
| 10 | [Data Prioritization](./10-data-prioritization.md) | Tier 1/2/3 |
| 11 | [MVP Datasets](./11-mvp-datasets.md) | Minimum set for Phase 6 |
| 12 | [Future Expansion](./12-future-expansion.md) | Ecosystem evolution |
| 13 | [Glossary](./13-glossary.md) | Terms |
| 14 | [References & Access Prerequisites](./14-references.md) | Access points + auth requirements |
| 15 | [Data Analysis Readiness Implementation Plan](./15-data-analysis-readiness-implementation-plan.md) | Prioritized work packages to make populated data analytically trustworthy |
| 16 | [Live Readiness and Fire Contract](./16-live-readiness-and-fire-contract.md) | WP0 snapshot operation and WP1/WP6 fire mapping, coverage, and release evidence |
| 17 | [Pre-ML Data Gap Remediation Implementation Plan](./17-data-gap-remediation-implementation-plan.md) | Live-verified gaps and file-level work packages (DG-0–DG-6) for run lineage, AOD freshness, OpenAQ/PM pairs, independent dust labels, EVI, LST/SST, and Phase 14b go/no-go gates |
| — | [Source Field Guides](./source-guides/README.md) | Per-source provenance, collection method, access, raw vs stored format, field dictionaries, how to read, known issues (start here if new to geospatial/space data) |

The [generated live snapshot](./live-readiness-snapshot.json) records observed
state separately from the historical Phase 5 catalog.

## Extensions

| Phase | Extension | Purpose |
| --- | --- | --- |
| 5b | [Climate / Dust / Air-Quality](./climate/README.md) | Atmospheric column: OpenAQ, TROPOMI, MODIS/VIIRS AOD, derived indicators |

## Scope Note

The original Phase 5 analysis is documentation only. The explicitly authorized
readiness remediation is tracked separately in documents 15-17; it does not
advance to climate feature materialization or model training. Sources and
bounded verification remain feasible on a 16 GB RAM laptop.

SSA source candidates are retained as historical analysis, not active EO scope.
Inventory entries 14, 20, and 44 are explicitly marked as transferred; the
SWPC, CelesTrak, and simulation source guides were moved to the separate SSA
project.
