"""运维命令行：python -m apps.api <command>

  db-setup       迁移到最新 + 事件分区 + 队列表 + 检查点表 + 行级安全授权（幂等，启动前执行）
  store-setup    对象存储就绪：本地目录模式返回目录；S3 模式建桶并验证读写（--bucket 可追加其他桶）
  seed           写入演示租户与账号（仅 dev / single 档）
  create-tenant  新建租户与首个管理员
  create-user    新建账号并加入租户
  genkey         生成模型密钥加密用的数据密钥（PLATFORM_SECRET_ENCRYPTION_KEY）
  check          依赖就绪检查（数据库 / 队列 / 对象存储 / 模型出口 / MCP 网关）

口令类参数留空时会交互式输入，不留在 shell 历史与进程列表里。
"""

from __future__ import annotations

import argparse
import getpass
import json
import re
import sys
from urllib.parse import urlsplit

from agentplatform.config import ObjectStoreBackend, get_settings
from agentplatform.security import hash_password
from agentplatform.secrets import generate_data_key

DEMO_ACCOUNTS = (
    ("admin@example.com", "平台管理员", "admin"),
    ("approver@example.com", "审批人", "approver"),
    ("member@example.com", "成员", "member"),
    ("viewer@example.com", "只读用户", "viewer"),
)
DEMO_PASSWORD = "88888888"
TENANT_SLUG = re.compile(r"[a-z0-9][a-z0-9-]{1,63}")


def _admin_role() -> str:
    return urlsplit(get_settings().database_url).username or "agent_app"


def _password_or_prompt(password: str | None) -> str:
    """口令缺失时交互式输入，不留在 shell 历史与进程列表里。"""
    if password:
        return password
    first = getpass.getpass("口令（输入不回显）：")
    if getpass.getpass("再输入一次：") != first:
        raise SystemExit("两次输入的口令不一致")
    return first


def db_setup() -> dict:
    from agentplatform.migrations import ensure_partitions, grant_privileges, revision, upgrade_to_head

    settings = get_settings()
    admin = settings.database_admin_url
    upgrade_to_head(admin)
    partitions = ensure_partitions(admin, months_ahead=6)
    from agentplatform.queue import apply_queue_schema

    apply_queue_schema()
    import psycopg
    from langgraph.checkpoint.postgres import PostgresSaver

    with psycopg.connect(settings.psycopg_dsn(admin=True), autocommit=True) as conn:
        PostgresSaver(conn).setup()
    grant_privileges(admin, _admin_role())
    return {"revision": revision(admin), "partitions": len(partitions), "role": _admin_role()}


def seed(tenant_slug: str = "acme", tenant_name: str = "示例租户") -> dict:
    from agentplatform import repo
    from agentplatform.db import db_session

    created = []
    with db_session(admin=True) as db:
        from agentplatform.models import Tenant

        tenant = db.query(Tenant).filter(Tenant.slug == tenant_slug).first()
        if tenant is None:
            tenant, _workspace = repo.create_tenant(db, slug=tenant_slug, name=tenant_name)
        user = repo.find_user_by_email(db, DEMO_ACCOUNTS[0][0])
        if user is None:
            for email, name, role in DEMO_ACCOUNTS:
                u = repo.create_user(db, email=email, display_name=name, password_hash=hash_password(DEMO_PASSWORD))
                repo.add_membership(db, tenant_id=tenant.id, user_id=u.id, role=role)
                created.append(email)
    return {"tenant": tenant_slug, "created": created, "password": DEMO_PASSWORD if created else None}


def create_tenant(slug: str, name: str, admin_email: str, admin_name: str | None, password: str | None) -> dict:
    """新建租户（默认工作区、预算）并指定首个管理员。管理员账号已存在时只补管理员成员关系，不改它的口令。"""
    from agentplatform import repo
    from agentplatform.db import db_session
    from agentplatform.models import Tenant

    if not TENANT_SLUG.fullmatch(slug):
        raise SystemExit("租户 slug 只能由小写字母、数字与连字符组成，2 到 64 位")
    admin_email = admin_email.strip().lower()
    if "@" not in admin_email:
        raise SystemExit("管理员邮箱格式不正确")
    password = _password_or_prompt(password)
    with db_session(admin=True) as db:
        if db.query(Tenant).filter(Tenant.slug == slug).first() is not None:
            raise SystemExit(f"租户已存在：{slug}")
        tenant, _workspace = repo.create_tenant(db, slug=slug, name=name)
        user = repo.find_user_by_email(db, admin_email)
        created = user is None
        if user is None:
            user = repo.create_user(
                db, email=admin_email, display_name=admin_name or admin_email.split("@")[0], password_hash=hash_password(password),
            )
        repo.add_membership(db, tenant_id=tenant.id, user_id=user.id, role="admin")
    return {"tenant": slug, "tenant_id": str(tenant.id), "admin": admin_email, "admin_created": created}


def create_user(email: str, display_name: str, password: str | None, tenant_slug: str, role: str) -> dict:
    from agentplatform import repo
    from agentplatform.db import db_session
    from agentplatform.models import Tenant

    with db_session(admin=True) as db:
        tenant = db.query(Tenant).filter(Tenant.slug == tenant_slug).first()
        if tenant is None:
            raise SystemExit(f"租户不存在：{tenant_slug}")
        user = repo.find_user_by_email(db, email)
        if user is None:
            user = repo.create_user(
                db, email=email, display_name=display_name, password_hash=hash_password(_password_or_prompt(password))
            )
        repo.add_membership(db, tenant_id=tenant.id, user_id=user.id, role=role)
    return {"email": email, "tenant": tenant_slug, "role": role}


def store_setup(extra_buckets: list[str] | None = None) -> dict:
    """对象存储就绪检查：本地目录模式返回目录；S3 模式创建缺失的桶并验证读写。"""
    settings = get_settings()
    if settings.object_store_backend == ObjectStoreBackend.fs:
        return {"backend": "fs", "dir": str(settings.fs_root)}
    import boto3
    from botocore.config import Config

    from agentplatform.storage import build_store

    store = build_store()

    client = boto3.client(
        "s3", endpoint_url=settings.s3_endpoint, region_name=settings.s3_region,
        aws_access_key_id=settings.s3_access_key, aws_secret_access_key=settings.s3_secret_key,
        config=Config(signature_version="s3v4", s3={"addressing_style": "path"}, retries={"max_attempts": 5}),
    )
    buckets = [b["Name"] for b in client.list_buckets().get("Buckets", [])]
    created = []
    for bucket in dict.fromkeys([settings.s3_bucket, *(extra_buckets or [])]):
        if bucket not in buckets:
            client.create_bucket(Bucket=bucket)
            created.append(bucket)
    store.put_bytes(".setup-check", b"ok", "text/plain")
    if store.get_bytes(".setup-check") != b"ok":
        raise SystemExit("对象存储读写校验失败")
    store.delete(".setup-check")
    return {"bucket": settings.s3_bucket, "created": created, "endpoint": settings.s3_endpoint, "backend": type(store).__name__}


def check() -> dict:
    import httpx
    from sqlalchemy import text

    from agentplatform.db import get_admin_engine, get_engine
    from agentplatform.migrations import revision
    from agentplatform.storage import build_store

    settings = get_settings()
    report: dict = {"profile": settings.profile.value, "ok": True}

    def ok(name: str, fn) -> None:  # noqa: ANN001
        try:
            report[name] = fn()
        except Exception as exc:  # noqa: BLE001
            report[name] = f"FAIL: {type(exc).__name__}: {exc}"
            report["ok"] = False

    ok("database", lambda: (get_engine().connect().execute(text("select 1")).scalar(), "runtime role ok")[1])
    ok("migration", lambda: revision(settings.database_admin_url))
    ok("queue_jobs", lambda: get_admin_engine().connect().execute(text("select count(*) from procrastinate_jobs")).scalar())
    ok("object_store", lambda: type(build_store()).__name__)
    ok("llm", lambda: "direct" if settings.litellm_base_url else "FAIL: 未配置模型出口")
    ok("mcp_gateway", lambda: httpx.get(settings.mcp_gateway_url.rstrip("/") + "/healthz", timeout=3).json())
    report["sandbox"] = settings.sandbox_backend.value
    report["runtime_dir"] = str(settings.runtime_root)
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="apps.api")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("db-setup")
    p_store = sub.add_parser("store-setup")
    p_store.add_argument("--bucket", action="append", default=[], help="除平台桶外还要创建的桶，可重复")
    p_seed = sub.add_parser("seed")
    p_seed.add_argument("--tenant", default="acme")
    p_seed.add_argument("--name", default="示例租户")
    p_tenant = sub.add_parser("create-tenant")
    p_tenant.add_argument("--slug", required=True)
    p_tenant.add_argument("--name", required=True)
    p_tenant.add_argument("--admin-email", required=True, help="首个管理员的邮箱")
    p_tenant.add_argument("--admin-name", default=None, help="管理员显示名，默认取邮箱前缀")
    p_tenant.add_argument("--password", default=None, help="管理员口令；留空时交互式输入")
    p_user = sub.add_parser("create-user")
    p_user.add_argument("--email", required=True)
    p_user.add_argument("--name", required=True)
    p_user.add_argument("--password", default=None, help="口令；留空时交互式输入")
    p_user.add_argument("--tenant", default="acme")
    p_user.add_argument("--role", default="member", choices=["admin", "approver", "member", "viewer"])
    sub.add_parser("genkey")
    sub.add_parser("check")
    args = parser.parse_args(argv)

    if args.command == "db-setup":
        print(json.dumps(db_setup(), ensure_ascii=False))
    elif args.command == "store-setup":
        print(json.dumps(store_setup(args.bucket), ensure_ascii=False))
    elif args.command == "seed":
        print(json.dumps(seed(args.tenant, args.name), ensure_ascii=False))
    elif args.command == "create-tenant":
        print(json.dumps(create_tenant(args.slug, args.name, args.admin_email, args.admin_name, args.password), ensure_ascii=False))
    elif args.command == "create-user":
        print(json.dumps(create_user(args.email, args.name, args.password, args.tenant, args.role), ensure_ascii=False))
    elif args.command == "genkey":
        print(generate_data_key())
    elif args.command == "check":
        report = check()
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report["ok"] else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
