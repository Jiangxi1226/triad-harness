"""用量记录增加缓存命中 token：按官方价把缓存命中的输入按 20% 计费。

Revision ID: 0014_usage_cache_tokens
Revises: 0013_blueprint
Create Date: 2026-12-19
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0014_usage_cache_tokens"
down_revision: Union[str, None] = "0013_blueprint"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "usage_records",
        sa.Column("cache_read_tokens", sa.Integer(), nullable=False, server_default="0"),
    )


def downgrade() -> None:
    op.drop_column("usage_records", "cache_read_tokens")
