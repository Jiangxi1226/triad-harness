"""Alembic 迁移入口（以编程方式调用，不依赖 alembic.ini 的路径约定）。

    from agentplatform.migrations import upgrade_to_head, ensure_partitions, grant_privileges
    upgrade_to_head(admin_url)
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text

MIGRATION_DIR = Path(__file__).resolve().parent


def _config(admin_url: str) -> Config:
    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATION_DIR))
    cfg.set_main_option("sqlalchemy.url", admin_url)
    return cfg


def upgrade_to_head(admin_url: str) -> None:
    command.upgrade(_config(admin_url), "head")


def downgrade_base(admin_url: str) -> None:
    command.downgrade(_config(admin_url), "base")


def revision(admin_url: str) -> str | None:
    engine = create_engine(admin_url)
    try:
        with engine.connect() as conn:
            return conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one_or_none()
    finally:
        engine.dispose()


def ensure_partitions(admin_url: str, months_ahead: int = 6) -> list[str]:
    """为 run_events 预建月度分区（从上月到 N 个月后），幂等。"""
    created: list[str] = []
    engine = create_engine(admin_url)
    try:
        with engine.begin() as conn:
            now = datetime.now(timezone.utc).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
            year, month = now.year, now.month - 1
            for _ in range(months_ahead + 2):
                month += 1
                if month > 12:
                    year, month = year + 1, 1
                start = datetime(year, month, 1, tzinfo=timezone.utc)
                ny, nm = (year + 1, 1) if month == 12 else (year, month + 1)
                end = datetime(ny, nm, 1, tzinfo=timezone.utc)
                name = f"run_events_{year:04d}_{month:02d}"
                exists = conn.execute(
                    text("SELECT to_regclass(:n)"), {"n": f"public.{name}"}
                ).scalar_one()
                if not exists:
                    # 边界是程序生成的日期字面量，不涉及用户输入
                    conn.execute(
                        text(
                            f"CREATE TABLE {name} PARTITION OF run_events "
                            f"FOR VALUES FROM ('{start.isoformat()}') TO ('{end.isoformat()}')"
                        )
                    )
                    created.append(name)
    finally:
        engine.dispose()
    return created


def grant_privileges(admin_url: str, app_role: str) -> None:
    """把 public schema 的读写权限授予运行账号（迁移账号是表所有者，负责结构变更）。"""
    engine = create_engine(admin_url)
    statements = [
        f"GRANT USAGE ON SCHEMA public TO {app_role}",
        f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {app_role}",
        f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {app_role}",
        f"ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {app_role}",
        f"ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO {app_role}",
    ]
    try:
        with engine.begin() as conn:
            for stmt in statements:
                conn.execute(text(stmt))
    finally:
        engine.dispose()
