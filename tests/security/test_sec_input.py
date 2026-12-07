"""Hostile input (SECURITY_TESTING.md INPUT-*): SQL injection and range probes, path traversal, NUL
characters, CSV formula injection, upload abuse, non-finite numbers and regular-expression cost."""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import Callable
from datetime import timedelta

import pandas as pd
import psycopg
import pytest
from platform_support import ORIGIN, Account, Browser, error_code, run_jobs
from product_support import (
    PANEL_START,
    PANEL_WEEKS,
    gz,
    inventory_csv,
    load_panel,
    promote,
    run_backtest,
    trend_panel,
    upload,
    upload_and_ingest,
)
from security_support import API

from stockwright.app.context import Platform
from stockwright.app.services import uploads

ORDER_HEADER = "order_id,sku,ordered_at,quantity,unit_price\n"
SUPPLY = {
    "review_period_weeks": 1,
    "service_level": 0.9,
    "holding_cost_rate": 0.2,
    "default_lead_time_mean_weeks": 2,
    "default_lead_time_cv": 0.3,
    "budget_cap": None,
    "currency": "EUR",
    "rule_cover_weeks": 4,
    "rule_lookback_weeks": 8,
}


@pytest.fixture
def stocked(
    platform: Platform, make_account: Callable[..., Account], make_org: Callable[..., uuid.UUID]
) -> tuple[Account, uuid.UUID]:
    owner = make_account("input")
    org_id = make_org(owner)
    panel = trend_panel(n_skus=3, weeks=20)
    load_panel(platform, owner, org_id, panel)
    return owner, org_id


def test_catalog_search_sort_and_paging_resist_injection(stocked: tuple[Account, uuid.UUID]) -> None:
    owner, org_id = stocked
    catalog = f"{API}/orgs/{org_id}/catalog"
    assert owner.browser.get(catalog).json()["total"] == 3
    for q in ("' OR 1=1--", "%", "_", "\\", "'; DROP TABLE products;--", "SKU%' OR '1'='1"):
        response = owner.browser.get(catalog, params={"q": q})
        assert response.status_code == 200, q
        assert response.json()["total"] == 0, q  # matched literally: wildcards are escaped
    assert owner.browser.get(catalog, params={"q": "SKU0"}).json()["total"] == 3
    for name, value in (
        ("sort", "sku;DROP TABLE products"),
        ("sort", "sku desc"),
        ("sort", "(select 1)"),
        ("cls", "smooth' OR '1'='1"),
        ("offset", "-1"),
        ("offset", "1 OR 1=1"),
        ("offset", "10000001"),
        ("limit", "0"),
        ("limit", "201"),
        ("q", "a" * 101),
    ):
        response = owner.browser.get(catalog, params={name: value})
        assert response.status_code == 422, (name, value, response.status_code)
    assert owner.browser.get(catalog).json()["total"] == 3


def test_nul_characters_are_a_client_error_not_a_server_error(
    browser: Browser, stocked: tuple[Account, uuid.UUID], owner_conn: psycopg.Connection
) -> None:
    """Regression SEC-03: PostgreSQL text cannot hold NUL; the driver's DataError surfaced as a 500."""
    owner, org_id = stocked
    nul = "a\u0000b"
    responses = {
        "query string": owner.browser.get(f"{API}/orgs/{org_id}/catalog", params={"q": nul}),
        "path": owner.browser.client.get(f"{API}/orgs/{org_id}/catalog/a%00b", headers={"Origin": ORIGIN}),
        "register display_name (anonymous)": browser.post(
            f"{API}/auth/register",
            {
                "email": f"nul-{uuid.uuid4().hex[:6]}@example.com",
                "password": "Synthetic-phrase-123",  # gitleaks:allow - synthetic password
                "display_name": nul,
            },
        ),
        "organisation name": owner.browser.post(f"{API}/orgs", {"name": nul}),
        "rename": owner.browser.patch(f"{API}/orgs/{org_id}", {"name": nul}),
        "api key name": owner.browser.post(
            f"{API}/orgs/{org_id}/api-keys", {"name": nul, "scopes": ["read"]}
        ),
        "product description": owner.browser.patch(
            f"{API}/orgs/{org_id}/products/SKU00", {"description": nul}
        ),
    }
    for label, response in responses.items():
        assert response.status_code in (400, 404, 422), (label, response.status_code, response.text)
        assert error_code(response) in {"invalid_input", "validation_error", "sku_not_found"}, (
            label,
            response.text,
        )
    owner_conn.execute("SELECT set_config('app.org_id', %s, false)", (str(org_id),))
    assert owner_conn.execute("SELECT count(*) FROM organizations WHERE name LIKE 'a%%b'").fetchone() == (0,)


def test_sku_path_parameters_are_lookup_keys_not_paths(stocked: tuple[Account, uuid.UUID]) -> None:
    owner, org_id = stocked
    for sku in (
        "..%2F..%2F..%2Fetc%2Fpasswd",
        "%2e%2e%2f%2e%2e%2fetc%2fpasswd",
        "....%2F%2F....%2F%2Fetc",
        "%5C..%5C..%5Cwindows",
    ):
        response = owner.browser.client.get(f"{API}/orgs/{org_id}/catalog/{sku}", headers={"Origin": ORIGIN})
        assert (response.status_code, error_code(response)) == (404, "sku_not_found"), sku


def test_upload_names_are_display_only(platform: Platform, stocked: tuple[Account, uuid.UUID]) -> None:
    owner, org_id = stocked
    data = (ORDER_HEADER + "T1,SKU00,2025-03-05T10:00:00,1,2\n").encode()
    response = upload(owner.browser, org_id, "orders", data, "..\\..\\../../etc/cron.d/evil.csv")
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["filename"] == "evil.csv"
    stored = uploads.upload_path(platform.settings, org_id, body["sha256"])
    assert stored.is_file()
    assert stored.name == body["sha256"]


@pytest.mark.parametrize(
    "case",
    [
        (
            "NUL bytes (regression SEC-03)",
            (ORDER_HEADER + "N1,S\x00KU,2025-03-05T10:00:00,1,1\n").encode(),
            "n.csv",
            "bad_encoding",
        ),
        (
            "NUL bytes, gzip",
            gz((ORDER_HEADER + "N1,S\x00KU,2025-03-05T10:00:00,1,1\n").encode()),
            "n.csv.gz",
            "bad_encoding",
        ),
        ("invalid UTF-8", b"order_id,sku\n\xff\xfe,x\n", "u.csv", "bad_encoding"),
        (
            "latin-1",
            ORDER_HEADER.encode() + "X1,Café,2025-03-05,1,1\n".encode("latin-1"),
            "l.csv",
            "bad_encoding",
        ),
        ("empty", b"", "e.csv", "empty_file"),
        ("executable", b"MZ\x90\x00", "x.exe", "unsupported_file_type"),
        ("named gz, not gzip", b"a,b\n", "x.csv.gz", "malformed_gzip"),
        ("truncated gzip", gz(b"a,b\n1,2\n" * 1000)[:40], "t.csv.gz", "malformed_gzip"),
        (
            "decompression bomb",
            gz(ORDER_HEADER.encode() + b"9" * (3 * 1024 * 1024)),
            "b.csv.gz",
            "decompressed_too_large",
        ),
    ],
)
def test_unusable_uploads_are_refused_at_the_request(
    platform: Platform, stocked: tuple[Account, uuid.UUID], case: tuple[str, bytes, str, str]
) -> None:
    label, data, filename, code = case
    owner, org_id = stocked
    response = upload(owner.browser, org_id, "orders", data, filename)
    assert (response.status_code, error_code(response)) == (400, code), (label, response.text)
    assert run_jobs(platform) == 0


@pytest.mark.parametrize(
    "case",
    [
        ("200,000 identical column names", ",".join("a" for _ in range(200_000)), "too_many_columns"),
        ("100,000 distinct column names", ",".join(f"c{i}" for i in range(100_000)), "too_many_columns"),
        (
            "quoted 70 kB cell, then 200,000 names",
            '"' + "x" * 70_000 + '",' + ",".join("a" for _ in range(200_000)),
            "header_too_long",
        ),
        # pandas skips leading blank and whitespace-only lines, so its header is the next line.
        (
            "blank lines, then 200,000 names",
            "\n \t\r\n\r" + ",".join("a" for _ in range(200_000)),
            "too_many_columns",
        ),
        # A quote inside a field is an ordinary character for pandas, not the start of a quoted section.
        ("mid-field quotes around 30,000 names", 'a"' + ",a" * 30_000 + ',b"c', "too_many_columns"),
    ],
)
def test_wide_headers_are_rejected_before_pandas_parses_them(
    platform: Platform,
    stocked: tuple[Account, uuid.UUID],
    monkeypatch: pytest.MonkeyPatch,
    case: tuple[str, str, str],
) -> None:
    """Regression SEC-01: pandas de-duplicates repeated column names in quadratic time, so a few hundred kB of
    header kept an ingest worker busy for minutes (the job's limit is 30) before the column limit applied."""
    label, header, code = case
    owner, org_id = stocked
    response = upload(owner.browser, org_id, "orders", gz((header + "\n").encode()), "wide.csv.gz")
    assert response.status_code == 201, response.text

    real_read_csv = pd.read_csv

    def guarded(source: object, *args: object, **kwargs: object) -> pd.DataFrame:
        raise AssertionError(f"pandas parsed a hostile header: {label}")

    monkeypatch.setattr(uploads.pd, "read_csv", guarded)
    started = time.perf_counter()
    assert run_jobs(platform) == 1
    elapsed = time.perf_counter() - started
    monkeypatch.setattr(uploads.pd, "read_csv", real_read_csv)
    detail = owner.browser.get(f"{API}/orgs/{org_id}/uploads/{response.json()['id']}").json()
    assert detail["status"] == "rejected"
    assert [e["code"] for e in detail["report"]["errors"]] == [code]
    assert elapsed < 10, elapsed  # the rejection itself is microseconds; generous for a loaded machine


def test_header_width_is_linear_and_exact_for_valid_headers() -> None:
    limit, window = 64, 64 * 1003 + 2
    assert uploads.header_width("a,b,c\r\n1,2,3\n", limit, window) == 3
    assert uploads.header_width('"a,1","b""2",c\n', limit, window) == 3
    assert uploads.header_width("a,b,c", limit, window) == 3
    assert uploads.header_width(",".join(f"c{i}" for i in range(64)) + "\n", limit, window) == 64
    assert uploads.header_width(",".join("a" for _ in range(1_000_000)), limit, window) == 65
    assert uploads.header_width('"' * 3_000_000, limit, window) is None
    # The record pandas takes as the header: after leading blank or whitespace-only lines, with quotes special
    # only at the start of a field (pandas reads these headers as 2, 2, 2 and 3 columns).
    assert uploads.header_width("\n  \r\n\t\ra,b\n1,2\n", limit, window) == 2
    assert uploads.header_width('x"y,z\n1,2\n', limit, window) == 2
    assert uploads.header_width('"a"b"c,d\n1,2\n', limit, window) == 2
    assert uploads.header_width(' "a,b",c\n1,2,3\n', limit, window) == 3
    # Leading records of spaces, tabs and commas count their commas: an upper bound however pandas joins them.
    assert uploads.header_width("\r,\r,\r" + ",".join("a" for _ in range(64)), limit, window) == 65
    assert uploads.header_width("\n" + ",".join("a" for _ in range(1_000_000)), limit, window) == 65
    assert uploads.header_width('a"' + ",a" * 30_000 + ',b"c\n', limit, window) == 65
    assert uploads.read_table("sku,quantity\nA,1\n", 10, max_columns=2).shape == (1, 2)
    with pytest.raises(uploads.PayloadError) as wide:
        uploads.read_table("a,b,c\n", 10, max_columns=2)
    assert wide.value.code == "too_many_columns"


def test_numbers_must_be_finite_and_in_range(stocked: tuple[Account, uuid.UUID]) -> None:
    owner, org_id = stocked
    headers = {**owner.browser._headers(None), "Content-Type": "application/json"}
    for field, raw in (
        ("service_level", "NaN"),
        ("holding_cost_rate", "Infinity"),
        ("budget_cap", "-Infinity"),
        ("budget_cap", "1e309"),
        ("review_period_weeks", "1e400"),
        ("review_period_weeks", "99999999999999999999999"),
        ("review_period_weeks", "1.5"),
        ("currency", '"eur"'),
        ("currency", '"E\\u0301UR"'),
    ):
        payload = json.dumps({**SUPPLY, field: "__X__"}).replace('"__X__"', raw)
        response = owner.browser.client.put(
            f"{API}/orgs/{org_id}/settings/supply", content=payload, headers=headers
        )
        assert response.status_code == 422, (field, raw, response.text)
    for field, raw in (
        ("unit_cost", "NaN"),
        ("unit_price", "Infinity"),
        ("moq", "1e20"),
        ("lead_time_mean_weeks", "-1"),
        ("case_pack", "0"),
    ):
        response = owner.browser.client.patch(
            f"{API}/orgs/{org_id}/products/SKU00", content=f'{{"{field}": {raw}}}', headers=headers
        )
        assert response.status_code == 422, (field, raw, response.text)


def test_email_validation_is_fast_on_hostile_addresses(browser: Browser) -> None:
    for address in (
        "a" * 500_000 + "@example.com",
        "a@" + "a." * 300_000 + "com",
        "@" * 900_000,
        "a@" + "é" * 200_000 + ".com",
    ):
        started = time.perf_counter()
        response = browser.post(f"{API}/auth/password/forgot", {"email": address})
        assert response.status_code == 422
        assert time.perf_counter() - started < 5


def test_purchase_order_export_neutralises_formulas(
    platform: Platform, make_account: Callable[..., Account], make_org: Callable[..., uuid.UUID]
) -> None:
    owner = make_account("formula")
    org_id = make_org(owner)
    panel = trend_panel(n_skus=4)
    panel["sku"] = panel["sku"].replace({"SKU00": "=1+1", "SKU01": "@SUM(A1)"})
    load_panel(platform, owner, org_id, panel)
    model_id = run_backtest(platform, owner, org_id, ["naive"])["summary"]["candidate_model_version_id"]
    assert promote(owner, org_id, model_id).json()["decision"]["outcome"] == "promote"
    owner.browser.post(f"{API}/orgs/{org_id}/forecasts")
    run_jobs(platform)
    origin = PANEL_START + timedelta(weeks=PANEL_WEEKS - 1)
    upload_and_ingest(
        platform, owner.browser, org_id, "inventory", inventory_csv(sorted(panel["sku"].unique()), origin, 0)
    )
    owner.browser.patch(
        f"{API}/orgs/{org_id}/products/%3D1%2B1", {"description": '=HYPERLINK("http://example.com","x")'}
    )
    owner.browser.patch(f"{API}/orgs/{org_id}/products/%40SUM(A1)", {"description": "\t-2+3"})
    created = owner.browser.post(f"{API}/orgs/{org_id}/order-proposals")
    assert created.status_code == 201, created.text
    proposal = created.json()["id"]
    assert owner.browser.post(f"{API}/orgs/{org_id}/order-proposals/{proposal}/approve").status_code == 200
    exported = owner.browser.get(f"{API}/orgs/{org_id}/order-proposals/{proposal}/export.csv")
    assert exported.status_code == 200
    rows = exported.text.splitlines()[1:]
    assert rows, exported.text
    for row in rows:
        cells = next(
            iter(
                pd.read_csv(
                    pd.io.common.StringIO(row), header=None, dtype=str, keep_default_na=False
                ).itertuples(index=False)
            )
        )
        for cell in cells:
            assert (
                not str(cell).startswith(("=", "+", "-", "@", "\t", "\r"))
                or str(cell).lstrip("-").replace(".", "").isdigit()
            ), row
    for escaped in ("'=1+1", "'=HYPERLINK", "'@SUM(A1)"):
        assert escaped in exported.text, escaped
