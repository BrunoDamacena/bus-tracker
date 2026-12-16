"""trip_students: boarding and drop-off are stop indexes, not route sample indexes

Revision ID: 0004
Revises: 0003
"""
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

# Stops used to sit 300 sampled GPS fixes apart (the former STEPS_PER_SEGMENT).
_STEPS = 300


def upgrade() -> None:
    op.alter_column("trip_students", "pickup_route_index", new_column_name="pickup_stop")
    op.alter_column("trip_students", "dropoff_route_index", new_column_name="dropoff_stop")
    op.execute(f"UPDATE trip_students SET pickup_stop = pickup_stop / {_STEPS}, "
               f"dropoff_stop = dropoff_stop / {_STEPS}")


def downgrade() -> None:
    op.execute(f"UPDATE trip_students SET pickup_stop = pickup_stop * {_STEPS}, "
               f"dropoff_stop = dropoff_stop * {_STEPS}")
    op.alter_column("trip_students", "pickup_stop", new_column_name="pickup_route_index")
    op.alter_column("trip_students", "dropoff_stop", new_column_name="dropoff_route_index")
