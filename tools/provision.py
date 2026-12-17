"""本机依赖置备（跨平台，bootstrap.ps1 / bootstrap.sh 共用）。

以用户态部署 PostgreSQL 16（zonky 便携二进制）；对象存储选 s3 时另部署 RustFS。
不需要管理员权限，Windows 与 Linux 行为一致。

  python tools/provision.py status
  python tools/provision.py pg-up | pg-down
  python tools/provision.py store-up | store-down

下载的归档放在仓库 .runtime/dl 下，并按官方 SHA256SUMS 校验（RustFS）。
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import platform
import shutil
import socket
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packages" / "core"))

from agentplatform.config import RUNTIME_DIR, ObjectStoreBackend, get_settings  # noqa: E402

DL_DIR = RUNTIME_DIR / "dl"
PG_DIR = RUNTIME_DIR / "pg"
PG_DATA = RUNTIME_DIR / "pgdata"
STORE_DIR = RUNTIME_DIR / "store"
STORE_DATA = RUNTIME_DIR / "store-data"
LOG_DIR = RUNTIME_DIR / "logs"

PG_VERSION = "16.4.0"
PG_URL = (
    "https://repo1.maven.org/maven2/io/zonky/test/postgres/"
    "embedded-postgres-binaries-{plat}/{ver}/embedded-postgres-binaries-{plat}-{ver}.jar"
)
RUSTFS_VERSION = "1.0.7"
RUSTFS_URL = "https://github.com/rustfs/rustfs/releases/download/{ver}/rustfs-{plat}-latest.zip"
RUSTFS_SUMS = "https://github.com/rustfs/rustfs/releases/download/{ver}/SHA256SUMS"


def _plat() -> tuple[str, str]:
    machine = platform.machine().lower()
    if os.name == "nt":
        return "windows-amd64", "windows-x86_64"
    if platform.system() == "Linux":
        if machine in ("aarch64", "arm64"):
            return "linux-arm64v8", "linux-aarch64-gnu"
        return "linux-amd64", "linux-x86_64-gnu"
    raise SystemExit(f"不支持的系统：{platform.system()}，请在 Docker Compose（single 档）中运行")


def log(msg: str) -> None:
    print(f"[provision] {msg}", flush=True)


def _run(cmd: list[str], env: dict | None = None) -> subprocess.CompletedProcess[str]:
    """运行子进程；Windows 下本地化输出不是 UTF-8，统一用 replace 解码。"""
    proc = subprocess.run(cmd, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        raise SystemExit(f"命令失败：{' '.join(cmd)}\n{proc.stdout}\n{proc.stderr}")
    return proc


def port_open(port: int, host: str = "127.0.0.1") -> bool:
    try:
        with socket.create_connection((host, port), timeout=0.5):
            return True
    except OSError:
        return False


def fetch_bytes(url: str, attempts: int = 6, timeout: float = 60.0) -> bytes:
    """读取小文件（校验和清单等）；网络不稳时重试。"""
    for attempt in range(attempts):
        try:
            with urllib.request.urlopen(url, timeout=timeout) as resp:
                return resp.read()
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            if attempt == attempts - 1:
                raise
            log(f"  下载中断，重试：{exc}")
            time.sleep(2)
    raise SystemExit(f"下载失败：{url}")


def download(url: str, target: Path, expected_sha256: str | None = None) -> Path:
    if target.is_file() and target.stat().st_size > 0:
        if expected_sha256 is None or sha256_of(target) == expected_sha256:
            return target
        target.unlink()
    target.parent.mkdir(parents=True, exist_ok=True)
    log(f"下载 {url}")
    partial = target.with_suffix(target.suffix + ".part")
    done = partial.stat().st_size if partial.is_file() else 0
    total = 0
    stalled = 0
    while True:
        before = done
        try:
            headers = {"Range": f"bytes={done}-"} if done else {}
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=60) as resp:
                if done and resp.status != 206:
                    done = 0  # 服务端不支持断点续传，从头下载
                length = resp.headers.get("Content-Length")
                if length:
                    total = (done if resp.status == 206 else 0) + int(length)
                mode = "ab" if (done and resp.status == 206) else "wb"
                with partial.open(mode) as fh:
                    last_pct = -10
                    while True:
                        chunk = resp.read(1 << 20)
                        if not chunk:
                            break
                        fh.write(chunk)
                        done += len(chunk)
                        if total:
                            pct = done * 100 // total
                            if pct >= last_pct + 20:
                                last_pct = pct
                                log(f"  {pct}% ({done // 1024} KiB)")
            if total and done != total:
                raise OSError(f"下载不完整 {done}/{total}")
            break
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            # 网络差时反复续传；连续几次都没有拿到新数据才放弃
            stalled = 0 if done > before else stalled + 1
            if stalled >= 3:
                raise
            log(f"  下载中断，续传：{exc}")
            time.sleep(2)
    if expected_sha256:
        digest = sha256_of(partial)
        if digest != expected_sha256:
            partial.unlink(missing_ok=True)
            raise SystemExit(f"校验失败 {target.name}: {digest} != {expected_sha256}")
        log("  SHA256 校验通过")
    partial.replace(target)
    return target


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


# ---------------------------------------------------------------- PostgreSQL


def _pg_urls() -> str:
    plat, _ = _plat()
    return PG_URL.format(plat=plat, ver=PG_VERSION)


def _parse_db_url(url: str) -> tuple[str, str, str, int, str]:
    u = urllib.parse.urlsplit(url.replace("postgresql+psycopg://", "postgresql://", 1))
    return (
        urllib.parse.unquote(u.username or "postgres"),
        urllib.parse.unquote(u.password or ""),
        u.hostname or "127.0.0.1",
        u.port or 5432,
        u.path.lstrip("/") or "postgres",
    )


def _detach_flags() -> dict:
    """让子进程脱离当前控制台与作业对象：父 shell 退出后服务继续运行（两平台一致）。"""
    if os.name == "nt":
        # BREAKAWAY_FROM_JOB | CREATE_NO_WINDOW | NEW_PROCESS_GROUP：
        # 不允许出现任何可见控制台窗口（pg_ctl/postgres 会带控制台），父 shell 退出后继续运行
        return {"creationflags": 0x01000000 | 0x08000000 | 0x00000200}
    return {"start_new_session": True}


def _spawn(cmd: list[str], *, cwd: Path | None = None, env: dict | None = None, log_name: str) -> int:
    log_path = LOG_DIR / log_name
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    with log_path.open("ab") as out:
        proc = subprocess.Popen(cmd, cwd=str(cwd) if cwd else None, env=env, stdin=subprocess.DEVNULL, stdout=out, stderr=out, **_detach_flags())
        return proc.pid


def _refuse_root() -> None:
    """PostgreSQL 的 initdb 与服务进程都拒绝以 root 身份运行。"""
    if os.name != "nt" and hasattr(os, "geteuid") and os.geteuid() == 0:
        raise SystemExit(
            "PostgreSQL 拒绝以 root 运行。请用普通用户执行 bootstrap.sh"
            "（例如 useradd -m dev，然后 su - dev），并把仓库放在该用户可访问的目录下"
        )


def pg_up() -> dict:
    settings = get_settings()
    _refuse_root()
    _, _, host, port, _ = _parse_db_url(settings.database_admin_url)
    if not (PG_DIR / "bin").is_dir():
        plat, _ = _plat()
        jar = download(_pg_urls(), DL_DIR / f"pg-{plat}.jar")
        with zipfile.ZipFile(jar) as z:
            txz_name = next(n for n in z.namelist() if n.endswith(".txz"))
            with z.open(txz_name) as src, tempfile.NamedTemporaryFile(suffix=".txz", delete=False) as tmp:
                shutil.copyfileobj(src, tmp)
                tmp_path = Path(tmp.name)
        PG_DIR.mkdir(parents=True, exist_ok=True)
        with tarfile.open(tmp_path) as tf:
            members = tf.getmembers()
            first = {m.name.split("/")[0] for m in members if m.name.strip("/")}
            strip = len(first) == 1 and "bin" not in first
            for member in members:
                parts = Path(member.name).parts
                if strip:
                    parts = parts[1:]
                if not parts:
                    continue
                member.name = str(Path(*parts))
                tf.extract(member, PG_DIR, filter="data")
        tmp_path.unlink(missing_ok=True)
        log(f"PostgreSQL 二进制就绪：{PG_DIR}")

    admin_user, admin_pw, _, _, _ = _parse_db_url(settings.database_admin_url)
    app_user, app_pw, _, _, _ = _parse_db_url(settings.database_url)
    bin_dir = PG_DIR / "bin"
    ext = ".exe" if os.name == "nt" else ""
    if not (PG_DATA / "PG_VERSION").is_file():
        PG_DATA.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile("w", suffix=".pw", delete=False, encoding="utf-8") as fh:
            fh.write(admin_pw + "\n")
            pwfile = Path(fh.name)
        try:
            _run([
                str(bin_dir / f"initdb{ext}"), "-D", str(PG_DATA), "-U", admin_user,
                f"--pwfile={pwfile}", "-E", "UTF8", "--locale=C",
            ])
        finally:
            pwfile.unlink(missing_ok=True)
        conf = PG_DATA / "postgresql.conf"
        with conf.open("a", encoding="utf-8") as fh:
            fh.write(
                "\n# --- agent platform ---\n"
                f"listen_addresses = '{host}'\nport = {port}\nmax_connections = 200\n"
                "shared_buffers = 128MB\nfsync = on\nlogging_collector = on\n"
            )
        log(f"已初始化数据目录：{PG_DATA}")

    if port_open(port, host):
        log(f"PostgreSQL 已在 {host}:{port} 运行")
    else:
        # Windows 下 pg_ctl start 不能捕获输出：postgres 子进程会继承管道导致挂起，因此写日志文件
        _spawn(
            [
                str(bin_dir / f"pg_ctl{ext}"), "-D", str(PG_DATA), "-l", str(LOG_DIR / "postgres.log"),
                "-o", f"-p {port} -h {host}", "-w", "-t", "60", "start",
            ],
            log_name="pg_ctl.out.log",
        )
        log(f"PostgreSQL 启动中：{host}:{port}")

    _wait_port(port, host, 30)
    # 便携包不含 psql，用 psycopg 执行管理语句
    import psycopg

    admin_dsn = settings.psycopg_dsn(admin=True).rsplit("/", 1)[0] + "/postgres"

    def sql(query: str, fetch: bool = False) -> str:
        with psycopg.connect(admin_dsn, autocommit=True) as conn:
            with conn.cursor() as cur:
                cur.execute(query)
                return "" if not fetch else (str(cur.fetchone()[0]) if cur.rowcount else "")

    exists = sql(f"SELECT 1 FROM pg_roles WHERE rolname = '{app_user}'", fetch=True)
    if not exists:
        sql(f"CREATE ROLE {app_user} LOGIN PASSWORD '{app_pw}' NOSUPERUSER NOCREATEDB NOBYPASSRLS")
        log(f"已创建运行账号 {app_user}（非超级用户，受行级安全约束）")
    dbname = "agent_platform"
    if not sql(f"SELECT 1 FROM pg_database WHERE datname = '{dbname}'", fetch=True):
        sql(f"CREATE DATABASE {dbname} OWNER {admin_user} ENCODING 'UTF8'")
        log(f"已创建数据库 {dbname}（所有者 {admin_user}）")
    sql(f"REVOKE ALL ON DATABASE {dbname} FROM PUBLIC")
    sql(f"GRANT CONNECT, TEMP ON DATABASE {dbname} TO {app_user}")
    # 表级授权在迁移完成后由 `python -m apps.api db-setup` 统一处理
    return {"pg": "up", "host": host, "port": port}


def _wait_port(port: int, host: str, seconds: int) -> None:
    for _ in range(seconds * 4):
        if port_open(port, host):
            return
        time.sleep(0.25)
    raise SystemExit(f"端口 {host}:{port} 未就绪")


def pg_down() -> dict:
    ext = ".exe" if os.name == "nt" else ""
    if (PG_DATA / "PG_VERSION").is_file() and (PG_DIR / "bin").is_dir():
        subprocess.run(
            [str(PG_DIR / "bin" / f"pg_ctl{ext}"), "-D", str(PG_DATA), "-m", "fast", "-w", "stop"],
            capture_output=True, text=True,
        )
    log("PostgreSQL 已停止")
    return {"pg": "down"}


# ---------------------------------------------------------------- Object store


def _store_urls() -> tuple[str, str, str]:
    _, plat = _plat()
    asset = f"rustfs-{plat}-latest.zip"
    return RUSTFS_URL.format(ver=RUSTFS_VERSION, plat=plat), RUSTFS_SUMS.format(ver=RUSTFS_VERSION), asset


def _store_address() -> tuple[str, int]:
    u = urllib.parse.urlsplit(get_settings().s3_endpoint)
    return u.hostname or "127.0.0.1", u.port or 9000


def _uses_s3() -> bool:
    return get_settings().object_store_backend == ObjectStoreBackend.s3


def store_up() -> dict:
    settings = get_settings()
    host, port = _store_address()
    exe_name = "rustfs.exe" if os.name == "nt" else "rustfs"
    exe = STORE_DIR / exe_name
    if not exe.is_file():
        url, sums_url, asset = _store_urls()
        sums = fetch_bytes(sums_url).decode("utf-8")
        expected = next((line.split()[0] for line in sums.splitlines() if line.split()[-1].lstrip("*") == asset), None)
        archive = download(url, DL_DIR / asset, expected)
        STORE_DIR.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(archive) as z:
            for member in z.namelist():
                if Path(member).name == exe_name:
                    with z.open(member) as src, (STORE_DIR / "_extract.tmp").open("wb") as dst:
                        shutil.copyfileobj(src, dst)
        (STORE_DIR / "_extract.tmp").replace(exe)
        if os.name != "nt":
            exe.chmod(0o755)
        log(f"对象存储二进制就绪：{exe}")

    if port_open(port, host):
        log(f"对象存储已在 {host}:{port} 运行")
    else:
        STORE_DATA.mkdir(parents=True, exist_ok=True)
        env = {
            **os.environ,
            "RUSTFS_ACCESS_KEY": settings.s3_access_key,
            "RUSTFS_SECRET_KEY": settings.s3_secret_key,
            "RUSTFS_VOLUMES": str(STORE_DATA),
        }
        _spawn(
            [str(exe), "server", str(STORE_DATA), "--address", f"{host}:{port}", "--region", settings.s3_region],
            cwd=STORE_DIR, env=env, log_name="objectstore.out.log",
        )
        # 就绪判定用 S3 API 而非端口：进程先监听再初始化存储
        import boto3
        from botocore.config import Config

        client = boto3.client(
            "s3", endpoint_url=settings.s3_endpoint, region_name=settings.s3_region,
            aws_access_key_id=settings.s3_access_key, aws_secret_access_key=settings.s3_secret_key,
            config=Config(signature_version="s3v4", s3={"addressing_style": "path"}, retries={"max_attempts": 1}),
        )
        for _ in range(60):
            if port_open(port, host):
                try:
                    buckets = [b["Name"] for b in client.list_buckets().get("Buckets", [])]
                    break
                except Exception:  # noqa: BLE001
                    pass
            time.sleep(1)
        else:
            raise SystemExit("对象存储 S3 API 未在 60s 内就绪，见 .runtime/logs/objectstore.out.log")
        log(f"对象存储已启动：{host}:{port}")

    import boto3
    from botocore.config import Config

    client = boto3.client(
        "s3", endpoint_url=settings.s3_endpoint, region_name=settings.s3_region,
        aws_access_key_id=settings.s3_access_key, aws_secret_access_key=settings.s3_secret_key,
        config=Config(signature_version="s3v4", s3={"addressing_style": "path"}, retries={"max_attempts": 5}),
    )
    buckets = [b["Name"] for b in client.list_buckets().get("Buckets", [])]
    if settings.s3_bucket not in buckets:
        client.create_bucket(Bucket=settings.s3_bucket)
        log(f"已创建桶 {settings.s3_bucket}")
    client.put_object(Bucket=settings.s3_bucket, Key=".provision-check", Body=b"ok")
    client.delete_object(Bucket=settings.s3_bucket, Key=".provision-check")
    return {"store": "up", "endpoint": settings.s3_endpoint, "bucket": settings.s3_bucket}


def store_down() -> dict:
    host, port = _store_address()
    exe_name = "rustfs.exe" if os.name == "nt" else "rustfs"
    if port_open(port, host):
        _kill_process(exe_name)
        for _ in range(40):
            if not port_open(port, host):
                break
            time.sleep(0.25)
    log("对象存储已停止")
    return {"store": "down"}


def _kill_process(exe_name: str) -> None:
    import psutil

    for proc in psutil.process_iter(["name", "exe"]):
        try:
            if (proc.info["name"] or "").lower() == exe_name.lower() and str(STORE_DIR).lower() in (proc.info["exe"] or "").lower():
                proc.terminate()
        except psutil.Error:
            continue


# ---------------------------------------------------------------- CLI


def status() -> dict:
    settings = get_settings()
    _, _, pg_host, pg_port, _ = _parse_db_url(settings.database_admin_url)
    st_host, st_port = _store_address()
    if _uses_s3():
        store = {"backend": "s3", "endpoint": f"http://{st_host}:{st_port}", "up": port_open(st_port, st_host), "dir": str(STORE_DIR)}
    else:
        store = {"backend": "fs", "dir": str(settings.fs_root)}
    return {
        "platform": platform.platform(),
        "python": sys.version.split()[0],
        "profile": settings.profile.value,
        "postgres": {"endpoint": f"{pg_host}:{pg_port}", "up": port_open(pg_port, pg_host), "dir": str(PG_DIR)},
        "object_store": store,
        "runtime_dir": str(RUNTIME_DIR),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="本机依赖置备")
    parser.add_argument("command", choices=["status", "pg-up", "pg-down", "store-up", "store-down", "up", "down"])
    parser.add_argument("--foreground", action="store_true", help="启动后驻留前台（供进程树被托管的环境使用）")
    args = parser.parse_args()
    results: dict = {}
    if args.command == "status":
        print(json.dumps(status(), ensure_ascii=False, indent=2))
    elif args.command == "pg-up":
        results.update(pg_up())
    elif args.command == "pg-down":
        results.update(pg_down())
    elif args.command == "store-up":
        results.update(store_up())
    elif args.command == "store-down":
        results.update(store_down())
    elif args.command == "up":
        results.update(pg_up())
        if _uses_s3():
            results.update(store_up())
    elif args.command == "down":
        results.update(pg_down())
        results.update(store_down())
    print(json.dumps(results, ensure_ascii=False), flush=True)
    if args.foreground and args.command in {"pg-up", "store-up", "up"}:
        log("前台驻留中，按 Ctrl+C 停止")
        while True:
            time.sleep(3600)


if __name__ == "__main__":
    main()
