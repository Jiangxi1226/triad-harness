"""统一验证入口：运行 pytest、衍生 demo 与真实模型 smoke，并产出证据包。

用法：
  python tools/verify.py --suite all --env local --out artifacts/run-001
  python tools/verify.py --suite tests --mock-base http://mock:8799
  python tools/verify.py --suite demos --out /artifacts
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import subprocess
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse
from xml.etree import ElementTree

import httpx

ROOT = Path(__file__).resolve().parents[1]
ARENA = ROOT / "agent-arena"
DERIV = ROOT / "derivative-arena"
DEFAULT_MOCK = "http://127.0.0.1:8799"


def mock_root(value: str) -> str:
    value = value.rstrip("/")
    return value[:-3] if value.endswith("/v1") else value


MOCK = mock_root(os.environ.get("MOCK_BASE", DEFAULT_MOCK))


def http_ok(url: str, timeout: float = 1.0) -> bool:
    try:
        return httpx.get(url, timeout=timeout).status_code < 500
    except Exception:  # noqa: BLE001
        return False


def _popen_kwargs() -> dict:
    if os.name == "nt":
        return {"creationflags": getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)}
    return {"start_new_session": True}


def stop_process(proc: subprocess.Popen | None) -> None:
    if proc is None:
        return
    try:
        proc.terminate()
        proc.wait(timeout=5)
    except Exception:  # noqa: BLE001
        try:
            proc.kill()
        except Exception:  # noqa: BLE001
            pass


def ensure_mock(mock_base: str) -> subprocess.Popen | None:
    if http_ok(f"{mock_base}/health"):
        return None
    parsed = urlparse(mock_base)
    host = parsed.hostname or "127.0.0.1"
    if host not in {"127.0.0.1", "localhost", "::1"}:
        raise RuntimeError(f"外部 Mock 不可达：{mock_base}")
    port = parsed.port or 8799
    env = os.environ.copy()
    env["MOCK_BASE"] = mock_base
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "mock_llm:app", "--host", host, "--port", str(port), "--log-level", "error", "--timeout-keep-alive", "60"],
        cwd=str(ARENA),
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        **_popen_kwargs(),
    )
    for _ in range(50):
        if http_ok(f"{mock_base}/health"):
            return proc
        time.sleep(0.2)
    stop_process(proc)
    raise RuntimeError(f"Mock LLM 启动失败：{mock_base}")


def run(cmd: list[str], cwd: Path, env: dict | None = None, timeout: int | None = None) -> dict:
    merged = os.environ.copy()
    if env:
        merged.update({k: v for k, v in env.items() if v is not None})
    started = time.time()
    try:
        p = subprocess.run(
            cmd, cwd=str(cwd), env=merged, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=timeout,
        )
        return {
            "returncode": p.returncode,
            "stdout": p.stdout,
            "stderr": p.stderr,
            "duration_s": round(time.time() - started, 2),
        }
    except subprocess.TimeoutExpired as exc:
        return {
            "returncode": -1,
            "stdout": exc.stdout if isinstance(exc.stdout, str) else "",
            "stderr": "timeout",
            "duration_s": round(time.time() - started, 2),
        }


def sha256(path: Path) -> str | None:
    if not path.exists():
        return None
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def version_of(name: str) -> str | None:
    import shutil

    exe = shutil.which(name)
    if not exe:
        return None
    cmd = [exe, "--version"]
    if os.name == "nt" and Path(exe).suffix.lower() in {".cmd", ".bat"}:
        cmd = ["cmd", "/c", *cmd]
    r = run(cmd, ROOT, timeout=30)
    text = (r["stdout"] or r["stderr"]).strip().splitlines()
    return text[0][:120] if text else None


def git_sha() -> str | None:
    if not (ROOT / ".git").exists():
        return None
    r = run(["git", "rev-parse", "HEAD"], ROOT, timeout=15)
    return r["stdout"].strip() if r["returncode"] == 0 else None


def manifest(run_id: str, suite: str, env_label: str, mock_base: str) -> dict:
    hashes = {
        "requirements.lock": sha256(ROOT / "requirements.lock"),
        "deepagentsjs/package-lock.json": sha256(DERIV / "deepagentsjs" / "package-lock.json"),
        "deepagentsjs/demo.mjs": sha256(DERIV / "deepagentsjs" / "demo.mjs"),
        "agent-arena/pytest.ini": sha256(ARENA / "pytest.ini"),
        "derivative-arena/run_demos.py": sha256(DERIV / "run_demos.py"),
    }
    return {
        "run_id": run_id,
        "suite": suite,
        "env": env_label,
        "started_at": datetime.now(timezone.utc).isoformat(),
        "os": platform.platform(),
        "machine": platform.machine(),
        "python": sys.version.split()[0],
        "python_executable": sys.executable,
        "node": version_of("node"),
        "npm": version_of("npm"),
        "bun": version_of("bun"),
        "pi": version_of("pi"),
        "git_sha": git_sha(),
        "mock_base": mock_base,
        "hashes": hashes,
        "env_allowlist": {
            key: os.environ.get(key)
            for key in (
                "CI",
                "GITHUB_RUN_ID",
                "GITHUB_OS",
                "MOCK_BASE",
                "AGENT_CANVAS_URL",
                "RUN_REAL_MODEL",
                "REAL_MODEL",
            )
            if os.environ.get(key)
        },
    }


def parse_junit(path: Path) -> dict:
    if not path.exists():
        return {"tests": 0, "failures": 0, "errors": 1, "skipped": 0, "duration_s": 0}
    tree = ElementTree.parse(path)
    root = tree.getroot()
    suites = root.findall("testsuite") or ([root] if root.tag == "testsuite" else [])
    total = {"tests": 0, "failures": 0, "errors": 0, "skipped": 0, "duration_s": 0.0}
    for suite in suites:
        total["tests"] += int(suite.get("tests", 0))
        total["failures"] += int(suite.get("failures", 0))
        total["errors"] += int(suite.get("errors", 0))
        total["skipped"] += int(suite.get("skipped", 0))
        total["duration_s"] += float(suite.get("time", 0) or 0)
    total["duration_s"] = round(total["duration_s"], 2)
    return total


def run_tests(out: Path, mock_base: str) -> dict:
    junit = out / "junit.xml"
    log = out / "logs" / "pytest.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    r = run(
        [sys.executable, "-m", "pytest", "-q", "--junitxml", str(junit)],
        ARENA,
        env={"MOCK_BASE": mock_base, "PYTHONPATH": str(ARENA), "PYTHONUNBUFFERED": "1"},
        timeout=1800,
    )
    log.write_text(r["stdout"] + "\n" + r["stderr"], encoding="utf-8")
    summary = parse_junit(junit)
    summary.update({"returncode": r["returncode"], "wall_s": r["duration_s"], "log": "logs/pytest.log"})
    summary["status"] = "pass" if r["returncode"] == 0 and summary["failures"] == 0 and summary["errors"] == 0 else "fail"
    return summary


def run_demos(out: Path, mock_base: str) -> dict:
    demo_dir = out / "demos"
    demo_dir.mkdir(parents=True, exist_ok=True)
    log = out / "logs" / "demos.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    r = run(
        [sys.executable, str(DERIV / "run_demos.py"), "--mock-base", mock_base, "--out-dir", str(demo_dir)],
        DERIV,
        env={"MOCK_BASE": mock_base, "PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8"},
        timeout=900,
    )
    log.write_text(r["stdout"] + "\n" + r["stderr"], encoding="utf-8")
    payload = {}
    results_file = demo_dir / "results.json"
    if results_file.exists():
        payload = json.loads(results_file.read_text(encoding="utf-8"))
    rows = payload.get("demos", [])
    counts = {
        "pass": sum(1 for row in rows if row.get("status") == "pass"),
        "fail": sum(1 for row in rows if row.get("status") == "fail"),
        "blocked": sum(1 for row in rows if row.get("status") == "blocked"),
    }
    results_ok = results_file.exists() and bool(rows)
    return {
        "returncode": r["returncode"],
        "wall_s": r["duration_s"],
        "counts": counts,
        "rows": rows,
        "results_found": results_ok,
        "results": "demos/results.json",
        "evidence_page": "demos/index.html",
        "log": "logs/demos.log",
        "status": "pass" if r["returncode"] == 0 and counts["fail"] == 0 and results_ok else "fail",
    }


def run_smoke(out: Path) -> dict:
    log = out / "logs" / "real-model.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    r = run(
        [sys.executable, str(ROOT / "tools" / "real_model_smoke.py"), "--out", str(out / "real-model.json")],
        ROOT,
        timeout=600,
    )
    log.write_text(r["stdout"] + "\n" + r["stderr"], encoding="utf-8")
    payload = {}
    target = out / "real-model.json"
    if target.exists():
        payload = json.loads(target.read_text(encoding="utf-8"))
    status = payload.get("status") or ("pass" if r["returncode"] == 0 else "fail")
    return {
        "returncode": r["returncode"],
        "status": status,
        "result": "real-model.json",
        "log": "logs/real-model.log",
        "detail": payload,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="统一验证入口")
    parser.add_argument("--suite", choices=["all", "tests", "demos", "smoke"], default="all")
    parser.add_argument("--env", default="local", help="环境标签：local/container/ci/staging")
    parser.add_argument("--mock-base", default=None, help="Mock LLM 根地址，默认读取 MOCK_BASE")
    parser.add_argument("--out", default=None, help="证据输出目录")
    args = parser.parse_args()

    mock_base = mock_root(args.mock_base or os.environ.get("MOCK_BASE", DEFAULT_MOCK))
    run_id = datetime.now().strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:6]
    out = Path(args.out) if args.out else ROOT / "artifacts" / run_id
    out = out.resolve()
    out.mkdir(parents=True, exist_ok=True)

    payload: dict = {
        "run_id": run_id,
        "suite": args.suite,
        "status": "pass",
        "manifest": manifest(run_id, args.suite, args.env, mock_base),
        "tests": None,
        "demos": None,
        "smoke": None,
    }

    mock_proc = None
    needs_mock = args.suite in {"all", "tests", "demos"}
    try:
        if needs_mock:
            mock_proc = ensure_mock(mock_base)
            payload["manifest"]["mock_managed"] = mock_proc is not None
        if args.suite in {"all", "tests"}:
            payload["tests"] = run_tests(out, mock_base)
            if payload["tests"]["status"] == "fail":
                payload["status"] = "fail"
        if args.suite in {"all", "demos"}:
            payload["demos"] = run_demos(out, mock_base)
            if payload["demos"]["status"] == "fail":
                payload["status"] = "fail"
        if args.suite in {"all", "smoke"}:
            payload["smoke"] = run_smoke(out)
            if payload["smoke"]["status"] == "fail":
                payload["status"] = "fail"
    finally:
        stop_process(mock_proc)

    payload["finished_at"] = datetime.now(timezone.utc).isoformat()
    (out / "results.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({
        "run_id": run_id,
        "status": payload["status"],
        "out": str(out),
        "tests": payload["tests"],
        "demos": None if payload["demos"] is None else {
            "status": payload["demos"]["status"],
            "counts": payload["demos"]["counts"],
        },
        "smoke": None if payload["smoke"] is None else payload["smoke"]["status"],
    }, ensure_ascii=False, indent=2))
    raise SystemExit(0 if payload["status"] == "pass" else 1)


if __name__ == "__main__":
    main()
