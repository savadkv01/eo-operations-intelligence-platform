from datetime import datetime, timedelta, timezone
import os
import sys
from pathlib import Path
from uuid import uuid4

import pandas as pd
import pytest

from feature_store.database import configure_registry_url, connect, initialize_source_tables

REPO_PATH = Path(
    os.environ.get(
        "FEAST_REPO_PATH",
        str(Path(__file__).parents[1] / "feature_repo"),
    )
)
if str(REPO_PATH) not in sys.path:
    sys.path.insert(0, str(REPO_PATH))

from entities import ENTITIES  # noqa: E402
from feature_views import FEATURE_SERVICES, FEATURE_VIEWS, scene_catalog_metadata  # noqa: E402
from feast import FeatureStore  # noqa: E402


def test_postgres_offline_point_in_time_and_online_materialization():
    required_settings = (
        "POSTGRES_HOST",
        "POSTGRES_DB",
        "POSTGRES_USER",
        "POSTGRES_PASSWORD",
    )
    if not all(os.environ.get(setting) for setting in required_settings):
        pytest.skip("Configured PostgreSQL is required for Feast integration tests.")

    configure_registry_url()
    initialize_source_tables()
    store = FeatureStore(repo_path=str(REPO_PATH))
    store.apply([*ENTITIES, *FEATURE_VIEWS, *FEATURE_SERVICES])

    key = f"TEST-SCENE-{uuid4().hex[:12]}"
    first = datetime(2026, 6, 1, tzinfo=timezone.utc)
    second = datetime(2026, 6, 2, tzinfo=timezone.utc)
    rows = [
        (
            key,
            first,
            first + timedelta(hours=1),
            "2026-06-01",
            12.5,
            0.95,
            True,
            "synthetic_test",
            "restricted",
            "feature_store/tests/test_feast_integration.py",
        ),
        (
            key,
            second,
            second + timedelta(hours=1),
            "2026-06-02",
            35.4,
            0.9,
            True,
            "synthetic_test",
            "restricted",
            "feature_store/tests/test_feast_integration.py",
        ),
    ]
    with connect() as connection:
        with connection.cursor() as cursor:
            cursor.executemany(
                """
            INSERT INTO feast.source_scene_catalog (
                scene_key, event_timestamp, created_timestamp, feature_date,
                cloud_cover, completeness_score, is_searchable, data_nature,
                readiness_status, source_reference
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (scene_key, event_timestamp) DO UPDATE SET
                created_timestamp = EXCLUDED.created_timestamp,
                feature_date = EXCLUDED.feature_date,
                cloud_cover = EXCLUDED.cloud_cover,
                completeness_score = EXCLUDED.completeness_score,
                is_searchable = EXCLUDED.is_searchable,
                data_nature = EXCLUDED.data_nature,
                readiness_status = EXCLUDED.readiness_status,
                source_reference = EXCLUDED.source_reference
                """,
                rows,
            )

    try:
        store.materialize(
            start_date=first,
            end_date=second + timedelta(days=1),
            feature_views=[scene_catalog_metadata.name],
        )
        entity_frame = pd.DataFrame(
            [
                {
                    "scene_key": key,
                    "event_timestamp": first + timedelta(hours=12),
                    "label": 0,
                },
                {
                    "scene_key": key,
                    "event_timestamp": second + timedelta(hours=12),
                    "label": 1,
                },
            ]
        )
        historical = store.get_historical_features(
            entity_df=entity_frame,
            features=["scene_catalog_metadata:cloud_cover"],
        ).to_df()
        cloud_cover_column = next(
            column for column in historical.columns if column.endswith("cloud_cover")
        )
        assert historical[cloud_cover_column].tolist() == [12.5, 35.4]

        online = store.get_online_features(
            features=["scene_catalog_metadata:cloud_cover"],
            entity_rows=[{"scene_key": key}],
        ).to_dict()
        health_key = next(
            name for name in online if name.endswith("cloud_cover")
        )
        assert online[health_key] == pytest.approx([35.4], abs=1e-6)
    finally:
        with connect() as connection:
            connection.execute(
                """
                DELETE FROM feast.source_scene_catalog
                WHERE scene_key = %s AND source_reference = %s
                """,
                (key, "feature_store/tests/test_feast_integration.py"),
            )
            connection.execute(
                """
                DELETE FROM feast.space_mission_features_scene_catalog_metadata
                WHERE POSITION(convert_to('TEST-SCENE-', 'UTF8') IN entity_key) > 0
                """
            )
