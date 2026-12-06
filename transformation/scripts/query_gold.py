"""Ad-hoc climate Gold verification query (DuckDB warehouse)."""
import os
from pathlib import Path

import duckdb

path = os.environ.get(
    "DBT_DUCKDB_PATH", str(Path(__file__).resolve().parents[1] / "dbt" / "space.duckdb")
)
con = duckdb.connect(path, read_only=True)

tables = [
    r[0]
    for r in con.execute(
        "select table_schema || '.' || table_name "
        "from information_schema.tables "
        "where table_schema in ('main_gold', 'main_staging')"
    ).fetchall()
]
print("TABLES:", tables)
print()

for tbl in ("main_gold.fact_air_quality_daily", "main_gold.fact_dust_event_daily"):
    n = con.execute(f"select count(*) from {tbl}").fetchone()[0]
    cur = con.execute(f"select * from {tbl} limit 5")
    cols = [d[0] for d in cur.description]
    rows = cur.fetchall()
    print(f"=== {tbl}  ({n} rows) ===")
    print(" | ".join(cols))
    print("-" * 80)
    for row in rows:
        print(" | ".join(str(v) for v in row))
    print()
