"""沙箱内代理：以 JSON Lines over stdio 提供命令执行与文件读写，stdlib 实现。

镜像内以 ``python -I /agent/sandbox_agent.py`` 启动，工作目录固定为 /workspace。
控制面走 stdin/stdout，因此容器可以完全断网（``--network none``）。
"""

from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(os.environ.get("SANDBOX_WORKSPACE", "/workspace")).resolve()
MAX_OUTPUT = 4 * 1024 * 1024


def _resolve(rel: str) -> Path | None:
    target = (ROOT / rel).resolve()
    if target != ROOT and ROOT not in target.parents:
        return None
    return target


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _handle(req: dict) -> dict:
    op = req.get("op")
    rid = req.get("id")
    try:
        if op == "ping":
            return {"id": rid, "ok": True, "python": sys.version.split()[0], "workspace": str(ROOT)}
        if op == "exec":
            argv = req["argv"]
            cwd = _resolve(req.get("cwd", "."))
            if cwd is None or not cwd.is_dir():
                return {"id": rid, "ok": False, "error": "invalid_cwd"}
            timeout = float(req.get("timeout") or 120)
            env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1", "HOME": str(ROOT), "TMPDIR": "/tmp"}
            stdin = base64.b64decode(req["stdin_b64"]) if req.get("stdin_b64") else None
            started = time.time()
            proc = subprocess.Popen(argv, cwd=str(cwd), env=env, stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            timed_out = False
            try:
                out, err = proc.communicate(input=stdin, timeout=timeout)
            except subprocess.TimeoutExpired:
                proc.kill()
                out, err = proc.communicate()
                timed_out = True
            return {
                "id": rid, "ok": True, "returncode": proc.returncode, "timed_out": timed_out,
                "stdout_b64": _b64(out[:MAX_OUTPUT]), "stderr_b64": _b64(err[:MAX_OUTPUT]),
                "stdout_truncated": len(out) > MAX_OUTPUT, "duration_ms": int((time.time() - started) * 1000),
            }
        if op == "read_file":
            target = _resolve(req["path"])
            if target is None:
                return {"id": rid, "ok": False, "error": "invalid_path"}
            if not target.is_file():
                return {"id": rid, "ok": True, "exists": False}
            limit = max(1, min(int(req.get("max_bytes") or MAX_OUTPUT), MAX_OUTPUT))
            size = target.stat().st_size
            data = target.read_bytes()[:limit]
            return {
                "id": rid, "ok": True, "exists": True, "size": size,
                "truncated": size > limit, "content_b64": _b64(data),
            }
        if op == "write_file":
            target = _resolve(req["path"])
            if target is None:
                return {"id": rid, "ok": False, "error": "invalid_path"}
            data = base64.b64decode(req.get("content_b64") or "")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            return {"id": rid, "ok": True, "size": len(data)}
        if op == "rm":
            target = _resolve(req["path"])
            if target and target != ROOT:
                if target.is_dir():
                    for sub in sorted(target.rglob("*"), reverse=True):
                        sub.unlink() if sub.is_file() else sub.rmdir()
                    target.rmdir()
                else:
                    target.unlink(missing_ok=True)
            return {"id": rid, "ok": True}
        if op == "mkdir":
            target = _resolve(req["path"])
            if target is None:
                return {"id": rid, "ok": False, "error": "invalid_path"}
            target.mkdir(parents=True, exist_ok=True)
            return {"id": rid, "ok": True}
        return {"id": rid, "ok": False, "error": f"unknown_op:{op}"}
    except Exception as exc:  # noqa: BLE001
        return {"id": rid, "ok": False, "error": f"{type(exc).__name__}: {exc}"}


def main() -> None:
    ROOT.mkdir(parents=True, exist_ok=True)
    out = sys.stdout
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError:
            out.write(json.dumps({"id": None, "ok": False, "error": "bad_json"}) + "\n")
            out.flush()
            continue
        out.write(json.dumps(_handle(req)) + "\n")
        out.flush()


if __name__ == "__main__":
    main()
