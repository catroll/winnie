"""task keys, labels, comments, trash and machine tokens

The board moves off a separately deployed task server, so these tables carry
what that server actually provided:

* ``projects.identifier`` and ``project_tasks.number`` make a human key
  (``H-27``); ``project_task_aliases`` keeps the older ids a title still
  carries (``H-038``) resolvable.
* ``project_labels``/``project_task_labels`` and ``project_task_comments`` hold
  the tag and evidence trail.
* ``project_tasks.deleted_at`` makes a delete recoverable for 30 days.
* ``auth_tokens`` gives a machine client a credential that is not a browser
  session and may be read-only.

Numbers are backfilled from creation order so every existing task gets one, and
the old three-level priority is folded into ``P0..P3|none``.

Revision ID: c3f8a1d7e420
Revises: a9d3c7e15b48
Create Date: 2026-12-07 23:59:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "c3f8a1d7e420"
down_revision: Union[str, Sequence[str], None] = "a9d3c7e15b48"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # A key prefix is optional per project, so the column is nullable; NULLs do
    # not collide under a unique index in SQLite or PostgreSQL.
    with op.batch_alter_table("projects", schema=None) as batch_op:
        batch_op.add_column(sa.Column("identifier", sa.String(length=8), nullable=True))
        batch_op.create_index(
            "uq_projects_user_identifier", ["user_id", "identifier"], unique=True
        )

    with op.batch_alter_table("project_tasks", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("number", sa.Integer(), nullable=False, server_default="0")
        )
        batch_op.add_column(
            sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True)
        )

    # Every task needs a number, and creation order is the only order that
    # existed before this column. The correlated count is portable across
    # SQLite and PostgreSQL.
    op.execute(
        """
        UPDATE project_tasks
        SET number = (
            SELECT COUNT(*)
            FROM project_tasks AS earlier
            WHERE earlier.project_id = project_tasks.project_id
              AND (
                earlier.created_at < project_tasks.created_at
                OR (
                  earlier.created_at = project_tasks.created_at
                  AND earlier.id <= project_tasks.id
                )
              )
        )
        """
    )

    with op.batch_alter_table("project_tasks", schema=None) as batch_op:
        batch_op.create_index(
            "uq_project_tasks_number", ["project_id", "number"], unique=True
        )

    # low/normal/high could not express the board's P0..P3 convention.
    op.execute("UPDATE project_tasks SET priority = 'P3' WHERE priority = 'low'")
    op.execute("UPDATE project_tasks SET priority = 'P1' WHERE priority = 'high'")
    op.execute("UPDATE project_tasks SET priority = 'none' WHERE priority = 'normal'")
    with op.batch_alter_table("project_tasks", schema=None) as batch_op:
        batch_op.alter_column(
            "priority",
            existing_type=sa.String(length=16),
            server_default="none",
            existing_nullable=False,
        )

    op.create_table(
        "project_labels",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.String(length=128), nullable=False),
        sa.Column("name", sa.String(length=40), nullable=False),
        sa.Column("color", sa.String(length=7), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "name", name="uq_project_labels_user_name"),
    )
    op.create_index("ix_project_labels_user", "project_labels", ["user_id"])

    op.create_table(
        "project_task_labels",
        sa.Column("task_id", sa.Uuid(), nullable=False),
        sa.Column("label_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(["task_id"], ["project_tasks.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["label_id"], ["project_labels.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("task_id", "label_id"),
    )

    op.create_table(
        "project_task_comments",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("task_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.String(length=128), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["task_id"], ["project_tasks.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_project_task_comments_task", "project_task_comments", ["task_id", "created_at"]
    )

    op.create_table(
        "project_task_aliases",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("alias", sa.String(length=24), nullable=False),
        sa.Column("task_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["task_id"], ["project_tasks.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("project_id", "alias", name="uq_project_task_aliases"),
    )

    op.create_table(
        "auth_tokens",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=80), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("scope", sa.String(length=8), nullable=False, server_default="write"),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_auth_tokens_user_id", "auth_tokens", ["user_id"])
    op.create_index("ix_auth_tokens_token_hash", "auth_tokens", ["token_hash"], unique=True)


def downgrade() -> None:
    op.drop_index("ix_auth_tokens_token_hash", table_name="auth_tokens")
    op.drop_index("ix_auth_tokens_user_id", table_name="auth_tokens")
    op.drop_table("auth_tokens")

    op.drop_table("project_task_aliases")

    op.drop_index("ix_project_task_comments_task", table_name="project_task_comments")
    op.drop_table("project_task_comments")

    op.drop_table("project_task_labels")

    op.drop_index("ix_project_labels_user", table_name="project_labels")
    op.drop_table("project_labels")

    with op.batch_alter_table("project_tasks", schema=None) as batch_op:
        batch_op.alter_column(
            "priority",
            existing_type=sa.String(length=16),
            server_default=None,
            existing_nullable=False,
        )
    op.execute("UPDATE project_tasks SET priority = 'low' WHERE priority = 'P3'")
    op.execute("UPDATE project_tasks SET priority = 'high' WHERE priority = 'P1'")
    op.execute("UPDATE project_tasks SET priority = 'normal' WHERE priority = 'none'")

    with op.batch_alter_table("project_tasks", schema=None) as batch_op:
        batch_op.drop_index("uq_project_tasks_number")
        batch_op.drop_column("deleted_at")
        batch_op.drop_column("number")

    with op.batch_alter_table("projects", schema=None) as batch_op:
        batch_op.drop_index("uq_projects_user_identifier")
        batch_op.drop_column("identifier")
