"""Alembic 新迁移文件模板：${message}

执行 revision 命令时，Alembic 会把下方 ${...} 占位符替换为真实版本信息和操作。

Revision ID: ${up_revision}
Revises: ${down_revision | comma,n}
Create Date: ${create_date}
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
${imports if imports else ""}

revision: str = ${repr(up_revision)}
down_revision: Union[str, Sequence[str], None] = ${repr(down_revision)}
branch_labels: Union[str, Sequence[str], None] = ${repr(branch_labels)}
depends_on: Union[str, Sequence[str], None] = ${repr(depends_on)}


def upgrade() -> None:
    """应用本次结构变更。"""

    ${upgrades if upgrades else "pass"}


def downgrade() -> None:
    """撤销本次结构变更。"""

    ${downgrades if downgrades else "pass"}
