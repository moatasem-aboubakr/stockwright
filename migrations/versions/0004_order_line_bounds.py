"""Bound order-line quantities and unit prices (docs/security/ISSUES.md, SEC-12).

Revision ID: 0004_order_line_bounds
Revises: 0003_retention
Create Date: 2026-12-07

The ingest contract quarantines lines whose quantity or unit price exceeds ``MAX_LINE_VALUE`` (10^9) as
``bad_number``, and accepts positive quantities only. These checks enforce the same rules in the database. An
unbounded column let two lines near the float limit overflow ``sum(quantity)`` in the demand rebuild, which
then failed for every later upload and weekly cycle of the organisation, because order lines are never
deleted. The bound is a literal here, so the migration keeps its meaning if the constant ever changes.

A database that already holds lines outside these bounds fails this upgrade (Postgres validates the new
checks against existing rows); such lines must be removed before upgrading.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0004_order_line_bounds"
down_revision: str | Sequence[str] | None = "0003_retention"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_check_constraint(
        op.f("ck_order_lines_quantity_in_range"), "order_lines", "quantity > 0 AND quantity <= 1000000000"
    )
    op.create_check_constraint(
        op.f("ck_order_lines_unit_price_bounded"), "order_lines", "unit_price <= 1000000000"
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_order_lines_unit_price_bounded"), "order_lines", type_="check")
    op.drop_constraint(op.f("ck_order_lines_quantity_in_range"), "order_lines", type_="check")
