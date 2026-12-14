"""project memos: a list of documents instead of one project column

A memo is working memory an agent may write on its own, and a project can have
several. One `projects.memo` column could not express that: the console had to
render a single body and there was no title or per-memo timestamp. Move the
existing column into rows of `project_memos`, one document per project that had
content, then drop the column.

Revision ID: 506267c2022f
Revises: b7962f922ae7
Create Date: 2026-12-15 01:05:00.000000

"""
import uuid
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "506267c2022f"
down_revision: Union[str, Sequence[str], None] = "b7962f922ae7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

PROJECTS = sa.table(
    "projects",
    sa.column("id", sa.Uuid()),
    sa.column("user_id", sa.String()),
    sa.column("memo", sa.Text()),
    sa.column("content_updated_at", sa.DateTime(timezone=True)),
    sa.column("updated_at", sa.DateTime(timezone=True)),
)
MEMOS = sa.table(
    "project_memos",
    sa.column("id", sa.Uuid()),
    sa.column("project_id", sa.Uuid()),
    sa.column("user_id", sa.String()),
    sa.column("title", sa.String()),
    sa.column("body", sa.Text()),
    sa.column("created_at", sa.DateTime(timezone=True)),
    sa.column("updated_at", sa.DateTime(timezone=True)),
)


def upgrade() -> None:
    op.create_table(
        "project_memos",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.String(length=128), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_project_memos_project_updated",
        "project_memos",
        ["project_id", "updated_at"],
    )
    op.create_index("ix_project_memos_user", "project_memos", ["user_id"])

    bind = op.get_bind()
    rows = bind.execute(
        sa.select(
            PROJECTS.c.id,
            PROJECTS.c.user_id,
            PROJECTS.c.memo,
            PROJECTS.c.content_updated_at,
            PROJECTS.c.updated_at,
        ).where(PROJECTS.c.memo != "")
    ).fetchall()
    for project_id, user_id, body, content_at, updated_at in rows:
        moment = content_at or updated_at
        bind.execute(
            MEMOS.insert().values(
                id=uuid.uuid4(),
                project_id=project_id,
                user_id=user_id,
                title="项目备忘",
                body=body,
                created_at=moment,
                updated_at=moment,
            )
        )

    with op.batch_alter_table("projects", schema=None) as batch_op:
        batch_op.drop_column("memo")


def downgrade() -> None:
    with op.batch_alter_table("projects", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("memo", sa.Text(), nullable=False, server_default="")
        )

    bind = op.get_bind()
    rows = bind.execute(
        sa.select(MEMOS.c.project_id, MEMOS.c.body).order_by(
            MEMOS.c.updated_at.asc()
        )
    ).fetchall()
    latest: dict[uuid.UUID, str] = {}
    for project_id, body in rows:
        latest[project_id] = body
    for project_id, body in latest.items():
        bind.execute(
            PROJECTS.update()
            .where(PROJECTS.c.id == project_id)
            .values(memo=body)
        )

    op.drop_index("ix_project_memos_user", table_name="project_memos")
    op.drop_index(
        "ix_project_memos_project_updated", table_name="project_memos"
    )
    op.drop_table("project_memos")
