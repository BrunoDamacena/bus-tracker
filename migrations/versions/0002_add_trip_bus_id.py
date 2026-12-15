"""record which bus drove each trip

Revision ID: 0002
Revises: 0001
"""
import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Existing rows predate multi-bus support and were all driven by the single demo bus.
    op.add_column("trips", sa.Column("bus_id", sa.Text(), nullable=False, server_default="bus-1"))
    op.alter_column("trips", "bus_id", server_default=None)


def downgrade() -> None:
    op.drop_column("trips", "bus_id")
