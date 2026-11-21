"""Feature governance: catalog, lineage and versioning for feature views.

The catalog (``climate_catalog.yaml``) is the reviewed, human-readable contract
for every Phase 13b feature: owner, licence, lineage from source API to Feast
table, unit, derivation and change history. ``feature_store/tests`` asserts it
covers every field of every governed Feast view, so a feature cannot ship
undocumented.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

#: Definition version of the Phase 13b climate/EO-context feature views.
#: Bump on any change to a governed view's schema, semantics or event time.
CLIMATE_FEATURE_VERSION = "2"

CATALOG_PATH = Path(__file__).with_name("climate_catalog.yaml")


@lru_cache(maxsize=1)
def load_climate_catalog() -> dict[str, Any]:
    catalog = yaml.safe_load(CATALOG_PATH.read_text(encoding="utf-8"))
    if str(catalog.get("version")) != CLIMATE_FEATURE_VERSION:
        raise ValueError(
            f"Catalog version {catalog.get('version')!r} does not match feature "
            f"version {CLIMATE_FEATURE_VERSION!r}."
        )
    return catalog
