from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def register_local_model(
    model_directory: str | Path,
    *,
    name: str,
    version: str,
    stage: str,
    metrics: dict[str, Any],
    manifest: dict[str, Any],
) -> dict[str, Any]:
    directory = Path(model_directory)
    directory.mkdir(parents=True, exist_ok=True)
    model_file = directory / "model.joblib"
    digest = hashlib.sha256(model_file.read_bytes()).hexdigest()
    record = {
        "name": name,
        "version": version,
        "stage": stage,
        "model_sha256": digest,
        "registered_at": datetime.now(timezone.utc).isoformat(),
        "metrics": metrics,
        "manifest": manifest,
    }
    registry_path = directory / "registry.json"
    registry_path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    return record
