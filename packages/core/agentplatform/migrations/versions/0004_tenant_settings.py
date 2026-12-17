"""租户级模型密钥：每个租户可以配置自己的模型网关密钥（例如 LiteLLM 为该租户签发的虚拟密钥）。

密钥加密后放在独立的租户表并启用行级安全：控制面以租户身份写入，只能改到自己这一行。
Revision ID: 0004_tenant_settings
Revises: 0003_revoked_tokens
Create Date: 2026-12-03
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0004_tenant_settings"
down_revision: Union[str, None] = "0003_revoked_tokens"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE tenant_settings (
            tenant_id uuid PRIMARY KEY REFERENCES tenants (id),
            llm_key_encrypted text,
            llm_key_updated_at timestamptz
        )
        """
    )
    op.execute("ALTER TABLE tenant_settings ENABLE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY tenant_isolation ON tenant_settings "
        "USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid) "
        "WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid)"
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS tenant_settings")
