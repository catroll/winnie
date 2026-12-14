"""project information: Markdown description, requirements, roadmap and lessons

``summary`` was a 2000-character blurb. The project page now renders the
description as Markdown and carries the three documents an agent keeps current,
so the column is renamed rather than duplicated and the new bodies are Text.
``content_updated_at`` is separate from ``updated_at``: the latter moves on any
task edit, which would make a stale plan look current.

Revision ID: 966f4b1b0fd6
Revises: 4a7d2c9e1f60
Create Date: 2026-12-14 22:45:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "966f4b1b0fd6"
down_revision: Union[str, Sequence[str], None] = "4a7d2c9e1f60"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("projects", schema=None) as batch_op:
        batch_op.alter_column(
            "summary",
            new_column_name="description",
            existing_type=sa.Text(),
            existing_nullable=False,
        )
        batch_op.add_column(
            sa.Column("requirements", sa.Text(), nullable=False, server_default="")
        )
        batch_op.add_column(
            sa.Column("roadmap", sa.Text(), nullable=False, server_default="")
        )
        batch_op.add_column(
            sa.Column("lessons", sa.Text(), nullable=False, server_default="")
        )
        batch_op.add_column(
            sa.Column("content_updated_at", sa.DateTime(timezone=True), nullable=True)
        )


def downgrade() -> None:
    with op.batch_alter_table("projects", schema=None) as batch_op:
        batch_op.drop_column("content_updated_at")
        batch_op.drop_column("lessons")
        batch_op.drop_column("roadmap")
        batch_op.drop_column("requirements")
        batch_op.alter_column(
            "description",
            new_column_name="summary",
            existing_type=sa.Text(),
            existing_nullable=False,
        )
