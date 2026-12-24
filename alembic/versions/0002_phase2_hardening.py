"""Phase 2 hardening: READY/ACCEPTED states, outbox_events, pending offer uniqueness.

Revision ID: 0002_phase2_hardening
Revises: 0001_initial_schema
Create Date: 2026-12-24 21:20:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0002_phase2_hardening"
down_revision: str | None = "0001_initial_schema"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Add READY and ACCEPTED to order_status_enum
    op.execute("ALTER TYPE order_status_enum ADD VALUE IF NOT EXISTS 'READY'")
    op.execute("ALTER TYPE order_status_enum ADD VALUE IF NOT EXISTS 'ACCEPTED'")

    # Transactional outbox table
    op.create_table(
        "outbox_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("aggregate_type", sa.String(64), nullable=False, server_default="order"),
        sa.Column("aggregate_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("event_type", sa.String(64), nullable=False),
        sa.Column("payload", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column("status", sa.String(20), nullable=False, server_default="PENDING"),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column(
            "next_attempt_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    op.create_index("ix_outbox_events_aggregate_id", "outbox_events", ["aggregate_id"])
    op.create_index(
        "ix_outbox_events_pending_schedule",
        "outbox_events",
        ["status", "next_attempt_at"],
    )

    # Enforce at most one PENDING offer per order
    op.create_index(
        "uq_pending_offer_per_order",
        "dispatch_offers",
        ["order_id"],
        unique=True,
        postgresql_where=sa.text("status = 'PENDING'"),
    )

    # Add route_sequence JSONB on riders for route-aware batching
    op.add_column(
        "riders",
        sa.Column("route_sequence", postgresql.JSONB(), nullable=False, server_default="[]"),
    )

    # Add payment_event_id on orders to prevent duplicate payment records across event IDs
    op.add_column(
        "orders",
        sa.Column("payment_event_id", sa.String(128), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("orders", "payment_event_id")
    op.drop_column("riders", "route_sequence")
    op.drop_index("uq_pending_offer_per_order", table_name="dispatch_offers")
    op.drop_index("ix_outbox_events_pending_schedule", table_name="outbox_events")
    op.drop_index("ix_outbox_events_aggregate_id", table_name="outbox_events")
    op.drop_table("outbox_events")
