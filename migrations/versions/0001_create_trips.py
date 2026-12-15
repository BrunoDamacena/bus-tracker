"""create trips and trip_students

Revision ID: 0001
Revises:
"""
import sqlalchemy as sa
from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "trips",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("failure_reason", sa.Text()),
        sa.Column("current_lat", sa.Float()),
        sa.Column("current_lon", sa.Float()),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("status IN ('IN_PROGRESS', 'COMPLETED', 'FAILED')", name="trips_status"),
    )
    # Startup reconciliation scans for IN_PROGRESS trips.
    op.create_index("ix_trips_status", "trips", ["status"])
    op.create_table(
        "trip_students",
        sa.Column("trip_id", sa.Text(), sa.ForeignKey("trips.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("student_id", sa.Text(), primary_key=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("parent_token_hash", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("pickup_route_index", sa.Integer(), nullable=False),
        sa.Column("dropoff_route_index", sa.Integer(), nullable=False),
        sa.CheckConstraint("status IN ('WAITING', 'ON_BUS', 'DROPPED_OFF')", name="trip_students_status"),
    )


def downgrade() -> None:
    op.drop_table("trip_students")
    op.drop_index("ix_trips_status", table_name="trips")
    op.drop_table("trips")
