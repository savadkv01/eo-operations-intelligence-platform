"""Earth-observation ingestion package.

A modular, open-source ingestion implementation for Earth-observation and
related environmental datasets. Components:

- ``config``      — environment-driven settings
- ``common``      — Bronze envelope, HTTP/Kafka/MinIO IO, schema registry
- ``api``         — pull connectors for NASA and other EO data providers
- ``streaming``   — Kafka producers and consumers
- ``quality``     — ingestion-time validation and quarantine
- ``batch``       — Airflow DAGs for scheduled batch ingestion
"""

__version__ = "0.1.0"
