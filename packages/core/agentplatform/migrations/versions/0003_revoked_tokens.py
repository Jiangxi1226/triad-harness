"""会话令牌撤销表：登出或切换租户后，旧令牌立即失效（否则无状态 JWT 在过期前仍可重放）。

Revision ID: 0003_revoked_tokens
Revises: 0002_run_counters
Create Date: 2026-12-03
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0003_revoked_tokens"
down_revision: Union[str, None] = "0002_run_counters"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE revoked_tokens (
            jti varchar(32) PRIMARY KEY,
            user_id uuid NOT NULL,
            tenant_id uuid NOT NULL,
            expires_at timestamptz NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    # 巡检按过期时间清理
    op.execute("CREATE INDEX ix_revoked_tokens_expires_at ON revoked_tokens (expires_at)")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS revoked_tokens")
