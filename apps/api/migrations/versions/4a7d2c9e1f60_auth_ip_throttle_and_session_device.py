"""auth: per-address throttling and the device behind a session

The credential endpoints (login, register, OIDC exchange) now share one token
bucket per client address, and a wrong password freezes that address for
1, 4, 9, 16 ... seconds. ``auth_throttles`` holds that state; one row per
address, pruned after seven quiet days.

``auth_sessions`` gains the address and User-Agent observed when the session
was issued, so the console can show which device an account is signed in from.
Existing sessions keep NULL: their device was never recorded, and inventing one
would be a fabricated fact.

Revision ID: 4a7d2c9e1f60
Revises: 8f2c4d91a6b3
Create Date: 2026-12-12 00:30:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "4a7d2c9e1f60"
down_revision: Union[str, Sequence[str], None] = "8f2c4d91a6b3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "auth_throttles",
        sa.Column("key", sa.String(length=80), nullable=False),
        sa.Column("tokens", sa.Float(), nullable=False),
        sa.Column("tokens_updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("failures", sa.Integer(), nullable=False),
        sa.Column("last_failure_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("blocked_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("key"),
    )
    with op.batch_alter_table("auth_sessions", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("ip", sa.String(length=64), nullable=True)
        )
        batch_op.add_column(
            sa.Column("user_agent", sa.String(length=512), nullable=True)
        )


def downgrade() -> None:
    with op.batch_alter_table("auth_sessions", schema=None) as batch_op:
        batch_op.drop_column("user_agent")
        batch_op.drop_column("ip")
    op.drop_table("auth_throttles")
