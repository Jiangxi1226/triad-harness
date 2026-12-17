"""个人应用范围裁剪：删除只为上线保留的表与列。

删掉 Casbin 策略表、登录失败锁定表、通知表、租户模型网关密钥表，以及 OIDC 账号列和审计哈希链的两列。
会话、运行、产物与模型配置不受影响。
Revision ID: 0010_personal_scope
Revises: 0009_model_profiles
Create Date: 2026-12-03
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0010_personal_scope"
down_revision: Union[str, None] = "0009_model_profiles"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("DROP TABLE IF EXISTS casbin_rule")
    op.execute("DROP TABLE IF EXISTS login_throttle")
    op.execute("DROP TABLE IF EXISTS notifications")
    op.execute("DROP TABLE IF EXISTS tenant_settings")
    op.execute("ALTER TABLE users DROP COLUMN IF EXISTS oid_subject")
    op.execute("ALTER TABLE audit_log DROP COLUMN IF EXISTS prev_hash")
    op.execute("ALTER TABLE audit_log DROP COLUMN IF EXISTS hash")


def downgrade() -> None:
    raise RuntimeError("0010 删除的数据无法重建，不支持回滚；需要回退时请从迁移前的数据库备份恢复")
