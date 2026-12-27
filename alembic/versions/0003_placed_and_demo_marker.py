"""Add PLACED to order_status_enum and server-controlled is_demo flag on orders.

Revision ID: 0003_placed_and_demo_marker
Revises: 0002_phase2_hardening
Create Date: 2026-12-27 17:55:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0003_placed_and_demo_marker"
down_revision: str | None = "0002_phase2_hardening"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TYPE order_status_enum ADD VALUE IF NOT EXISTS 'PLACED'")
    op.add_column(
        "orders",
        sa.Column("is_demo", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )


def downgrade() -> None:
    op.drop_column("orders", "is_demo")
