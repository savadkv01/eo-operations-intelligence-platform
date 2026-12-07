# Phase 14b Climate ML

Two lightweight tabular use cases are supported:

1. **AOD to PM2.5/PM10 regression** using paired, approved surface observations.
2. **Independent 6–48 hour dust-event classification** using observed dust labels,
   never the Phase 11b product-rule `dust_flag` as a target.

Heatwave forecasting and CV remain deferred because the required LST thermal
baseline and controlled image workload are not yet release-ready.
