# 03 Derived Climate Indicators

> Conceptual source-to-indicator mapping; availability and implementation must
> be checked against the [remediation plan](../17-data-gap-remediation-implementation-plan.md)
> and [validation report](../../validation/2026-12-06-pre-ml-readiness.md).

## Executive Summary

The table gives conceptual formulas, not proof of an operational product.
LST/SST ingestion and independent, versioned climatologies remain pending.
Landsat ingestion currently retrieves scene metadata, not thermal pixels.

## Source → Indicator Mapping

| Indicator | Candidate Source(s) | Conceptual Formula | Cadence | Additional Thermal Integration? |
| --- | --- | --- | --- | --- |
| NDVI | Sentinel-2 (B8, B4), MODIS surface reflectance | `(NIR − Red) / (NIR + Red)` | S2 ~5-day / MODIS 16-day | No |
| EVI | Sentinel-2 (B8, B4, B2) | `2.5 · (NIR − Red) / (NIR + 6·Red − 7.5·Blue + 1)` | ~5–16 day | No |
| Land Surface Temperature (LST) | MODIS LST product | Retrieved LST (K) → °C | Daily | Yes |
| LST anomaly | LST + fixed climatology | `LST(t) − mean(LST over baseline period, same DOY window)` | Matches LST | Yes |
| Sea Surface Temperature (SST) | NOAA OISST | Retrieved SST (°C) per AOI | Daily | Yes |
| SST anomaly | SST + fixed OISST climatology | `SST(t) − climatological_mean(SST, same DOY)` | Daily | Yes |
| NDWI / water availability | Sentinel-2 (B3, B8) | `(Green − NIR) / (Green + NIR)` | ~5–16 day | No |
| Deforestation / tree-cover loss | Global Forest Watch | Annual tree-cover-loss area within AOI | Annual | No |
| Desertification proxy | Derived NDVI trend + LST | Negative NDVI slope over years **and** rising LST → desertification flag | Seasonal/annual | No |
| Snow-cover proxy | MODIS NDSI / Sentinel-2 (B3, B11) | `NDSI = (Green − SWIR)/(Green + SWIR)`; threshold → snow mask | ~daily/16-day | No |

## Indicator Notes

- **Anomalies over absolutes.** LST/SST anomalies require independent fixed,
  versioned climatologies and point-in-time controls; the necessary historical
  observations and operational baseline are not yet established.
- **Desertification is a composite.** No single band gives it — it is inferred from a **multi-year NDVI decline co-located with LST increase** inside desert-margin AOIs (`AOI-DESERT`). Treat as a proxy/flag, not a measurement.
- **Cloud masking is a prerequisite.** Optical indicators (NDVI/EVI/NDWI/NDSI) must drop cloud-contaminated pixels before AOI aggregation (see [`04-climate-data-quality.md`](./04-climate-data-quality.md)).
- **AOI aggregation.** Each indicator is aggregated to `aoi_id` (mean/percentiles) so it shares the join grain of TROPOMI/AOD atmospheric stats.

## Climate-Change Indicator Coverage

| Climate Dimension | Indicator(s) | Source Family |
| --- | --- | --- |
| Vegetation health | NDVI, EVI | Sentinel-2, MODIS |
| Urban heat / warming | LST, LST anomaly | MODIS, Landsat thermal |
| Ocean warming | SST, SST anomaly | NOAA OISST |
| Water availability | NDWI | Sentinel-2 |
| Land degradation | Desertification proxy | Derived (NDVI trend + LST) |
| Forest / carbon | Tree-cover loss | Global Forest Watch |
| Cryosphere (marginal for UAE) | Snow-cover proxy | MODIS/Sentinel-2 |

## Cross References

- Inventory (derived class S-104): [`01-climate-dataset-inventory.md`](./01-climate-dataset-inventory.md)
- Quality (cloud masking, QA flags): [`04-climate-data-quality.md`](./04-climate-data-quality.md)
- Use cases (climate monitoring): [`05-climate-use-case-mapping.md`](./05-climate-use-case-mapping.md)
- Phase 5 derived-source precedent: [`../06-transformation-complexity.md`](../06-transformation-complexity.md)
