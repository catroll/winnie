"""projects, groups and tasks

One project per effort. A task belongs to a project and, optionally, to a
group. A null ``group_id`` is the backlog: deleting a group returns its tasks
there instead of deleting the work. A software project uses a group as a
version; ``kind`` is only a label.

Timestamps are naive UTC. ``user_id`` is denormalised onto every row so a query
can enforce ownership without a join. There is no foreign key to ``users``,
because an auth-disabled deployment stores the local operator id, which is not
a user row.

Revision ID: a9d3c7e15b48
Revises: b7c1e4d92a30
Create Date: 2026-11-14 09:40:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "a9d3c7e15b48"
down_revision: Union[str, Sequence[str], None] = "b7c1e4d92a30"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "projects",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.String(length=128), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("projects", schema=None) as batch_op:
        batch_op.create_index(
            "ix_projects_user_updated", ["user_id", "updated_at"], unique=False
        )

    op.create_table(
        "project_groups",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.String(length=128), nullable=False),
        sa.Column("name", sa.String(length=80), nullable=False),
        sa.Column("goal", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("target_on", sa.Date(), nullable=True),
        sa.Column("shipped_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("project_groups", schema=None) as batch_op:
        batch_op.create_index(
            "ix_project_groups_project_position",
            ["project_id", "position"],
            unique=False,
        )
        batch_op.create_index("ix_project_groups_user", ["user_id"], unique=False)

    op.create_table(
        "project_tasks",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=True),
        sa.Column("user_id", sa.String(length=128), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("notes", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("priority", sa.String(length=16), nullable=False),
        sa.Column("due_on", sa.Date(), nullable=True),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["group_id"], ["project_groups.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("project_tasks", schema=None) as batch_op:
        batch_op.create_index(
            "ix_project_tasks_bucket",
            ["project_id", "group_id", "position"],
            unique=False,
        )
        batch_op.create_index("ix_project_tasks_user", ["user_id"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_project_tasks_user", table_name="project_tasks")
    op.drop_index("ix_project_tasks_bucket", table_name="project_tasks")
    op.drop_table("project_tasks")
    op.drop_index("ix_project_groups_user", table_name="project_groups")
    op.drop_index("ix_project_groups_project_position", table_name="project_groups")
    op.drop_table("project_groups")
    op.drop_index("ix_projects_user_updated", table_name="projects")
    op.drop_table("projects")
