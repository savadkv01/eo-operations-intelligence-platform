# ============================================================================
# Ingestion layer — one-command developer workflow
# Usage: make <target>   (requires a Python 3.11+ virtual environment)
# ============================================================================
PY ?= python

.PHONY: help install test topics produce replay consume validate

help:
	@echo "install  - install ingestion dependencies"
	@echo "test     - run offline unit tests (no infra)"
	@echo "topics   - create Kafka topics (needs infra up)"
	@echo "produce  - fetch live FIRMS detections and publish them (needs infra up)"
	@echo "replay   - replay recent FIRMS Bronze detections (needs infra up)"
	@echo "consume  - run raw Bronze writer consumer (needs infra up)"
	@echo "validate - run validation consumer -> cleaned/DLQ (needs infra up)"

install:
	$(PY) -m pip install -r requirements.txt

test:
	$(PY) -m pytest

topics:
	$(PY) -m ingestion.scripts.create_topics

produce:
	$(PY) -m ingestion.streaming.producers.api_bridge_producer --source firms --mode live

replay:
	$(PY) -m ingestion.streaming.producers.api_bridge_producer --source firms --mode replay

consume:
	$(PY) -m ingestion.streaming.consumers.raw_ingest_consumer

validate:
	$(PY) -m ingestion.streaming.consumers.validation_consumer
