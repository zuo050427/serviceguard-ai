"""增加受控的长期用户偏好表。

Revision ID: b7e3f6a1c2d4
Revises: a4c2d9e7f1b3
Create Date: 2026-07-30
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b7e3f6a1c2d4"
down_revision: str | Sequence[str] | None = "a4c2d9e7f1b3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """创建长期偏好表及顾客、来源会话和过期时间索引。"""

    op.create_table(
        "customer_memories",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("customer_id", sa.String(length=36), nullable=False),
        sa.Column(
            "key",
            sa.Enum(
                "response_language",
                "contact_channel",
                name="memorykey",
                native_enum=False,
            ),
            nullable=False,
        ),
        sa.Column("value", sa.String(length=200), nullable=False),
        sa.Column("verified", sa.Boolean(), nullable=False),
        sa.Column("source_conversation_id", sa.String(length=36), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["customer_id"], ["customers.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["source_conversation_id"],
            ["conversations.id"],
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("customer_id", "key", name="uq_customer_memories_key"),
    )
    op.create_index(
        "ix_customer_memories_customer_expires",
        "customer_memories",
        ["customer_id", "expires_at"],
        unique=False,
    )
    op.create_index(
        "ix_customer_memories_customer_id",
        "customer_memories",
        ["customer_id"],
        unique=False,
    )
    op.create_index(
        "ix_customer_memories_expires_at",
        "customer_memories",
        ["expires_at"],
        unique=False,
    )
    op.create_index(
        "ix_customer_memories_source_conversation_id",
        "customer_memories",
        ["source_conversation_id"],
        unique=False,
    )


def downgrade() -> None:
    """删除长期偏好表。"""

    op.drop_index(
        "ix_customer_memories_source_conversation_id",
        table_name="customer_memories",
    )
    op.drop_index("ix_customer_memories_expires_at", table_name="customer_memories")
    op.drop_index("ix_customer_memories_customer_id", table_name="customer_memories")
    op.drop_index(
        "ix_customer_memories_customer_expires",
        table_name="customer_memories",
    )
    op.drop_table("customer_memories")
