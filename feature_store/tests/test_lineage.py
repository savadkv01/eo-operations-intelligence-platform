from pathlib import Path
import os
from types import SimpleNamespace

import duckdb
import pytest
from jinja2 import Environment

from feature_store.materialize import gold_sync, runner


ROOT = Path(__file__).parents[2]


def _render_macro(name, macro, **context):
    source = (ROOT / "serving" / "dbt" / "macros" / name).read_text(encoding="utf-8")
    environment = Environment(extensions=["jinja2.ext.do"])
    return getattr(environment.from_string(source).make_module(context), macro)()


def _context(command, invocation, models, results, tests=()):
    return {
        "execute": True,
        "flags": SimpleNamespace(WHICH=command),
        "target": SimpleNamespace(database="memory", schema="main"),
        "adapter": SimpleNamespace(quote=lambda value: f'"{value}"'),
        "invocation_id": invocation,
        "project_name": "space_serving",
        "graph": SimpleNamespace(
            nodes={node.unique_id: node for node in [*models, *tests]}
        ),
        "results": results,
        "env_var": lambda key, default="": {"AIRFLOW_RUN_ID": "batch-1"}.get(key, default),
    }


def _model(name):
    return SimpleNamespace(
        unique_id=f"model.space_serving.{name}", resource_type="model",
        package_name="space_serving",
        config=SimpleNamespace(enabled=True, materialized="table"),
    )


def _invoke(database, context, *, finish=True):
    database.execute(_render_macro("start_build_lineage.sql", "start_build_lineage", **context))
    if finish:
        database.execute(_render_macro("write_build_manifest.sql", "write_build_manifest", **context))


def test_manifest_distinguishes_full_partial_failure_test_and_interruption():
    database = duckdb.connect(":memory:")
    models = [_model("one"), _model("two")]
    success = [SimpleNamespace(node=model, status="success") for model in models]
    _invoke(database, _context("run", "full", models, success))
    _invoke(database, _context("run", "partial", models, success[:1]))
    failed = [success[0], SimpleNamespace(node=models[1], status="error")]
    _invoke(database, _context("build", "failure", models, failed))
    test_node = SimpleNamespace(resource_type="test", unique_id="test.space_serving.example")
    _invoke(database, _context("test", "test", models, [SimpleNamespace(node=test_node, status="pass")]))
    _invoke(database, _context("build", "test-failure", models, success + [
        SimpleNamespace(node=test_node, status="fail")
    ]))
    _invoke(database, _context("run", "interrupted", models, success), finish=False)
    assert dict(database.execute(
        "SELECT invocation_id, status FROM main._build_lineage"
    ).fetchall()) == {
        "full": "complete", "partial": "incomplete", "failure": "incomplete",
        "test": "non_build", "test-failure": "incomplete", "interrupted": "started",
    }
    assert database.execute(
        "SELECT model_count, test_pass, test_error, git_sha, gold_snapshot_ts FROM main._build_manifest"
    ).fetchall() == [
        (2, 0, 0, None, None), (1, 0, 0, None, None),
        (1, 0, 0, None, None), (0, 1, 0, None, None),
        (2, 0, 1, None, None),
    ]


def test_full_model_build_without_selected_tests_is_incomplete():
    database = duckdb.connect(":memory:")
    model = _model("one")
    test_node = SimpleNamespace(
        unique_id="test.space_serving.example", resource_type="test",
        package_name="space_serving", config=SimpleNamespace(enabled=True),
    )
    model_result = SimpleNamespace(node=model, status="success")
    test_result = SimpleNamespace(node=test_node, status="pass")
    _invoke(database, _context("build", "excluded", [model], [model_result], [test_node]))
    _invoke(database, _context(
        "build", "included", [model], [model_result, test_result], [test_node]
    ))
    assert dict(database.execute(
        "SELECT invocation_id, status FROM main._build_lineage"
    ).fetchall()) == {"excluded": "incomplete", "included": "complete"}


@pytest.mark.parametrize(
    ("status", "manifest_run", "expected"),
    [("complete", "batch-1", "batch-1"), ("complete", "other", None),
     ("incomplete", "batch-1", None), ("started", "batch-1", None),
     ("non_build", "batch-1", None)],
)
def test_serving_manifest_is_only_an_unverified_candidate(monkeypatch, status, manifest_run, expected):
    database = duckdb.connect(":memory:")
    database.execute("CREATE SCHEMA serving")
    database.execute("CREATE TABLE main._build_manifest (run_id VARCHAR)")
    database.execute("INSERT INTO main._build_manifest VALUES (?)", [manifest_run])
    database.execute(
        "CREATE TABLE main._build_lineage (run_id VARCHAR, status VARCHAR, "
        "started_at TIMESTAMP, invocation_id VARCHAR)"
    )
    database.execute(
        "INSERT INTO main._build_lineage VALUES ('batch-1', ?, now(), 'id')", [status]
    )

    class Connection:
        def execute(self, *args):
            return database.execute(*args)

        def close(self):
            pass

    monkeypatch.setattr(duckdb, "connect", lambda *args, **kwargs: Connection())
    _, candidate, build_status = gold_sync._read_serving_tables(Path("unused"))
    assert (candidate, build_status) == (expected, status)
    assert gold_sync.GoldSyncResult("product", "no_data", 0, "").serving_run_id is None


def test_legacy_manifest_and_test_row_do_not_establish_a_build(monkeypatch):
    database = duckdb.connect(":memory:")
    database.execute("CREATE SCHEMA serving")
    database.execute("CREATE TABLE main._build_manifest (run_id VARCHAR)")
    database.execute("INSERT INTO main._build_manifest VALUES ('legacy-test')")

    class Connection:
        def execute(self, *args):
            return database.execute(*args)

        def close(self):
            pass

    monkeypatch.setattr(duckdb, "connect", lambda *args, **kwargs: Connection())
    _, candidate, status = gold_sync._read_serving_tables(Path("unused"))
    assert candidate is None and status is None


def test_tied_build_start_times_are_ambiguous(monkeypatch):
    database = duckdb.connect(":memory:")
    database.execute("CREATE SCHEMA serving")
    database.execute("CREATE TABLE main._build_manifest (run_id VARCHAR)")
    database.execute("INSERT INTO main._build_manifest VALUES ('batch-1')")
    database.execute(
        "CREATE TABLE main._build_lineage (run_id VARCHAR, status VARCHAR, "
        "started_at TIMESTAMP, invocation_id VARCHAR)"
    )
    database.execute(
        "INSERT INTO main._build_lineage VALUES "
        "('batch-1', 'complete', '2026-01-01', 'a'), "
        "('batch-1', 'started', '2026-01-01', 'b')"
    )

    class Connection:
        def execute(self, *args):
            return database.execute(*args)

        def close(self):
            pass

    monkeypatch.setattr(duckdb, "connect", lambda *args, **kwargs: Connection())
    _, candidate, status = gold_sync._read_serving_tables(Path("unused"))
    assert candidate is None and status == "ambiguous"


def test_materialization_audits_blocked_no_data_and_failure(monkeypatch):
    events = []
    monkeypatch.setattr(
        runner, "FEATURE_VIEWS",
        [SimpleNamespace(name="dust_aoi_daily"), SimpleNamespace(name="air_quality_aoi_daily")],
    )
    monkeypatch.delenv("FEATURE_STORE_ALLOW_RESTRICTED", raising=False)
    monkeypatch.setattr(
        runner, "_record_result",
        lambda result, **kwargs: events.append((result.status, kwargs.get("event_id"))) or result,
    )
    monkeypatch.setattr(runner, "_source_window", lambda *args, **kwargs: (0, None, None))
    results = runner.materialize_eligible(SimpleNamespace())
    assert [item.status for item in results] == ["blocked", "blocked"]
    assert [event[0] for event in events] == ["blocked", "blocked"]

    events.clear()
    monkeypatch.setenv("FEATURE_STORE_ALLOW_RESTRICTED", "true")
    monkeypatch.setattr(runner, "FEATURE_VIEWS", [SimpleNamespace(name="air_quality_aoi_daily")])
    assert runner.materialize_eligible(SimpleNamespace())[0].status == "no_data"
    assert [event[0] for event in events] == ["started", "no_data"]
    assert events[0][1] == events[1][1]

    events.clear()
    monkeypatch.setattr(runner, "_source_window", lambda *args, **kwargs: (1, None, None))

    class BrokenStore:
        def materialize(self, **kwargs):
            raise RuntimeError("partial online write")

    with pytest.raises(RuntimeError, match="partial online write"):
        runner.materialize_eligible(BrokenStore(), start_date=1, end_date=2)
    assert [event[0] for event in events] == ["started", "failed"]
    assert events[0][1] == events[1][1]


def test_postgres_sync_audit_is_atomic_and_failed_attempt_does_not_replace_data(monkeypatch):
    port = os.environ.get("DG0_ISOLATED_POSTGRES_PORT")
    if not port:
        pytest.skip("Explicit isolated PostgreSQL fixture not configured")
    import psycopg

    def connect():
        return psycopg.connect(
            host="127.0.0.1", port=int(port), dbname="lineage_test",
            user="postgres", password="isolated_test",
        )

    sql = (ROOT / "feature_store" / "sql" / "01-feature-sources.sql").read_text(
        encoding="utf-8"
    )
    with connect() as connection:
        connection.execute(sql)
        connection.execute(sql)

    spec = gold_sync._CLIMATE_VIEW_SPECS["air_quality_aoi_daily"]
    monkeypatch.setattr(gold_sync, "connect", connect)
    monkeypatch.setattr(gold_sync, "CLIMATE_VIEW_SPECS", (spec,))
    monkeypatch.setattr(gold_sync, "_serving_db_path", lambda: ROOT / "README.md")
    source = {
        spec.product: [{"aoi_key": "test", "date_key": "2026-01-01",
                        "pm25_mean": 10.0, "pm10_mean": 20.0, "aqi_band": "Good",
                        "aqi_standard": "US_EPA_PRE2024"}]
    }
    monkeypatch.setattr(
        gold_sync, "_read_serving_tables", lambda path: (source, "candidate", "complete")
    )
    result = gold_sync.sync_climate_serving_products()[0]
    assert result.rows_written == 1, result.detail
    assert result.serving_run_id is None and result.lineage_status == "unknown"
    assert result.observed_candidate_run_id == "candidate"
    with connect() as connection:
        assert connection.execute(
            "SELECT status, rows_count, serving_run_id, observed_candidate_run_id "
            "FROM feast.feature_lineage_event WHERE event_id = %s", (result.sync_id,)
        ).fetchone() == ("restricted", 1, None, "candidate")
        assert connection.execute(
            "SELECT pm25_mean FROM feast.source_air_quality_daily"
        ).fetchone() == (10.0,)

    real_record = gold_sync._record_lineage

    def fail_before_commit(connection, **kwargs):
        if kwargs["operation"] == "sync" and kwargs["status"] == "restricted":
            raise RuntimeError("audit write failure")
        return real_record(connection, **kwargs)

    source[spec.product][0]["pm25_mean"] = 33.0
    monkeypatch.setattr(gold_sync, "_record_lineage", fail_before_commit)
    with pytest.raises(RuntimeError, match="audit write failure"):
        gold_sync.sync_climate_serving_products()
    with connect() as connection:
        assert connection.execute(
            "SELECT pm25_mean FROM feast.source_air_quality_daily"
        ).fetchone() == (10.0,)
        assert connection.execute(
            "SELECT count(*) FROM feast.feature_quality_report"
        ).fetchone() == (1,)
        assert connection.execute(
            "SELECT count(*) FROM feast.feature_lineage_event WHERE status = 'failed'"
        ).fetchone() == (1,)

    monkeypatch.setattr(gold_sync, "_record_lineage", real_record)
    source[spec.product] = []
    empty = gold_sync.sync_climate_serving_products()[0]
    assert empty.status == "no_data" and empty.rows_written == 0
    with connect() as connection:
        assert connection.execute(
            "SELECT status FROM feast.feature_lineage_event WHERE event_id = %s",
            (empty.sync_id,),
        ).fetchone() == ("no_data",)
        assert connection.execute(
            "SELECT pm25_mean FROM feast.source_air_quality_daily"
        ).fetchone() == (10.0,)

    monkeypatch.setattr(runner, "connect", connect)
    monkeypatch.setattr(runner, "FEATURE_VIEWS", [SimpleNamespace(name=spec.view)])
    monkeypatch.setattr(runner, "_source_window", lambda *args, **kwargs: (1, None, None))
    monkeypatch.setenv("FEATURE_STORE_ALLOW_RESTRICTED", "true")

    class BrokenStore:
        def materialize(self, **kwargs):
            raise RuntimeError("partial online write")

    with pytest.raises(RuntimeError, match="partial online write"):
        runner.materialize_eligible(BrokenStore(), start_date=1, end_date=2)
    with connect() as connection:
        assert connection.execute(
            "SELECT status, serving_run_id, lineage_status FROM feast.feature_lineage_event "
            "WHERE operation = 'materialize'"
        ).fetchone() == ("failed", None, "unknown")

