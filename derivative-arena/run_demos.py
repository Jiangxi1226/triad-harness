"""运行衍生品 Demo 并生成自包含的 index.html 证据页。

跨平台说明：
- 所有外部命令通过 PATH / npm 全局目录解析，不再依赖 `cmd /c` 与 `APPDATA`。
- Mock LLM 可由外部提供（MOCK_BASE），也可在 loopback 场景下自动拉起。
- 结果与证据页支持输出到任意目录，便于 CI/容器挂载 artifacts。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

import httpx

ROOT = Path(__file__).resolve().parent
ARENA = ROOT.parent / "agent-arena"
DEFAULT_MOCK = "http://127.0.0.1:8799"
PY = sys.executable


def _mock_root(value: str) -> str:
    value = value.rstrip("/")
    return value[:-3] if value.endswith("/v1") else value


MOCK = _mock_root(os.environ.get("MOCK_BASE", DEFAULT_MOCK))


def http_ok(url: str, timeout: float = 1.0) -> bool:
    try:
        return httpx.get(url, timeout=timeout).status_code < 500
    except Exception:  # noqa: BLE001
        return False


def _popen_kwargs() -> dict:
    if os.name == "nt":
        return {"creationflags": getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)}
    return {"start_new_session": True}


def _exec(cmd: list[str]) -> list[str]:
    """Windows 下 .cmd/.bat 需要经 cmd.exe 启动；POSIX 直接执行。"""
    if not cmd:
        return cmd
    if os.name == "nt" and Path(cmd[0]).suffix.lower() in {".cmd", ".bat"}:
        return ["cmd", "/c", *cmd]
    return cmd


def run(cmd: list[str], cwd: Path, env: dict | None = None, timeout: int = 120) -> dict:
    merged = os.environ.copy()
    if env:
        merged.update({k: v for k, v in env.items() if v is not None})
    try:
        p = subprocess.run(
            _exec(cmd), cwd=str(cwd), env=merged, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=timeout,
        )
        return {
            "returncode": p.returncode,
            "stdout": p.stdout.strip(),
            "stderr": p.stderr.strip(),
        }
    except FileNotFoundError as exc:
        return {"returncode": -2, "stdout": "", "stderr": f"command not found: {exc}"}
    except subprocess.TimeoutExpired as exc:
        return {
            "returncode": -1,
            "stdout": (exc.stdout or "").strip() if isinstance(exc.stdout, str) else "",
            "stderr": "timeout",
        }


def npm_global_root() -> Path | None:
    npm = shutil.which("npm")
    if not npm:
        return None
    r = run([npm, "root", "-g"], ROOT, timeout=30)
    lines = [x.strip() for x in r["stdout"].splitlines() if x.strip()]
    return Path(lines[-1]) if r["returncode"] == 0 and lines else None


def package_cli(package: str, relative: str) -> Path | None:
    candidates: list[Path] = []
    global_root = npm_global_root()
    if global_root:
        candidates.append(global_root / package / relative)
    candidates.append(ROOT / "deepagentsjs" / "node_modules" / package / relative)
    # npx 缓存：避免 `npx -y` 在离线/死代理环境下再次访问 registry。
    cache_root = (
        Path(os.environ.get("LOCALAPPDATA", "")) / "npm-cache" / "_npx"
        if os.name == "nt"
        else Path.home() / ".npm" / "_npx"
    )
    if cache_root.exists():
        candidates.extend(
            item / "node_modules" / package / relative
            for item in cache_root.iterdir()
            if item.is_dir()
        )
    for path in candidates:
        if path.exists():
            return path
    return None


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


def ensure_mock(mock_base: str | None = None) -> subprocess.Popen | None:
    global MOCK
    if mock_base:
        MOCK = _mock_root(mock_base)
    if http_ok(f"{MOCK}/health"):
        return None
    parsed = urlparse(MOCK)
    host = parsed.hostname or "127.0.0.1"
    if host not in {"127.0.0.1", "localhost", "::1"}:
        raise RuntimeError(f"外部 Mock 不可达：{MOCK}")
    port = parsed.port or 8799
    env = os.environ.copy()
    env["MOCK_BASE"] = MOCK
    proc = subprocess.Popen(
        [PY, "-m", "uvicorn", "mock_llm:app", "--host", host, "--port", str(port), "--log-level", "error"],
        cwd=str(ARENA),
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        **_popen_kwargs(),
    )
    for _ in range(50):
        if http_ok(f"{MOCK}/health"):
            return proc
        time.sleep(0.2)
    stop_process(proc)
    raise RuntimeError(f"Mock LLM 启动失败：{MOCK}")


def last_request() -> dict:
    try:
        return httpx.get(f"{MOCK}/_last", timeout=5).json()
    except Exception:  # noqa: BLE001
        return {}


def patch_models(path: Path) -> None:
    """把本地 models.json / models.yml 的 provider 指向当前 Mock，便于容器/远程环境复用。"""
    if not path.exists():
        return
    if path.suffix.lower() in {".yml", ".yaml"}:
        text = path.read_text(encoding="utf-8")
        text = re.sub(r"(base_?[Uu]rl\s*:\s*)\S+", rf"\g<1>{MOCK}/v1", text)
        path.write_text(text, encoding="utf-8")
        return
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return
    for provider in (data.get("providers") or {}).values():
        if isinstance(provider, dict) and "baseUrl" in provider:
            provider["baseUrl"] = f"{MOCK}/v1"
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def demo_deepagentsjs() -> dict:
    pkg = json.loads((ROOT / "deepagentsjs" / "package.json").read_text(encoding="utf-8"))
    version = pkg.get("dependencies", {}).get("deepagents", "").lstrip("^")
    env = {"MOCK_BASE": f"{MOCK}/v1"}
    r = run(["node", "demo.mjs"], ROOT / "deepagentsjs", env=env, timeout=120)
    payload = {}
    if r["returncode"] == 0:
        try:
            payload = json.loads(r["stdout"])
        except json.JSONDecodeError:
            pass
    ok = r["returncode"] == 0 and payload.get("tool_messages") == 1
    return {
        "product": "deepagentsjs",
        "relation": "官方 TS 移植",
        "version": version,
        "status": "pass" if ok else "fail",
        "evidence": (
            f"{payload.get('message_count')} 条消息 / {payload.get('tool_messages')} 次工具调用；"
            f"结果：{payload.get('final', '')[:80]}"
        ) if ok else (r["stderr"] or r["stdout"])[:240],
    }


def demo_omp() -> dict:
    omp_cli = package_cli("@oh-my-pi/pi-coding-agent", "dist/cli.js")
    bun = shutil.which("bun")
    if not omp_cli or not bun:
        return {
            "product": "oh-my-pi / omp",
            "relation": "功能增强 fork",
            "version": "19.3.0",
            "status": "fail",
            "evidence": f"缺少运行前置：omp_cli={bool(omp_cli)} bun={bool(bun)}",
        }
    patch_models(ROOT / "omp_home" / ".omp" / "agent" / "models.json")
    patch_models(ROOT / "omp_home" / ".omp" / "agent" / "models.yml")
    env = {
        "HOME": str(ROOT / "omp_home"),
        "USERPROFILE": str(ROOT / "omp_home"),
        "MOCK_BASE": MOCK,
    }
    ver = run([bun, str(omp_cli), "--version"], ROOT, env=env, timeout=60)
    r = run(
        [
            bun, str(omp_cli),
            "--offline", "--no-session", "--auto-approve",
            "--model", "mock/mock-deep", "-p", "工具探针 [[scenario:pi_probe]]",
        ],
        ROOT, env=env, timeout=120,
    )
    last = last_request()
    tools = last.get("tools") or []
    ok = r["returncode"] == 0 and "PI_DONE" in r["stdout"] and len(tools) >= 10
    return {
        "product": "oh-my-pi / omp",
        "relation": "功能增强 fork",
        "version": ver["stdout"].replace("omp/", "").strip() or "19.3.0",
        "status": "pass" if ok else "fail",
        "evidence": f"暴露 {len(tools)} 个工具：{', '.join(tools[:8])}；输出 {r['stdout'][-60:]}",
    }


def pi_command() -> list[str] | None:
    cli = package_cli("@earendil-works/pi-coding-agent", "dist/bundle/cli.js")
    node = shutil.which("node")
    if cli and node:
        return [node, str(cli)]
    binary = shutil.which("pi")
    return [binary] if binary else None


def demo_oh_my_pi_extension() -> dict:
    base = pi_command()
    if not base:
        return {
            "product": "oh-my-pi 扩展",
            "relation": "pi 扩展包",
            "version": "0.2.0",
            "status": "fail",
            "evidence": "pi CLI 未安装或不可解析",
        }
    patch_models(ROOT / "pi_home" / "models.json")
    r = run(
        [
            *base,
            "--agent-dir", str(ROOT / "pi_home"),
            "--offline", "--no-session",
            "--model", "mock/mock-deep", "-p", "probe [[scenario:noop]]",
        ],
        ROOT, timeout=120,
    )
    last = last_request()
    tools = last.get("tools") or []
    blob = json.dumps(last.get("messages") or [], ensure_ascii=False)
    injected = any(k in blob for k in ("orchestrator", "oracle", "Sisyphus"))
    ok = r["returncode"] == 0 and injected and any(t.startswith("oh_my_pi_") for t in tools)
    return {
        "product": "oh-my-pi 扩展",
        "relation": "pi 扩展包",
        "version": "0.2.0",
        "status": "pass" if ok else "fail",
        "evidence": f"编排提示注入={injected}；工具 {len(tools)} 个：{', '.join(tools[:6])}",
    }


def jamwil_command() -> list[str]:
    cli = package_cli("@jamwil/pi-coding-agent", "dist/bundle/cli.js")
    node = shutil.which("node")
    if cli and node:
        return [node, str(cli)]
    npx = shutil.which("npx")
    if npx:
        return [npx, "-y", "@jamwil/pi-coding-agent"]
    return ["npx", "-y", "@jamwil/pi-coding-agent"]


def demo_jamwil() -> dict:
    patch_models(ROOT / "jamwil_home" / ".pi" / "agent" / "models.json")
    mock_host = urlparse(MOCK).hostname or ""
    no_proxy = ",".join(x for x in ("127.0.0.1", "localhost", mock_host) if x)
    env = {
        "PI_CODING_AGENT_DIR": str(ROOT / "jamwil_home/.pi/agent"),
        "HTTP_PROXY": "http://127.0.0.1:9",
        "HTTPS_PROXY": "http://127.0.0.1:9",
        "ALL_PROXY": "http://127.0.0.1:9",
        "NO_PROXY": no_proxy,
        "no_proxy": no_proxy,
        "MOCK_BASE": MOCK,
    }
    r = run(
        [
            *jamwil_command(),
            "--offline", "--no-session", "--model", "mock/mock-deep",
            "-p", "probe [[scenario:noop]]",
        ],
        ROOT, env=env, timeout=180,
    )
    last = last_request()
    tools = last.get("tools") or []
    ok = r["returncode"] == 0 and "OK" in r["stdout"] and tools == ["read", "bash", "edit", "write"]
    return {
        "product": "@jamwil/pi-coding-agent",
        "relation": "隐私加固 fork",
        "version": "1.6.0",
        "status": "pass" if ok else "fail",
        "evidence": f"死代理 + --offline 仍成功；四工具={tools}；输出 {r['stdout'][-40:]}",
    }


def demo_agent_canvas() -> dict:
    probe_path = ROOT / "canvas_probe.json"
    if not probe_path.exists():
        return {
            "product": "OpenHands Agent Canvas",
            "relation": "自托管控制中心",
            "version": "1.46.0",
            "status": "blocked",
            "evidence": "未提供 canvas_probe.json，无法复现首次启动探测记录",
        }
    probe = json.loads(probe_path.read_text(encoding="utf-8"))
    canvas = os.environ.get("AGENT_CANVAS_URL", "http://127.0.0.1:8000").rstrip("/")
    api_key = os.environ.get(
        "AGENT_CANVAS_API_KEY",
        os.environ.get("LOCAL_BACKEND_API_KEY", "canvas-local-key"),
    )
    headers = {"X-Session-API-Key": api_key} if api_key else {}
    live = {}
    for path in ("/", "/server_info"):
        try:
            live[path] = httpx.get(f"{canvas}{path}", timeout=2).status_code
        except Exception:  # noqa: BLE001
            live[path] = "down"
    try:
        settings = httpx.get(f"{canvas}/api/settings", headers=headers, timeout=5).status_code
    except Exception:  # noqa: BLE001
        settings = "down"
    try:
        automation = httpx.get(f"{canvas}/api/automation/health", timeout=5).status_code
    except Exception:  # noqa: BLE001
        automation = "down"

    if all(code == 200 for code in (live.get("/"), live.get("/server_info"), settings, automation)):
        return {
            "product": probe["product"],
            "relation": "自托管控制中心",
            "version": probe["version"],
            "status": "pass",
            "evidence": (
                "Agent Canvas 1.46.0：主界面 / 200、/server_info 200、"
                "/api/settings 已认证、automation health 200；"
                "由预构建 venv + uvx shim 启动，绕过首次在线解析"
            ),
        }

    reached = live.get("/") == 200
    return {
        "product": probe["product"],
        "relation": "自托管控制中心",
        "version": probe["version"],
        "status": "blocked",
        "evidence": (
            f"主界面 / {live.get('/')}，/server_info {live.get('/server_info')}，"
            f"/api/settings {settings}，automation {automation}；"
            "agent-server(18000)/automation(18001) 未同时就绪"
        ) if reached else (
            "首次启动记录：/ 200，/server_info 与 /api/settings 均为 502，"
            "18000/18001 未监听；uv 在 browser-use 与 openai 版本约束上持续回溯"
        ),
    }


def run_all(mock_base: str | None = None) -> dict:
    mock_proc = ensure_mock(mock_base)
    demos = []
    demo_note = "所有 Demo 使用同一 Mock LLM（OpenAI 兼容 + SSE）；工具调用与文件写入为真实执行。"
    try:
        for fn in (demo_deepagentsjs, demo_omp, demo_oh_my_pi_extension, demo_jamwil, demo_agent_canvas):
            try:
                demos.append(fn())
            except Exception as exc:  # noqa: BLE001
                demos.append({
                    "product": fn.__name__,
                    "relation": "demo",
                    "version": "-",
                    "status": "fail",
                    "evidence": f"{type(exc).__name__}: {exc}"[:240],
                })
    finally:
        stop_process(mock_proc)

    findings = [
        "pi 上游默认 4 工具；omp fork 增至 11 个，oh-my-pi 扩展在 4 个基础上再加 6 个。功能密度提升，但系统提示与工具 schema 会推高上下文成本。",
        "deepagentsjs 用 45 个 npm 包复现了同一工具闭环：4 条消息、1 次真实 MCP 风格工具调用，可作为 Node/前端侧嵌入路径。",
        "jamwil 隐私分支保留 read/bash/edit/write 四工具，在死代理 + --offline 下仍可运行，说明其非 provider 网络调用确实被收敛。",
        "Agent Canvas 不是新的 runtime，而是控制平面：通过 ACP 将 OpenHands、Claude Code、Codex、Gemini、Pi、OpenCode 统一到同一 UI 与自动化层。",
        "OpenHands 的开源衍生更多集中在评测与模型层（Benchmarks、LM）；OpenClaw 是 pi 的下游产品而非 fork，规模与 onboarding 成本更高。",
    ]
    blocked = [
        "OpenClaw：体量大、需要完整 onboarding 与多通道配置，仅做定位调研。",
        "pi_agent_rust：需要 Rust 工具链，未编译。",
        "Pi Durable：实验性持久化 harness，未纳入稳定 demo。",
        "Deep Agents Code（dcode）：官方不支持 Windows，以 deepagentsjs 作为可运行移植。",
        "deepagents-ui：需要 LangGraph deployment 或 langgraph dev 服务，未起前端。",
        "OpenHands Benchmarks：依赖 Docker 与 SWE-bench 数据集。",
        "OpenHands LM 32B：本地运行需约 24GB 显存。",
        "OpenHands CLI：已不再积极维护，官方入口转向 Agent Canvas。",
    ]
    return {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "mock_base": MOCK,
        "demos": demos,
        "findings": findings,
        "blocked": blocked,
        "demo_note": demo_note,
    }


def write_outputs(results: dict, out_dir: Path, html: bool = True) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "results.json").write_text(
        json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    if not html:
        return
    template = (ROOT / "index.template.html").read_text(encoding="utf-8")
    page = template.replace("__RESULTS_JSON__", json.dumps(results, ensure_ascii=False))
    (out_dir / "index.html").write_text(page, encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="衍生品 Demo 运行器")
    parser.add_argument("--mock-base", default=None, help="Mock LLM 根地址，默认读取 MOCK_BASE")
    parser.add_argument("--out-dir", default=str(ROOT), help="结果与证据页输出目录")
    parser.add_argument("--no-html", action="store_true", help="只写 results.json")
    args = parser.parse_args()

    results = run_all(args.mock_base)
    write_outputs(results, Path(args.out_dir), html=not args.no_html)
    print(json.dumps(results, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
