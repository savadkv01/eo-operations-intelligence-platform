from datetime import date

import pytest

from ml.pipelines.climate_train import main


def test_dust_training_is_blocked_by_independent_label_gate():
    with pytest.raises(ValueError, match="independent dust labels"):
        main([
            "--config",
            "ml/config/climate-dust.yaml",
        ])


def test_aod_pm_config_remains_data_blocked_when_input_is_missing():
    with pytest.raises(FileNotFoundError, match="not configured or unavailable"):
        main([
            "--config",
            "ml/config/climate-aod-pm.yaml",
        ])
