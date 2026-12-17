"""会话整理与审批决断：会话置顶 / 归档时间，审批记录人工采用的决断与修改后的参数。

同时把历史上「运行已结束但审批仍是待处理」的记录补成已取消。
Revision ID: 0006_session_organization
Revises: 0005_login_throttle
Create Date: 2026-12-03
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0006_session_organization"
down_revision: Union[str, None] = "0005_login_throttle"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("ALTER TABLE sessions ADD COLUMN pinned_at timestamptz")
    op.execute("ALTER TABLE sessions ADD COLUMN archived_at timestamptz")
    op.execute("CREATE INDEX ix_sessions_tenant_archived ON sessions (tenant_id, archived_at)")
    op.execute("ALTER TABLE approvals ADD COLUMN decision varchar(16)")
    op.execute("ALTER TABLE approvals ADD COLUMN edited_action jsonb")
    # 存量数据修复：所属运行已经结束的待处理审批改为已取消
    op.execute(
        """
        UPDATE approvals a
           SET status = 'cancelled', decision = 'cancelled', decided_at = now(),
               note = '所属运行已结束，审批自动关闭'
         WHERE a.status = 'pending'
           AND EXISTS (
               SELECT 1 FROM runs r
                WHERE r.id = a.run_id AND r.status IN ('done', 'error', 'rejected', 'cancelled', 'expired')
           )
        """
    )


def downgrade() -> None:
    op.execute("ALTER TABLE approvals DROP COLUMN IF EXISTS edited_action")
    op.execute("ALTER TABLE approvals DROP COLUMN IF EXISTS decision")
    op.execute("DROP INDEX IF EXISTS ix_sessions_tenant_archived")
    op.execute("ALTER TABLE sessions DROP COLUMN IF EXISTS archived_at")
    op.execute("ALTER TABLE sessions DROP COLUMN IF EXISTS pinned_at")
