# 05 MVP Definition

## Executive Summary

The recommended Minimum Viable Product is an Earth Observation Operations Intelligence MVP focused on high-impact public-safety and maritime monitoring workflows. The MVP should prove that a single platform can ingest and organize mission-adjacent data, generate operational alerts, support analyst investigation, and expose measurable business outcomes without depending on proprietary spacecraft telemetry or high-cost infrastructure.

## Analysis Regions

The platform's regional model is part of the operating scope, not a separate use case.
The current region definitions and AOI membership are maintained in the
[data inventory](../../DATA-INVENTORY.md).

| Region | Business role | Scope status |
| --- | --- | --- |
| `UAE-GULF` | Primary programme region and upwind dust corridors | Active |
| `INDIA` | Regional tier with urban, agricultural, and dust AOIs | Active regional tier |
| `US-LEGACY` | Historical reference AOI | Legacy only; not an active ingestion target |

## Recommended Business Scope

### In-Scope MVP Use Cases

| Use Case | Why It Was Selected |
| --- | --- |
| Wildfire detection and progression monitoring | Clear public value, abundant open data, strong alerting narrative, and high interview value |
| Flood monitoring and impact assessment | Strong disaster-response use case with visible before and after outcomes |
| Illegal fishing detection | Preserves maritime and defense-adjacent relevance with open AIS and satellite data |
| Disaster damage assessment prioritization | Demonstrates post-event intelligence and prioritization workflows |
| Earth observation change detection | Serves as a reusable analytical foundation for multiple business cases |
| Image metadata quality and catalog management | Demonstrates that platform value depends on discoverability and trust, not only models |

### Supporting Expansion Candidates

| Use Case | Why Deferred Beyond Initial MVP |
| --- | --- |
| Drought and crop stress analytics | Strong candidate, but better added after core EO data and alerting workflows are stable |
| Maritime vessel anomaly detection | Good extension once illegal fishing logic and maritime data fusion are established |
| Climate emissions and methane monitoring | Valuable but more specialized and harder to validate cleanly in an initial release |

> **Climate extension (separate from the initial MVP):** The *drought/crop stress* and *climate emissions/methane* themes crosswalk to the climate-change, dust-storm, and air-quality use cases documented in [04-use-case-ranking.md](./04-use-case-ranking.md). The extension uses OpenAQ, Sentinel-5P/TROPOMI, MODIS/VIIRS AOD, and indicators derived from existing data; CAMS/ERA5 raw NetCDF and geostationary imagery remain deferred. The regional tiering applies across this extension and does **not** change the frozen MVP use-case selection. See [06-roadmap.md](./06-roadmap.md).

## Excluded Use Cases and Rationale

| Excluded Category | Why Excluded from MVP |
| --- | --- |
| Spacecraft telemetry and health analytics | Public data realism is weak and business validation would rely heavily on synthetic assumptions |
| Launch operations analytics | Rare events, sparse open data, and difficult demonstration quality |
| Collision avoidance and orbital maneuver optimization | Strong strategic value but too safety-critical and data-constrained for a first capstone release |
| Human spaceflight monitoring | Highly sensitive domain with limited public datasets |
| Satcom SLA assurance | Commercially valuable but often requires proprietary customer and network data |

## Scope Boundary

Spacecraft telemetry, orbital operations, launch analytics, and space-weather
simulation are not retained as post-MVP work in this repository. Related use-case
analysis was transferred to a separate SSA project; see the disposition table in
[03-use-case-analysis.md](./03-use-case-analysis.md).

## Business Goals

1. Reduce time to detect and prioritize high-impact Earth observation events.
2. Improve analyst productivity by reducing manual scene review and search effort.
3. Demonstrate a credible data-to-decision workflow that connects Earth-observation data with public-sector and commercial outcomes.
4. Provide an extensible business scope for additional Earth-observation and environmental monitoring use cases.

## Primary Users

| User Group | Primary Need |
| --- | --- |
| EO analysts | Rapid event detection, scene triage, and evidence review |
| Emergency management teams | Timely alerting and impact prioritization |
| Maritime intelligence analysts | Suspicious vessel detection and investigation support |
| Data stewards | Metadata completeness, searchability, and quality assurance |
| Program leadership | KPI visibility, scope control, and measurable business outcomes |

## Primary Features

1. Event-oriented monitoring for wildfire, flood, and maritime risk.
2. Analytical prioritization of alerts, affected zones, or suspicious vessels.
3. Searchable catalog and quality view for Earth-observation imagery and metadata.
4. Common KPI layer for detection speed, accuracy, and analyst productivity.
5. Decision-ready business reporting for public safety and mission-support stakeholders.

## Success Criteria

| Dimension | Success Criterion |
| --- | --- |
| Business relevance | The MVP clearly supports at least three real decision workflows for public safety or maritime monitoring |
| Scope realism | The solution can be demonstrated with open datasets and laptop-scale resources |
| Portfolio breadth | The scope credibly represents data engineering, analytics, AI, and business reporting |
| Operational value | Alert latency, triage quality, and search efficiency show measurable improvement potential |
| Interview strength | The MVP supports clear discussion of trade-offs, scope selection, and phased roadmap decisions |

## Expected Deliverables

| Deliverable | Business Purpose |
| --- | --- |
| Use-case portfolio and ranking | Justifies why the selected scope is the right first investment |
| Stakeholder map | Aligns the platform to real operating users |
| KPI framework | Defines how success will be measured |
| Risk register | Documents business and governance risks early |
| MVP scope definition | Prevents uncontrolled expansion into low-feasibility areas |
| Roadmap | Shows how the platform evolves beyond the first release |

## Recommendation

The MVP should be positioned as an Earth Observation Operations Intelligence platform for disaster and maritime monitoring. This recommendation best satisfies the project constraints and provides measurable operational value with open data.

## Cross References

- Ranking evidence is documented in [04-use-case-ranking.md](./04-use-case-ranking.md).
- User and stakeholder definitions are documented in [07-stakeholders.md](./07-stakeholders.md).
- The roadmap for post-MVP expansion is documented in [06-roadmap.md](./06-roadmap.md).
