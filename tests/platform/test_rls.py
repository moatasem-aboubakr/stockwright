"""Tenant isolation enforced by PostgreSQL itself (raw SQL as the runtime role)."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import TYPE_CHECKING

import psycopg
import pytest

if TYPE_CHECKING:
    from db_support import TestDatabase

Tenants = tuple[uuid.UUID, uuid.UUID, uuid.UUID]  # org A, org B, an upload owned by B

SHA_A = "a" * 64
SHA_B = "b" * 64


def _bind(conn: psycopg.Connection, org_id: uuid.UUID) -> None:
    conn.execute("SELECT set_config('app.org_id', %s, true)", (str(org_id),))


@pytest.fixture
def two_tenants(database: TestDatabase) -> Iterator[Tenants]:
    """Org A and B with one upload each (inserted as the owner, which RLS also binds via FORCE)."""
    org_a, org_b = uuid.uuid4(), uuid.uuid4()
    upload_b = uuid.uuid4()
    with psycopg.connect(database.owner_url, autocommit=True) as conn:
        for org, slug in ((org_a, "rls-a"), (org_b, "rls-b")):
            conn.execute(
                "INSERT INTO organizations (id, name, slug) VALUES (%s, %s, %s)",
                (org, slug, f"{slug}-{org.hex[:6]}"),
            )
        for org, sha, upload in ((org_a, SHA_A, uuid.uuid4()), (org_b, SHA_B, upload_b)):
            with conn.transaction():
                _bind(conn, org)
                conn.execute(
                    "INSERT INTO uploads (id, org_id, kind, filename, sha256, size_bytes) "
                    "VALUES (%s, %s, 'orders', 'x.csv', %s, 1)",
                    (upload, org, sha),
                )
    yield org_a, org_b, upload_b
    with psycopg.connect(database.owner_url, autocommit=True) as conn:
        conn.execute("DELETE FROM organizations WHERE id IN (%s, %s)", (org_a, org_b))


def test_without_tenant_binding_no_rows_are_visible(database: TestDatabase, two_tenants: Tenants) -> None:
    with psycopg.connect(database.app_url) as conn:
        assert conn.execute("SELECT count(*) FROM uploads").fetchone() == (0,)
        assert conn.execute("UPDATE uploads SET filename = 'y.csv'").rowcount == 0
        assert conn.execute("DELETE FROM uploads").rowcount == 0


def test_binding_is_transaction_local(database: TestDatabase, two_tenants: Tenants) -> None:
    org_a, _, _ = two_tenants
    with psycopg.connect(database.app_url) as conn:
        _bind(conn, org_a)
        assert conn.execute("SELECT count(*) FROM uploads").fetchone() == (1,)
        conn.commit()
        assert conn.execute("SELECT count(*) FROM uploads").fetchone() == (0,)


def test_bound_tenant_sees_only_its_rows(database: TestDatabase, two_tenants: Tenants) -> None:
    org_a, org_b, upload_b = two_tenants
    with psycopg.connect(database.app_url) as conn:
        _bind(conn, org_a)
        rows = conn.execute("SELECT org_id, sha256 FROM uploads").fetchall()
        assert rows == [(org_a, SHA_A)]
        assert conn.execute("SELECT count(*) FROM uploads WHERE id = %s", (upload_b,)).fetchone() == (0,)
        assert conn.execute("UPDATE uploads SET filename = 'z' WHERE org_id = %s", (org_b,)).rowcount == 0


def test_bound_tenant_cannot_insert_or_move_rows_into_another_tenant(
    database: TestDatabase, two_tenants: Tenants
) -> None:
    org_a, org_b, _ = two_tenants
    with psycopg.connect(database.app_url) as conn:
        _bind(conn, org_a)
        with pytest.raises(psycopg.errors.InsufficientPrivilege, match="row-level security"):
            conn.execute(
                "INSERT INTO products (org_id, sku) VALUES (%s, 'SKU-1')",
                (org_b,),
            )
        conn.rollback()
        _bind(conn, org_a)
        with pytest.raises(psycopg.errors.InsufficientPrivilege, match="row-level security"):
            conn.execute("UPDATE uploads SET org_id = %s", (org_b,))


def test_composite_keys_stop_references_to_another_tenants_rows(
    database: TestDatabase, two_tenants: Tenants
) -> None:
    org_a, _, upload_b = two_tenants
    with psycopg.connect(database.app_url) as conn:
        _bind(conn, org_a)
        with pytest.raises(psycopg.errors.ForeignKeyViolation):
            conn.execute(
                "INSERT INTO quarantine_rows (org_id, upload_id, row_number, reason_code, raw) "
                "VALUES (%s, %s, 1, 'bad_date', '{}')",
                (org_a, upload_b),
            )


def test_deleting_an_organisation_cascades_through_rls(database: TestDatabase, two_tenants: Tenants) -> None:
    org_a, org_b, _ = two_tenants
    with psycopg.connect(database.app_url) as conn:
        conn.execute("DELETE FROM organizations WHERE id = %s", (org_a,))
        conn.commit()
    with psycopg.connect(database.admin_url) as conn:
        remaining = conn.execute(
            "SELECT org_id FROM uploads WHERE org_id IN (%s, %s)", (org_a, org_b)
        ).fetchall()
    assert remaining == [(org_b,)]
