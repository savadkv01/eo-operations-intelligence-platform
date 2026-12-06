# Design — Silver → Gold (batch)

The [EO](silver_to_gold.py) and [climate](climate_silver_to_gold.py) rules
produce the lakehouse marts through [gold_lakehouse.py](gold_lakehouse.py).
The [climate dbt models](../dbt/models/climate/) provide a separate SQL
demonstrator.

| Domain | Example mart | Grain |
| --- | --- | --- |
| Earth observation | `kpi_eo_daily` | grid cell / day |
| Wildfire | `kpi_wildfire_aoi_daily` | AOI / day |
| Maritime | `fact_maritime_activity_daily` | AOI / day |
| Air quality | `fact_air_quality_daily` | AOI / day |
| Climate | `fact_climate_indicator_daily` | AOI / day |

The Python lakehouse writer is retained for EO spatial attribution; dbt's
climate models remain independent of the removed simulation models.
