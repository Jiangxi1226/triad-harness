"""模型计费倍率：按公开单价标注每个模型相对通义千问 Max 的消耗倍数。

price_factor 只用于展示（模型列表与切换器里的「×0.12」），不参与费用计算，
费用仍按 price_input_per_1m / price_output_per_1m 记为美元。

Revision ID: 0012_model_price_factor
Revises: 0011_personal_ux
Create Date: 2026-12-04
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0012_model_price_factor"
down_revision: Union[str, None] = "0011_personal_ux"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("model_profiles", sa.Column("price_factor", sa.Numeric(10, 4), nullable=True))


def downgrade() -> None:
    op.drop_column("model_profiles", "price_factor")
