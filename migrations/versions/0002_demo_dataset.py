"""Mark demo organisations: ``organizations.demo_dataset`` names the bundled dataset they replay.

Revision ID: 0002_demo_dataset
Revises: 0001_initial
Create Date: 2026-12-07

A demo organisation (created by ``stockwright seed-demo``) advances one week of the bundled history per
weekly cycle. The marker is a platform column rather than a tenant table: it is set only by the CLI, never by
tenant requests, and it is NULL for every real organisation.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002_demo_dataset"
down_revision: str | Sequence[str] | None = "0001_initial"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("organizations", sa.Column("demo_dataset", sa.Text(), nullable=True))
    op.create_check_constraint(
        op.f("ck_organizations_demo_dataset_format"),
        "organizations",
        "demo_dataset IS NULL OR demo_dataset ~ '^[a-z0-9_]{1,64}$'",
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_organizations_demo_dataset_format"), "organizations", type_="check")
    op.drop_column("organizations", "demo_dataset")
