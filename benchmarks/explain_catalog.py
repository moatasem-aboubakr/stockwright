"""Where a catalogue request spends its database time, on a synthetic 1,000-SKU tenant with
``api.catalogue_lines`` order lines over 104 weeks (the tenant of the API benchmark): the page query
(``services/catalog._CATALOG_SQL``), the single-SKU query (``_CATALOG_ENTRY_SQL``; before the fix, the page
query with a SKU parameter) and the ``bounds`` CTE on its own (the panel's last week, which reads every demand
row of the tenant).

After ``VACUUM ANALYZE`` (so autovacuum of the freshly loaded tables does not run during the timings), each
query runs 3 times unmeasured and 20 times measured on one connection, in that order (as the table owner with
the tenant bound, no HTTP). psycopg prepares a statement on its fifth execution, as on the API's pooled
connections, so PostgreSQL may switch a statement to a cached generic plan. Recorded: median and minimum, and
one ``EXPLAIN (ANALYZE)`` (its per-node timing adds overhead; compare its times only with each other). The
second variant adds an index on ``demand_weekly (org_id, week)`` in the throwaway database (not part of the
schema) to show what it would change.

Usage: ``python -m benchmarks.explain_catalog [--label before|after]``
"""

from __future__ import annotations

import argparse
import re
import statistics
import time
from typing import Any

import psycopg

from benchmarks.common import (
    Recorder,
    app_env,
    build_platform,
    create_tenant,
    csv_gz,
    ingest,
    inventory_bytes,
    last_complete_week,
    load_config,
    settings_from_env,
    synthetic_lines,
    throwaway_database,
    workdir,
)
from stockwright.app.db import utcnow
from stockwright.app.models import UploadKind
from stockwright.app.services import catalog, uploads
from stockwright.ml.data.classify import ADI_CUTOFF, CV2_CUTOFF

BOUNDS = "SELECT max(week) AS panel_end FROM demand_weekly WHERE org_id = %(org)s"


def _psycopg(sql: str) -> str:
    """SQLAlchemy ``:name`` parameters as psycopg ``%(name)s`` (``::`` casts left alone)."""
    return re.sub(r"(?<!:):(\w+)", r"%(\1)s", sql.replace("%", "%%"))


def _find(node: dict[str, Any], alias: str) -> dict[str, Any] | None:
    if node.get("Subplan Name") == f"CTE {alias}":
        return node
    for child in node.get("Plans", []):
        if (found := _find(child, alias)) is not None:
            return found
    return None


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--label", default=None, help="suffix of the result file (e.g. before, after)")
    args = parser.parse_args()
    config = load_config()
    recorder = Recorder("explain_catalog", config)
    api = config["api"]
    end_week = last_complete_week()
    lines = synthetic_lines(api["catalogue_lines"], api["catalogue_skus"], 104, end_week=end_week, seed=23)
    skus = sorted(lines["sku"].unique())
    with throwaway_database(config) as database, workdir() as directory:
        platform = build_platform(settings_from_env(app_env(database, directory, "http://127.0.0.1:8133")))
        try:
            tenant = create_tenant(platform, database, org_name="Catalogue explain")
            ingest(platform, tenant, UploadKind.ORDERS, csv_gz(lines), "orders.csv.gz")
            uploads.rebuild_demand(platform.database, tenant.org_id, now=utcnow())
            ingest(platform, tenant, UploadKind.INVENTORY, inventory_bytes(skus, end_week), "stock.csv")
        finally:
            platform.database.dispose()
        queries = {
            "catalog_page": _psycopg(catalog._CATALOG_SQL.format(order=catalog.SORTS["sku"])),
            "catalog_sku": _psycopg(catalog._CATALOG_ENTRY_SQL),
            "bounds_only": BOUNDS,
        }
        with psycopg.connect(database.owner_url, autocommit=True) as conn:
            conn.execute("VACUUM ANALYZE")
            conn.execute("SELECT set_config('app.org_id', %s, false)", (str(tenant.org_id),))
            for variant in ("schema_as_is", "with_index_org_id_week"):
                if variant == "with_index_org_id_week":
                    # Not in the schema: what an index on (org_id, week) would do (throwaway database only).
                    conn.execute("CREATE INDEX bench_demand_weekly_org_week ON demand_weekly (org_id, week)")
                    conn.execute("ANALYZE demand_weekly")
                for label, sku in (("catalog_page", None), ("catalog_sku", skus[123]), ("bounds_only", None)):
                    params = {
                        "org": tenant.org_id,
                        "adi_cutoff": ADI_CUTOFF,
                        "cv2_cutoff": CV2_CUTOFF,
                        "pattern": None,
                        "cls": None,
                        "sku": sku,
                        "limit": 50,
                        "offset": 0,
                    }
                    with recorder.measure(
                        label, sample_rss=False, variant=variant, skus=len(skus), lines=len(lines)
                    ) as record:
                        statement = queries[label]
                        for _ in range(3):
                            conn.execute(statement, params).fetchall()
                        times = []
                        for _ in range(20):
                            started = time.perf_counter()
                            conn.execute(statement, params).fetchall()
                            times.append((time.perf_counter() - started) * 1000)
                        record["median_ms"] = round(statistics.median(times), 2)
                        record["min_ms"] = round(min(times), 2)
                        row = conn.execute("EXPLAIN (ANALYZE, FORMAT JSON) " + statement, params).fetchone()
                        assert row is not None
                        plan = row[0][0]
                        bounds = _find(plan["Plan"], "bounds")
                        record["explain_execution_ms"] = round(plan["Execution Time"], 2)
                        record["explain_planning_ms"] = round(plan["Planning Time"], 2)
                        record["bounds_cte_ms"] = round(bounds["Actual Total Time"], 2) if bounds else None
                        record["bounds_cte_rows"] = (
                            bounds.get("Plans", [{}])[0].get("Actual Rows") if bounds else None
                        )
    recorder.write(label=args.label)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
