"""数据库接入：引擎工厂、租户上下文与行级安全会话。"""

from __future__ import annotations

import contextvars
import threading
from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from .config import get_settings

_tenant_ctx: contextvars.ContextVar[str | None] = contextvars.ContextVar("app_tenant_id", default=None)
_lock = threading.Lock()
_engines: dict[str, Engine] = {}

RLS_GUC = "app.tenant_id"


def set_current_tenant(tenant_id: str | None) -> contextvars.Token[str | None]:
    return _tenant_ctx.set(str(tenant_id) if tenant_id else None)


def reset_current_tenant(token: contextvars.Token[str | None]) -> None:
    _tenant_ctx.reset(token)


def get_current_tenant() -> str | None:
    return _tenant_ctx.get()


@contextmanager
def tenant_scope(tenant_id: str) -> Iterator[None]:
    """在当前上下文里绑定租户：之后每个事务开始时都会写入行级安全变量。"""
    token = set_current_tenant(tenant_id)
    try:
        yield
    finally:
        reset_current_tenant(token)


def make_engine(url: str, pool_size: int = 8) -> Engine:
    engine = create_engine(
        url, pool_pre_ping=True, pool_size=pool_size, max_overflow=pool_size, pool_recycle=1800,
        connect_args={"options": "-c timezone=UTC"},  # 会话时区在连接建立时就固定为 UTC
    )

    @event.listens_for(engine, "connect")
    def _on_connect(dbapi_conn, _record) -> None:  # noqa: ANN001
        with dbapi_conn.cursor() as cur:
            cur.execute("SET TIME ZONE 'UTC'")

    @event.listens_for(engine, "begin")
    def _on_begin(conn) -> None:  # noqa: ANN001
        tenant = _tenant_ctx.get()
        if tenant:
            conn.exec_driver_sql("SELECT set_config(%s, %s, true)", (RLS_GUC, tenant))

    return engine


def get_engine() -> Engine:
    key = "app"
    with _lock:
        if key not in _engines:
            _engines[key] = make_engine(get_settings().database_url, get_settings().db_pool_size)
        return _engines[key]


def get_admin_engine() -> Engine:
    key = "admin"
    with _lock:
        if key not in _engines:
            _engines[key] = make_engine(get_settings().database_admin_url, max(2, get_settings().db_pool_size // 2))
        return _engines[key]


def dispose_engines() -> None:
    with _lock:
        for engine in _engines.values():
            engine.dispose()
        _engines.clear()


@contextmanager
def db_session(admin: bool = False) -> Iterator[Session]:
    """同步会话（FastAPI 线程池 / Worker 线程内使用），成功即提交。"""
    engine = get_admin_engine() if admin else get_engine()
    with Session(engine, expire_on_commit=False) as session:
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
