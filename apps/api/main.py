"""控制面应用工厂。"""

from __future__ import annotations

import logging
import time
import uuid
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from agentplatform import __version__
from agentplatform.config import get_settings
from agentplatform.db import dispose_engines
from agentplatform.queue import get_queue_app

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    from agentplatform.migrations import ensure_partitions

    ensure_partitions(settings.database_admin_url, months_ahead=6)
    app.state.queue = get_queue_app()
    app.state.queue.open()  # 同步连接池，供入队使用
    logger.info("控制面就绪：profile=%s sandbox=%s", settings.profile.value, settings.sandbox_backend.value)
    try:
        yield
    finally:
        try:
            app.state.queue.close()
        except Exception:  # noqa: BLE001
            pass
        dispose_engines()


def create_app() -> FastAPI:
    settings = get_settings()

    # 接口文档只在 dev 档（或显式开启时）暴露：single 档不对外公开 API 结构
    app = FastAPI(title=settings.app_name, version=__version__, lifespan=lifespan,
                  docs_url="/v1/docs" if settings.docs_enabled else None,
                  openapi_url="/openapi.json" if settings.docs_enabled else None, redoc_url=None)

    @app.middleware("http")
    async def context_middleware(request: Request, call_next):  # noqa: ANN001, RUF029
        request_id = request.headers.get("x-request-id") or uuid.uuid4().hex[:16]
        request.state.request_id = request_id
        started = time.monotonic()
        try:
            response = await call_next(request)
        except Exception:  # noqa: BLE001 - 中间件层未捕获的异常统一成 500
            logger.exception("未处理异常 %s %s", request.method, request.url.path)
            response = JSONResponse({"error": {"code": "internal_error", "message": "服务内部错误", "request_id": request_id}}, status_code=500)
        elapsed = time.monotonic() - started
        response.headers["X-Request-ID"] = request_id
        response.headers["X-Process-Time-Ms"] = str(int(elapsed * 1000))
        if request.url.path.startswith("/v1/") and not request.url.path.startswith("/v1/auth"):
            response.headers["Cache-Control"] = "no-store"
        return response

    app.add_middleware(
        CORSMiddleware, allow_origins=settings.allowed_origins, allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "Authorization", "X-CSRF-Token", "X-Request-ID", "Idempotency-Key", "Last-Event-ID"],
        expose_headers=["X-Request-ID", "X-Artifact-SHA256"],
    )

    from .deps import ApiError

    @app.exception_handler(ApiError)
    async def api_error_handler(request: Request, exc: ApiError) -> JSONResponse:
        headers = {"X-Request-ID": getattr(request.state, "request_id", "")}
        if exc.status == 401:
            headers["WWW-Authenticate"] = "Bearer"
        return JSONResponse(exc.body(getattr(request.state, "request_id", None)), status_code=exc.status, headers=headers)

    @app.exception_handler(RequestValidationError)
    async def validation_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
        return JSONResponse({"error": {"code": "validation_error", "message": "请求参数不合法",
                                       "request_id": getattr(request.state, "request_id", None), "details": exc.errors()[:20]}},
                            status_code=400)

    @app.exception_handler(StarletteHTTPException)
    async def http_error_handler(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = {404: "not_found", 403: "forbidden", 401: "unauthorized", 405: "validation_error", 413: "validation_error"}.get(exc.status_code, "error")
        return JSONResponse({"error": {"code": code, "message": str(exc.detail),
                                       "request_id": getattr(request.state, "request_id", None)}}, status_code=exc.status_code)

    @app.exception_handler(Exception)
    async def unhandled(request: Request, exc: Exception) -> JSONResponse:
        logger.exception("未处理异常：%s", exc)
        return JSONResponse({"error": {"code": "internal_error", "message": "服务内部错误",
                                       "request_id": getattr(request.state, "request_id", None)}}, status_code=500)

    from .routes_admin import router as admin_router
    from .routes_approvals import router as approvals_router
    from .routes_auth import router as auth_router
    from .routes_automations import router as automations_router
    from .routes_blueprint import router as blueprint_router
    from .routes_harness import router as harness_router
    from .routes_models import router as models_router
    from .routes_runs import router as runs_router

    app.include_router(auth_router)
    app.include_router(runs_router)
    app.include_router(harness_router)
    app.include_router(blueprint_router)
    app.include_router(approvals_router)
    app.include_router(automations_router)
    app.include_router(models_router)
    app.include_router(admin_router)

    @app.get("/", include_in_schema=False)
    def root() -> dict[str, str]:
        payload = {"service": settings.app_name, "version": __version__, "health": "/v1/healthz"}
        if settings.docs_enabled:
            payload["docs"] = "/v1/docs"
        return payload

    return app


app = create_app()
