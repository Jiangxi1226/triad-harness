"""可选的模型配置：发起运行时可选用，支持在多个模型之间切换。

密钥加密保存；表带 tenant_id 并启用行级安全。
Revision ID: 0009_model_profiles
Revises: 0008_automations
Create Date: 2026-12-03
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0009_model_profiles"
down_revision: Union[str, None] = "0008_automations"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE model_profiles (
            id uuid PRIMARY KEY,
            tenant_id uuid NOT NULL,
            name varchar(100) NOT NULL,
            protocol varchar(16) NOT NULL,
            base_url text NOT NULL,
            model varchar(200) NOT NULL,
            api_key_encrypted text NOT NULL,
            api_key_hint varchar(16),
            price_input_per_1m numeric(14, 6) NOT NULL DEFAULT 0,
            price_output_per_1m numeric(14, 6) NOT NULL DEFAULT 0,
            enabled boolean NOT NULL DEFAULT true,
            is_default boolean NOT NULL DEFAULT false,
            last_check_at timestamptz,
            last_check_ok boolean,
            last_check_message varchar(300),
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_model_profiles_tenant_name UNIQUE (tenant_id, name)
        )
        """
    )
    op.execute("CREATE INDEX ix_model_profiles_tenant_id ON model_profiles (tenant_id)")
    op.execute("ALTER TABLE model_profiles ENABLE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY tenant_isolation ON model_profiles "
        "USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid) "
        "WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid)"
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS model_profiles")
