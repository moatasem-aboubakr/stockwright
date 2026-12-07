"""Synthetic data and API helpers for product tests.

The panel is deterministic: each SKU's weekly demand follows a linear trend with Gaussian noise, so the
naive forecast beats the 8-week moving average (which lags the trend), and both beat seasonal naive (which
lags it by a year). Tests rely on that ordering to drive the promotion gate both ways.
"""

from __future__ import annotations

import gzip
import io
import uuid
from datetime import date, timedelta
from typing import Any

import httpx
import numpy as np
import pandas as pd
import psycopg
from platform_support import Account, Browser, run_jobs

from stockwright.app.context import Platform

# Upload limits the product tests configure (small, so limit tests stay fast).
MAX_UPLOAD_BYTES = 512 * 1024
MAX_DECOMPRESSED_BYTES = 2 * 1024 * 1024

PANEL_START = date(2025, 1, 6)  # a Monday
PANEL_WEEKS = 72


def trend_panel(
    n_skus: int = 16, weeks: int = PANEL_WEEKS, *, seed: int = 7, start: date = PANEL_START
) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    rows = []
    for i in range(n_skus):
        level = rng.uniform(5, 30)
        slope = rng.uniform(0.5, 3.0)
        for t in range(weeks):
            y = max(0, round(level + slope * t + rng.normal(0, 1.5)))
            rows.append({"sku": f"SKU{i:02d}", "week": start + timedelta(weeks=t), "y": float(y)})
    return pd.DataFrame(rows)


def prices(panel: pd.DataFrame) -> dict[str, float]:
    return {sku: round(2.0 + 0.5 * k, 2) for k, sku in enumerate(sorted(panel["sku"].unique()))}


def order_lines(panel: pd.DataFrame, *, tag: str = "o", customer: bool = False) -> pd.DataFrame:
    """One order line per SKU-week with positive demand (Wednesday 10:00), in date order."""
    price = prices(panel)
    positive = panel.loc[panel["y"] > 0].sort_values(["week", "sku"])
    frame = pd.DataFrame(
        {
            "order_id": [
                f"{tag}-{w:%Y%m%d}-{s}" for w, s in zip(positive["week"], positive["sku"], strict=True)
            ],
            "sku": positive["sku"].to_numpy(),
            "ordered_at": [f"{w + timedelta(days=2):%Y-%m-%d}T10:00:00" for w in positive["week"]],
            "quantity": positive["y"].astype(int).to_numpy(),
            "unit_price": [price[s] for s in positive["sku"]],
        }
    )
    if customer:
        frame["customer_id"] = [f"C{k % 7:03d}" for k in range(len(frame))]
    return frame


def to_csv(frame: pd.DataFrame) -> bytes:
    return frame.to_csv(index=False, lineterminator="\n").encode()


def gz(data: bytes) -> bytes:
    buffer = io.BytesIO()
    with gzip.GzipFile(fileobj=buffer, mode="wb", mtime=0) as archive:
        archive.write(data)
    return buffer.getvalue()


def inventory_csv(skus: list[str], as_of: date, on_hand: float = 5.0) -> bytes:
    return to_csv(pd.DataFrame({"sku": skus, "as_of": as_of.isoformat(), "on_hand": on_hand, "on_order": 0}))


def upload(
    browser: Browser, org_id: uuid.UUID, kind: str, data: bytes, filename: str = "data.csv"
) -> httpx.Response:
    return browser.client.post(
        f"/api/v1/orgs/{org_id}/uploads",
        files={"file": (filename, data, "text/csv")},
        data={"kind": kind},
        headers=browser._headers(None),
    )


def upload_and_ingest(
    platform: Platform,
    browser: Browser,
    org_id: uuid.UUID,
    kind: str,
    data: bytes,
    *,
    filename: str = "data.csv",
) -> dict[str, Any]:
    response = upload(browser, org_id, kind, data, filename)
    assert response.status_code in (200, 201), response.text
    run_jobs(platform)
    detail = browser.get(f"/api/v1/orgs/{org_id}/uploads/{response.json()['id']}")
    assert detail.status_code == 200, detail.text
    body: dict[str, Any] = detail.json()
    return body


def load_panel(
    platform: Platform, account: Account, org_id: uuid.UUID, panel: pd.DataFrame
) -> dict[str, Any]:
    return upload_and_ingest(
        platform, account.browser, org_id, "orders", to_csv(order_lines(panel)), filename="orders.csv"
    )


def run_backtest(
    platform: Platform, account: Account, org_id: uuid.UUID, families: list[str]
) -> dict[str, Any]:
    response = account.browser.post(f"/api/v1/orgs/{org_id}/backtests", {"families": families})
    assert response.status_code == 202, response.text
    run_jobs(platform)
    detail = account.browser.get(f"/api/v1/orgs/{org_id}/backtests/{response.json()['id']}")
    assert detail.status_code == 200, detail.text
    body: dict[str, Any] = detail.json()
    assert body["status"] == "succeeded", body
    return body


def promote(account: Account, org_id: uuid.UUID, model_id: str) -> httpx.Response:
    return account.browser.post(f"/api/v1/orgs/{org_id}/models/{model_id}/promote")


def bearer(key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {key}"}


def create_key(owner: Account, org_id: uuid.UUID, scopes: list[str]) -> str:
    response = owner.browser.post(
        f"/api/v1/orgs/{org_id}/api-keys", {"name": "+".join(scopes), "scopes": scopes}
    )
    assert response.status_code == 201, response.text
    key: str = response.json()["key"]
    return key


def as_tenant(conn: psycopg.Connection, org_id: uuid.UUID) -> psycopg.Connection:
    """Scope a raw connection to one tenant (row-level security is forced even for the table owner)."""
    conn.execute("SELECT set_config('app.org_id', %s, false)", (str(org_id),))
    return conn
