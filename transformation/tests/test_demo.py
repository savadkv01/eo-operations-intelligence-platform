from __future__ import annotations

from pathlib import Path

from transformation.scripts import run_local_demo


def test_demo_runs_offline_end_to_end(monkeypatch):
    outputs = {}
    monkeypatch.setattr(run_local_demo, "OUTPUT_DIR", Path(__file__).parent)
    monkeypatch.setattr(run_local_demo, "write_ndjson", lambda path, rows: outputs.update({path.name: rows}))
    monkeypatch.setattr(run_local_demo, "write_json", lambda path, rows: outputs.update({path.name: rows}))
    summary = run_local_demo.run(records=40)
    assert summary["silver"]["fire"] == 40
    assert sum(row["detections"] for row in outputs["gold_eo_daily.json"]) == 40
    assert summary["quarantined"] == 0
    assert summary["checkpoint_passed"] is True
