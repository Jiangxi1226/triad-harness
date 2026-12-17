"""Harness 蓝图治理：Hook、策略、技能、记忆、评估、Trace 的持久化。

表带 tenant_id 并启用行级安全。
Revision ID: 0013_blueprint
Revises: 0012_model_price_factor
Create Date: 2026-12-17
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0013_blueprint"
down_revision: Union[str, None] = "0012_model_price_factor"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE blueprint_items (
            id uuid PRIMARY KEY,
            tenant_id uuid NOT NULL,
            kind varchar(32) NOT NULL,
            name varchar(200) NOT NULL,
            enabled boolean NOT NULL DEFAULT true,
            data jsonb NOT NULL DEFAULT '{}'::jsonb,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_blueprint_items_tenant_kind_name UNIQUE (tenant_id, kind, name)
        )
        """
    )
    op.execute("CREATE INDEX ix_blueprint_items_tenant_id ON blueprint_items (tenant_id)")
    op.execute("CREATE INDEX ix_blueprint_items_tenant_kind ON blueprint_items (tenant_id, kind)")
    op.execute("ALTER TABLE blueprint_items ENABLE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY tenant_isolation ON blueprint_items "
        "USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid) "
        "WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid)"
    )

    op.execute(
        """
        CREATE TABLE harness_logs (
            id bigserial PRIMARY KEY,
            tenant_id uuid NOT NULL,
            category varchar(32) NOT NULL,
            run_id uuid,
            session_id uuid,
            name varchar(200) NOT NULL DEFAULT '',
            event varchar(64) NOT NULL DEFAULT '',
            decision varchar(32) NOT NULL DEFAULT '',
            reason text NOT NULL DEFAULT '',
            detail jsonb NOT NULL DEFAULT '{}'::jsonb,
            ts timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute("CREATE INDEX ix_harness_logs_tenant_id ON harness_logs (tenant_id)")
    op.execute("CREATE INDEX ix_harness_logs_tenant_category_ts ON harness_logs (tenant_id, category, ts)")
    op.execute("CREATE INDEX ix_harness_logs_tenant_run ON harness_logs (tenant_id, run_id)")
    op.execute("ALTER TABLE harness_logs ENABLE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY tenant_isolation ON harness_logs "
        "USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid) "
        "WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid)"
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS harness_logs")
    op.execute("DROP TABLE IF EXISTS blueprint_items")
