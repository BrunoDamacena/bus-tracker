"""guardian accounts replace per-student parent tokens

Revision ID: 0005
Revises: 0004

Downgrade cannot restore the old secrets: the columns come back holding an empty digest, so
no old token verifies and parents must be re-issued credentials.
"""
import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "guardians",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("email", sa.Text(), nullable=False, unique=True),
        sa.Column("password_hash", sa.Text(), nullable=False),
    )
    op.create_table(
        "guardian_students",
        sa.Column("guardian_id", sa.Text(),
                  sa.ForeignKey("guardians.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("student_id", sa.Text(),
                  sa.ForeignKey("students.id", ondelete="CASCADE"), primary_key=True),
    )
    op.create_index("ix_guardian_students_student", "guardian_students", ["student_id"])
    op.drop_column("students", "parent_token_hash")
    op.drop_column("trip_students", "parent_token_hash")


def downgrade() -> None:
    for table in ("trip_students", "students"):
        op.add_column(
            table, sa.Column("parent_token_hash", sa.Text(), nullable=False, server_default="")
        )
        op.alter_column(table, "parent_token_hash", server_default=None)
    op.drop_index("ix_guardian_students_student", table_name="guardian_students")
    op.drop_table("guardian_students")
    op.drop_table("guardians")
