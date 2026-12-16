"""catalog: buses, routes with stops, students; trips record their route

Revision ID: 0003
Revises: 0002
"""
import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "routes",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("name", sa.Text(), nullable=False),
    )
    op.create_table(
        "route_stops",
        sa.Column("route_id", sa.Text(), sa.ForeignKey("routes.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("position", sa.Integer(), primary_key=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("lat", sa.Float(), nullable=False),
        sa.Column("lon", sa.Float(), nullable=False),
    )
    op.create_table(
        "buses",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("route_id", sa.Text(), sa.ForeignKey("routes.id", ondelete="RESTRICT")),
    )
    op.create_table(
        "students",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("route_id", sa.Text(), sa.ForeignKey("routes.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("pickup_stop", sa.Integer(), nullable=False),
        sa.Column("parent_token_hash", sa.Text(), nullable=False),
    )
    op.create_index("ix_students_route_id", "students", ["route_id"])
    # No foreign key from trips: history is a snapshot and must outlive catalog edits.
    # Trips recorded before routes existed all ran the single demo route.
    op.add_column("trips", sa.Column("route_id", sa.Text(), nullable=False, server_default="route-1"))
    op.alter_column("trips", "route_id", server_default=None)


def downgrade() -> None:
    op.drop_column("trips", "route_id")
    op.drop_index("ix_students_route_id", table_name="students")
    op.drop_table("students")
    op.drop_table("buses")
    op.drop_table("route_stops")
    op.drop_table("routes")
