"""对象存储：产物、工作区快照与会话文件。

dev 档默认存本地目录（FsStore）；single 档走 S3 协议（RustFS / MinIO / 云厂商）。
"""

from __future__ import annotations

import hashlib
import io
import mimetypes
import os
import shutil
import zipfile
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, Protocol

from .config import ObjectStoreBackend, Settings, get_settings

CHUNK = 1 << 20


class ObjectStore(Protocol):
    def put_bytes(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> None: ...

    def put_file(self, key: str, path: Path, content_type: str = "application/octet-stream") -> None: ...

    def get_bytes(self, key: str) -> bytes: ...

    def download_to(self, key: str, path: Path) -> None: ...

    def stream(self, key: str) -> Iterator[bytes]: ...

    def delete(self, key: str) -> None: ...
    def delete_prefix(self, prefix: str) -> int: ...

    def exists(self, key: str) -> bool: ...

    def size(self, key: str) -> int: ...


class S3Store:
    def __init__(self, settings: Settings) -> None:
        import boto3
        from botocore.config import Config

        self._client = boto3.client(
            "s3",
            endpoint_url=settings.s3_endpoint,
            region_name=settings.s3_region,
            aws_access_key_id=settings.s3_access_key,
            aws_secret_access_key=settings.s3_secret_key,
            config=Config(signature_version="s3v4", s3={"addressing_style": "path"}, retries={"max_attempts": 5}),
        )
        self.bucket = settings.s3_bucket
        self.endpoint = settings.s3_endpoint

    def put_bytes(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> None:
        self._client.put_object(Bucket=self.bucket, Key=key, Body=data, ContentType=content_type)

    def put_file(self, key: str, path: Path, content_type: str = "application/octet-stream") -> None:
        self._client.upload_file(str(path), self.bucket, key, ExtraArgs={"ContentType": content_type})

    def get_bytes(self, key: str) -> bytes:
        resp = self._client.get_object(Bucket=self.bucket, Key=key)
        return resp["Body"].read()

    def download_to(self, key: str, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._client.download_file(self.bucket, key, str(path))

    def stream(self, key: str) -> Iterator[bytes]:
        resp = self._client.get_object(Bucket=self.bucket, Key=key)
        body = resp["Body"]
        try:
            while True:
                chunk = body.read(CHUNK)
                if not chunk:
                    break
                yield chunk
        finally:
            body.close()

    def delete(self, key: str) -> None:
        self._client.delete_object(Bucket=self.bucket, Key=key)

    def delete_prefix(self, prefix: str) -> int:
        removed = 0
        for page in self._client.get_paginator("list_objects_v2").paginate(Bucket=self.bucket, Prefix=prefix):
            keys = [{"Key": item["Key"]} for item in page.get("Contents", [])]
            for offset in range(0, len(keys), 1000):
                chunk = keys[offset:offset + 1000]
                self._client.delete_objects(Bucket=self.bucket, Delete={"Objects": chunk, "Quiet": True})
                removed += len(chunk)
        return removed

    def exists(self, key: str) -> bool:
        from botocore.exceptions import ClientError

        try:
            self._client.head_object(Bucket=self.bucket, Key=key)
            return True
        except ClientError as exc:
            if exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode") == 404:
                return False
            raise

    def size(self, key: str) -> int:
        return int(self._client.head_object(Bucket=self.bucket, Key=key)["ContentLength"])


class FsStore:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        target = (self.root / key).resolve()
        if self.root.resolve() not in target.parents:
            raise ValueError(f"非法对象键：{key}")
        return target

    def put_bytes(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> None:
        target = self._path(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(target.suffix + ".tmp")
        tmp.write_bytes(data)
        os.replace(tmp, target)

    def put_file(self, key: str, path: Path, content_type: str = "application/octet-stream") -> None:
        target = self._path(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(target.suffix + ".tmp")
        with Path(path).open("rb") as source, tmp.open("wb") as dest:
            shutil.copyfileobj(source, dest, CHUNK)
        os.replace(tmp, target)

    def get_bytes(self, key: str) -> bytes:
        return self._path(key).read_bytes()

    def download_to(self, key: str, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        with self._path(key).open("rb") as source, tmp.open("wb") as dest:
            shutil.copyfileobj(source, dest, CHUNK)
        os.replace(tmp, path)

    def stream(self, key: str) -> Iterator[bytes]:
        with self._path(key).open("rb") as fh:
            for chunk in iter(lambda: fh.read(CHUNK), b""):
                yield chunk

    def delete(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)

    def delete_prefix(self, prefix: str) -> int:
        base = self._path(prefix.rstrip("/"))
        if not prefix.endswith("/"):
            self.delete(prefix)
            return 0
        removed = 0
        if base.is_dir():
            for path in sorted(base.rglob("*"), reverse=True):
                if path.is_file():
                    path.unlink()
                    removed += 1
                elif path.is_dir():
                    path.rmdir()
            base.rmdir()
        return removed

    def exists(self, key: str) -> bool:
        return self._path(key).is_file()

    def size(self, key: str) -> int:
        return self._path(key).stat().st_size


_store: ObjectStore | None = None


def build_store(settings: Settings | None = None) -> ObjectStore:
    global _store
    if _store is not None and settings is None:
        return _store
    settings = settings or get_settings()
    store: ObjectStore
    if settings.object_store_backend == ObjectStoreBackend.fs:
        store = FsStore(Path(settings.fs_root))
    else:
        store = S3Store(settings)
    if settings is None or settings is get_settings():
        _store = store
    return store


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def guess_type(name: str) -> str:
    guessed = mimetypes.guess_type(name)[0]
    return guessed or "application/octet-stream"


IGNORED_DIRS = ("__pycache__", ".git", ".agent")
"""产物清单跳过的目录；.agent 里是每次运行前由平台写入的工作区说明、技能与场景基线，不是 Agent 的成果。"""

SNAPSHOT_IGNORED_DIRS = ("__pycache__", ".git")
"""会话快照只跳过缓存与版本库：.agent 随快照保留，恢复后场景基线（如文件整理前的哈希）不丢。"""


def zip_directory(root: Path, exclude: Callable[[str], bool] | None = None, ignored: tuple[str, ...] = IGNORED_DIRS) -> bytes:
    """把工作区打包成确定性 zip（固定时间戳、按路径排序），两个平台得到相同字节。"""
    buf = io.BytesIO()
    root_resolved = root.resolve()
    files = sorted(
        (
            p for p in root.rglob("*")
            if p.is_file()
            and not p.is_symlink()
            and not any(part in ignored for part in p.parts)
            and root_resolved in p.resolve().parents
        ),
        key=lambda p: p.relative_to(root).as_posix(),
    )
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for path in files:
            rel = path.relative_to(root).as_posix()
            if exclude and exclude(rel):
                continue
            info = zipfile.ZipInfo(rel, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            zf.writestr(info, path.read_bytes())
    return buf.getvalue()


MAX_UNZIP_BYTES = 2 << 30
MAX_UNZIP_ENTRIES = 20000


def _zip_name_unsafe(name: str) -> bool:
    """拒绝绝对路径、Windows 盘符/UNC、反斜杠穿越、NUL 与符号链接目标。"""
    if not name or "\x00" in name:
        return True
    normalized = name.replace("\\", "/")
    if normalized.startswith("/") or (len(normalized) > 1 and normalized[1] == ":"):
        return True
    if any(part == ".." for part in normalized.split("/")):
        return True
    return False


def unzip_bytes(data: bytes, root: Path) -> int:
    """解压到目录，拒绝穿越路径、符号链接与压缩炸弹；返回文件数。"""
    root.mkdir(parents=True, exist_ok=True)
    root_resolved = root.resolve()
    count = 0
    total = 0
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        infos = zf.infolist()
        if len(infos) > MAX_UNZIP_ENTRIES:
            raise ValueError("压缩包条目过多，已拒绝解压")
        for info in infos:
            name = info.filename.replace("\\", "/")
            if _zip_name_unsafe(info.filename):
                raise ValueError(f"压缩包含越界路径：{info.filename}")
            mode = (info.external_attr >> 16) & 0o170000
            if mode == 0o120000:
                raise ValueError(f"压缩包含符号链接：{info.filename}")
            if info.flag_bits & 0x1:
                raise ValueError(f"不支持加密压缩包：{info.filename}")
            target = (root / name).resolve()
            if root_resolved != target and root_resolved not in target.parents:
                raise ValueError(f"压缩包含越界路径：{info.filename}")
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            total += int(info.file_size or 0)
            if total > MAX_UNZIP_BYTES:
                raise ValueError("压缩包解压后体积过大，已拒绝解压")
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, target.open("wb") as dst:
                while True:
                    chunk = src.read(CHUNK)
                    if not chunk:
                        break
                    dst.write(chunk)
            count += 1
    return count


def entries_digest(entries: list[dict]) -> str:
    """产物清单的摘要：条目须已按路径排序，sha256(相对路径\\n文件哈希)。"""
    h = hashlib.sha256()
    for e in entries:
        h.update(f"{e['name']}\n{e['sha256']}\n".encode("utf-8"))
    return h.hexdigest()


def file_sha256(path: Path) -> str:
    """按块计算文件哈希，避免大附件整文件读入内存。"""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


def dir_digest(root: Path) -> tuple[str, list[dict]]:
    """工作区清单与总摘要：条目按路径排序，sha256(相对路径\\n文件哈希)。"""
    entries: list[dict] = []
    root_resolved = root.resolve()
    for path in sorted((p for p in root.rglob("*") if p.is_file() and not p.is_symlink()
                        and not any(part in IGNORED_DIRS for part in p.parts)
                        and root_resolved in p.resolve().parents),
                       key=lambda p: p.relative_to(root).as_posix()):
        entries.append(
            {
                "name": path.relative_to(root).as_posix(),
                "size": path.stat().st_size,
                "sha256": file_sha256(path),
                "content_type": guess_type(path.name),
            }
        )
    return entries_digest(entries), entries


def diff_entries(entries: list[dict], baseline: dict[str, str]) -> tuple[list[dict], dict[str, Any]]:
    """工作区清单与运行前的哈希对比：只留下这次新增或更新的条目（写上 change），没变的不再重复带。

    baseline 为空（新会话的第一轮）时全部算新增。返回 (保留的条目, 变化统计)。
    """
    kept: list[dict] = []
    changes: dict[str, Any] = {"added": 0, "modified": 0, "unchanged": 0, "deleted": sorted(set(baseline) - {entry["name"] for entry in entries})}
    for entry in entries:
        previous = baseline.get(entry["name"])
        if previous == entry["sha256"]:
            changes["unchanged"] += 1
            continue
        entry["change"] = "modified" if previous else "added"
        changes[str(entry["change"])] += 1
        kept.append(entry)
    return kept, changes


def file_hashes(root: Path) -> dict[str, str]:
    """工作区里每个文件的哈希，跳过的目录与 dir_digest 相同。运行前后各取一次，就知道哪些文件是这次新增或修改的。"""
    return {
        path.relative_to(root).as_posix(): file_sha256(path)
        for path in root.rglob("*")
        if path.is_file() and not any(part in IGNORED_DIRS for part in path.parts)
    }
