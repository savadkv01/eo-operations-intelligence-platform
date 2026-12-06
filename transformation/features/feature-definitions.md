# Feature Definitions

| Indicator | Definition | Source |
| --- | --- | --- |
| Seasonal anomaly | Observation minus same-day-of-year baseline | LST or SST |
| Linear trend | Ordinary-least-squares slope of ordered observations | NDVI |
| Velocity of change | Difference between the latest two observations | AOD or NDVI |
| Desertification proxy | Composite of declining vegetation and positive temperature anomaly | NDVI and LST |

See [`climate_indicators.py`](../timeseries/climate_indicators.py) for null and
boundary handling.
