"""自动化：定时计划与 Webhook 触发运行。

每次触发放入队列执行；表带 tenant_id 并启用行级安全。
Revision ID: 0008_automations
Revises: 0007_workspace_context
Create Date: 2026-12-03
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0008_automations"
down_revision: Union[str, None] = "0007_workspace_context"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE automations (
            id uuid PRIMARY KEY,
            tenant_id uuid NOT NULL,
            workspace_id uuid NOT NULL REFERENCES workspaces (id),
            owner_id uuid NOT NULL,
            name varchar(100) NOT NULL,
            runtime varchar(32) NOT NULL,
            scenario varchar(64) NOT NULL,
            prompt text NOT NULL,
            schedule varchar(100),
            enabled boolean NOT NULL DEFAULT true,
            webhook_token varchar(64) UNIQUE,
            next_run_at timestamptz,
            last_run_at timestamptz,
            last_run_id uuid,
            run_count integer NOT NULL DEFAULT 0,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute("CREATE INDEX ix_automations_tenant_enabled ON automations (tenant_id, enabled)")
    op.execute("CREATE INDEX ix_automations_tenant_id ON automations (tenant_id)")
    op.execute("ALTER TABLE automations ENABLE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY tenant_isolation ON automations "
        "USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid) "
        "WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid)"
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS automations")
