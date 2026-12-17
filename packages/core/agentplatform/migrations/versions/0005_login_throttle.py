"""登录失败保护：按账号记录连续失败次数与锁定截止时间。

计数与锁定状态放在数据库里而不是进程内存，控制面多副本时口径一致。
Revision ID: 0005_login_throttle
Revises: 0004_tenant_settings
Create Date: 2026-12-03
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0005_login_throttle"
down_revision: Union[str, None] = "0004_tenant_settings"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE login_throttle (
            email varchar(320) PRIMARY KEY,
            failures integer NOT NULL DEFAULT 0,
            locked_until timestamptz,
            updated_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS login_throttle")
