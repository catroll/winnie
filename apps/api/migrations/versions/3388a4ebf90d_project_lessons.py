"""project lessons: one document per lesson, like ~/.agents/lessons

The `projects.lessons` column held a bullet list of one-line triggers. Project
lessons are files: one lesson per file, a stable file stem, and the full text.
This migration creates `project_lessons` and turns each existing bullet into a
row. The body starts as the bullet (so nothing is lost if the follow-up import
does not run); `scripts/import-project-lessons.py` replaces it with the full
file recovered from the `.agents` history.

Revision ID: 3388a4ebf90d
Revises: 506267c2022f
Create Date: 2026-12-15 01:30:00.000000

"""
import hashlib
import re
import uuid
from datetime import datetime, timezone
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "3388a4ebf90d"
down_revision: Union[str, Sequence[str], None] = "506267c2022f"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# The bullet lines end with the source file in Chinese or ASCII parentheses.
SOURCE = re.compile(
    r"[（(]\s*`?([A-Za-z0-9][A-Za-z0-9._-]*\.md)`?\s*[）)]\s*$"
)

PROJECTS = sa.table(
    "projects",
    sa.column("id", sa.Uuid()),
    sa.column("user_id", sa.String()),
    sa.column("lessons", sa.Text()),
    sa.column("content_updated_at", sa.DateTime(timezone=True)),
    sa.column("updated_at", sa.DateTime(timezone=True)),
)
LESSONS = sa.table(
    "project_lessons",
    sa.column("id", sa.Uuid()),
    sa.column("project_id", sa.Uuid()),
    sa.column("user_id", sa.String()),
    sa.column("slug", sa.String()),
    sa.column("title", sa.String()),
    sa.column("body", sa.Text()),
    sa.column("created_at", sa.DateTime(timezone=True)),
    sa.column("updated_at", sa.DateTime(timezone=True)),
)


def _title(text: str) -> str:
    return text.strip()[:200] or "Untitled lesson"


def _date(moment: datetime | None) -> str:
    return (moment or datetime.now(timezone.utc)).strftime("%Y%m%d")


def upgrade() -> None:
    op.create_table(
        "project_lessons",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.String(length=128), nullable=False),
        sa.Column("slug", sa.String(length=120), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "project_id", "slug", name="uq_project_lessons_project_slug"
        ),
    )
    op.create_index("ix_project_lessons_user", "project_lessons", ["user_id"])

    bind = op.get_bind()
    rows = bind.execute(
        sa.select(
            PROJECTS.c.id,
            PROJECTS.c.user_id,
            PROJECTS.c.lessons,
            PROJECTS.c.content_updated_at,
            PROJECTS.c.updated_at,
        ).where(PROJECTS.c.lessons != "")
    ).fetchall()
    for project_id, user_id, text, content_at, updated_at in rows:
        moment = content_at or updated_at
        seen: set[str] = set()
        for raw in text.splitlines():
            if not raw.startswith("- "):
                continue
            line = raw[2:].strip()
            if not line:
                continue
            match = SOURCE.search(line)
            if match:
                slug = match.group(1)[:-3]
                title = _title(line[: match.start()])
            else:
                digest = hashlib.sha1(
                    f"{project_id}:{line}".encode("utf-8")
                ).hexdigest()[:8]
                slug = f"{_date(moment)}-{digest}"
                title = _title(line)
            base = slug
            suffix = 2
            while slug.casefold() in seen:
                slug = f"{base}-{suffix}"
                suffix += 1
            seen.add(slug.casefold())
            bind.execute(
                LESSONS.insert().values(
                    id=uuid.uuid4(),
                    project_id=project_id,
                    user_id=user_id,
                    slug=slug,
                    title=title,
                    body=line,
                    created_at=moment,
                    updated_at=moment,
                )
            )

    with op.batch_alter_table("projects", schema=None) as batch_op:
        batch_op.drop_column("lessons")


def downgrade() -> None:
    with op.batch_alter_table("projects", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("lessons", sa.Text(), nullable=False, server_default="")
        )

    bind = op.get_bind()
    project_ids = [
        row[0] for row in bind.execute(sa.select(PROJECTS.c.id)).fetchall()
    ]
    for project_id in project_ids:
        rows = bind.execute(
            sa.select(LESSONS.c.title, LESSONS.c.slug)
            .where(LESSONS.c.project_id == project_id)
            .order_by(LESSONS.c.slug)
        ).fetchall()
        lines = [f"- {title}（`{slug}.md`）" for title, slug in rows]
        if lines:
            bind.execute(
                PROJECTS.update()
                .where(PROJECTS.c.id == project_id)
                .values(lessons="\n".join(lines))
            )

    op.drop_index("ix_project_lessons_user", table_name="project_lessons")
    op.drop_table("project_lessons")
