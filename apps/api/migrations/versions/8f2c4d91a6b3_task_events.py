"""task events: what changed, kept beside the comments

The console edits a task on its detail page now, and a reader needs to see who
changed the status, priority, due date, group, labels, title or description
without reading a separate audit log. ``project_task_events`` stores the field
and the two values, and the API merges these rows with the comments into one
timeline.

Existing tasks start with no history: their past edits were never recorded and
inventing them would be a fabricated fact. The first event a task gets is the
next change after this migration.

Revision ID: 8f2c4d91a6b3
Revises: c3f8a1d7e420
Create Date: 2026-12-10 01:20:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "8f2c4d91a6b3"
down_revision: Union[str, Sequence[str], None] = "c3f8a1d7e420"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "project_task_events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("task_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.String(length=128), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("from_value", sa.Text(), nullable=False),
        sa.Column("to_value", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["task_id"], ["project_tasks.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_project_task_events_task",
        "project_task_events",
        ["task_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_project_task_events_task", table_name="project_task_events")
    op.drop_table("project_task_events")
