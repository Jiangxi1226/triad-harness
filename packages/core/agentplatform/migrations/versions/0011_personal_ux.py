"""个人使用易用性：模型配置分组、产物变更标记、用量与工具调用记录归属到人。

group_name 用来在切换模型时按接口来源分组；artifacts.change 记录这次运行里文件是新增还是修改；
usage_records 与 tool_calls 增加 owner_id，已有的行按所属运行的发起人回填，会话删除后这些记录仍按账号隔离。

Revision ID: 0011_personal_ux
Revises: 0010_personal_scope
Create Date: 2026-12-04
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0011_personal_ux"
down_revision: Union[str, None] = "0010_personal_scope"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("model_profiles", sa.Column("group_name", sa.String(length=100), nullable=True))
    op.add_column("artifacts", sa.Column("change", sa.String(length=16), nullable=True))
    op.add_column("usage_records", sa.Column("owner_id", sa.UUID(), nullable=True))
    op.create_index("ix_usage_records_owner_id", "usage_records", ["owner_id"])
    op.execute("UPDATE usage_records u SET owner_id = r.owner_id FROM runs r WHERE r.id = u.run_id")
    op.add_column("tool_calls", sa.Column("owner_id", sa.UUID(), nullable=True))
    op.create_index("ix_tool_calls_owner_id", "tool_calls", ["owner_id"])
    op.execute("UPDATE tool_calls t SET owner_id = r.owner_id FROM runs r WHERE r.id = t.run_id")


def downgrade() -> None:
    op.drop_index("ix_tool_calls_owner_id", table_name="tool_calls")
    op.drop_column("tool_calls", "owner_id")
    op.drop_index("ix_usage_records_owner_id", table_name="usage_records")
    op.drop_column("usage_records", "owner_id")
    op.drop_column("artifacts", "change")
    op.drop_column("model_profiles", "group_name")
