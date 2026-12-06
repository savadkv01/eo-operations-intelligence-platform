# 11 - Time-Series Processing Design

> **Phase 9 - Data Transformation** · Document 11 of 19

## Purpose

The former telemetry and orbital time-series model was transferred to the separate SSA project. The active event-time path is the FIRMS stream, which groups detections into AOI-keyed one-hour aggregates; it does not interpolate missing detections.

## Time-Window Alignment

FIRMS event timestamps are interpreted in UTC and grouped into fixed one-hour windows by AOI.

Code: [transformation/timeseries/time_series.py](../../transformation/timeseries/time_series.py)

## Cross References

- [05-streaming-processing.md](05-streaming-processing.md) · [07-cleaning-framework.md](07-cleaning-framework.md)
