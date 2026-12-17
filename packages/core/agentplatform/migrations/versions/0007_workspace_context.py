"""工作区长期上下文：工作区说明（团队共享的 AGENTS.md）与技能（SKILL.md）。

Revision ID: 0007_workspace_context
Revises: 0006_session_organization
Create Date: 2026-12-03
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0007_workspace_context"
down_revision: Union[str, None] = "0006_session_organization"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("ALTER TABLE workspaces ADD COLUMN instructions text")
    op.execute("ALTER TABLE workspaces ADD COLUMN skills jsonb NOT NULL DEFAULT '[]'::jsonb")


def downgrade() -> None:
    op.execute("ALTER TABLE workspaces DROP COLUMN IF EXISTS skills")
    op.execute("ALTER TABLE workspaces DROP COLUMN IF EXISTS instructions")
