import joblib
import pandas as pd
from sklearn.dummy import DummyClassifier

from ml.registry.local_registry import register_local_model


def test_local_registry_hashes_model(tmp_path):
    model = DummyClassifier(strategy="most_frequent")
    model.fit(pd.DataFrame({"x": [0, 1]}), [0, 1])
    joblib.dump(model, tmp_path / "model.joblib")

    record = register_local_model(
        tmp_path,
        name="test-model",
        version="1",
        stage="Staging",
        metrics={"f1": 0.7},
        manifest={"data_hash": "abc"},
    )
    assert len(record["model_sha256"]) == 64
    assert (tmp_path / "registry.json").exists()
