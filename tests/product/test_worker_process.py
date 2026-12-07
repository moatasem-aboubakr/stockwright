"""Product handlers run in the production executor: a spawned child process with a wall-clock limit."""

from __future__ import annotations

import uuid
from collections.abc import Callable

from platform_support import Account
from product_support import order_lines, to_csv, trend_panel, upload

from stockwright.app.context import Platform
from stockwright.app.worker.executors import ProcessExecutor
from stockwright.app.worker.runner import Worker


def test_ingest_and_rebuild_run_in_child_processes(
    platform: Platform, make_account: Callable[..., Account], make_org: Callable[..., uuid.UUID]
) -> None:
    owner = make_account("owner")
    org_id = make_org(owner)
    created = upload(owner.browser, org_id, "orders", to_csv(order_lines(trend_panel(n_skus=2, weeks=8))))
    assert created.status_code == 201
    worker = Worker(
        platform.settings, platform.database, ProcessExecutor(platform.settings), worker_id="test-proc"
    )
    assert worker.run_once()  # ingest_upload in a child process
    assert worker.run_once()  # rebuild_demand, enqueued by the ingest
    assert not worker.run_once()
    upload_row = owner.browser.get(f"/api/v1/orgs/{org_id}/uploads/{created.json()['id']}").json()
    assert upload_row["status"] == "accepted"
    catalog = owner.browser.get(f"/api/v1/orgs/{org_id}/catalog").json()
    assert {item["weeks"] for item in catalog["items"]} == {8}
