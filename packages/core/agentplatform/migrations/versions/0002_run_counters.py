"""事件计数器独立成表：事件总线只锁自己的行，不与业务事务争用 runs 行。

Revision ID: 0002_run_counters
Revises: 0001_initial
Create Date: 2026-12-03
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0002_run_counters"
down_revision: Union[str, None] = "0001_initial"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE run_counters (
            run_id uuid PRIMARY KEY,
            tenant_id uuid NOT NULL,
            event_seq integer NOT NULL DEFAULT 0,
            tool_calls integer NOT NULL DEFAULT 0,
            updated_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute("CREATE INDEX ix_run_counters_tenant_id ON run_counters (tenant_id)")
    op.execute("ALTER TABLE run_counters ENABLE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY tenant_isolation ON run_counters "
        "USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid) "
        "WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid)"
    )
    # 已有运行的历史计数回填
    op.execute(
        """
        INSERT INTO run_counters (run_id, tenant_id, event_seq, tool_calls)
        SELECT r.id, r.tenant_id, r.event_seq, r.tool_calls FROM runs r
        ON CONFLICT (run_id) DO NOTHING
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS run_counters")
