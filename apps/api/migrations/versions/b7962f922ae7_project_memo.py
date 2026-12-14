"""project memo: agent working memory beside the board

The four existing bodies cover what the project is, what it must do, where it
is going and what it learned. A memo is the fifth body for context that cannot
live in the project repository (machine-local notes, external links, open
questions, investigation context). It is Markdown like the rest and is written
by agents on their own initiative.

Revision ID: b7962f922ae7
Revises: 966f4b1b0fd6
Create Date: 2026-12-15 00:50:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "b7962f922ae7"
down_revision: Union[str, Sequence[str], None] = "966f4b1b0fd6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("projects", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("memo", sa.Text(), nullable=False, server_default="")
        )


def downgrade() -> None:
    with op.batch_alter_table("projects", schema=None) as batch_op:
        batch_op.drop_column("memo")
