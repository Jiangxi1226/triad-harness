"""pi 系运行时：pi / omp / oh-my-pi 扩展 / jamwil，统一映射为 Arena 事件。

- pi / jamwil / oh-my-pi：Node 直跑 CLI，`--mode json` 输出 JSONL 事件。
- omp：Bun 直跑 fork CLI，使用独立的 HOME 与 models.json/yml。
- 每个会话独立 agent-dir，写入 models.json、AGENTS.md、skills 与 mcp.json。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
import time
import traceback
from pathlib import Path
from typing import Any

import ports
from catalog import NPM_ROOT
from core import Session
from runtimes import MOCK_BASE, MOCK_KEY, RUNS, _list_files, _short, _task_text

ROOT = Path(__file__).resolve().parent
DERIV = ROOT.parent / "derivative-arena"
VARIANTS = {"pi", "omp", "oh_my_pi", "jamwil"}


def _first_existing(*paths: Path) -> Path | None:
    for path in paths:
        if path.exists():
            return path
    return None


def _pi_cli() -> Path | None:
    return _first_existing(
        NPM_ROOT / "@earendil-works" / "pi-coding-agent" / "dist" / "bundle" / "cli.js",
    )


def _omp_cli() -> Path | None:
    return _first_existing(
        NPM_ROOT / "@oh-my-pi" / "pi-coding-agent" / "dist" / "cli.js",
    )


def _jamwil_cli() -> Path | None:
    return _first_existing(
        ROOT / "_pi_variants" / "jamwil" / "node_modules" / "@jamwil" / "pi-coding-agent" / "dist" / "bundle" / "cli.js",
    )


def _node() -> str:
    return shutil.which("node") or "node"


def _bun() -> str:
    local = NPM_ROOT / "bun" / "bin" / "bun.exe"
    if local.exists():
        return str(local)
    return shutil.which("bun") or "bun"


def _text_of(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, dict) and block.get("type") == "text":
                parts.append(block.get("text") or "")
        return "\n".join(parts)
    return ""


def _models(provider: str, base_url: str, api: str, api_key: str, model_id: str) -> dict:
    return {
        "$schema": "https://pi.dev/schemas/models.schema.json",
        "providers": {
            provider: {
                "baseUrl": base_url,
                "api": api,
                "apiKey": api_key,
                "models": [
                    {
                        "id": model_id,
                        "name": model_id,
                        "reasoning": False,
                        "input": ["text"],
                        "cost": {"input": 0, "output": 0, "cacheRead": 0, "cacheWrite": 0},
                        "contextWindow": 128000,
                        "maxTokens": 8192,
                    }
                ],
            }
        },
    }


def _models_yaml(provider: str, base_url: str, api: str, api_key: str, model_id: str) -> str:
    return (
        "$schema: https://pi.dev/schemas/models.schema.json\n"
        "providers:\n"
        f"  {provider}:\n"
        f"    baseUrl: {base_url}\n"
        f"    api: {api}\n"
        f"    apiKey: {api_key}\n"
        "    models:\n"
        f"      - id: {model_id}\n"
        f"        name: {model_id}\n"
        "        reasoning: false\n"
        "        input:\n"
        "          - text\n"
        "        cost:\n"
        "          input: 0\n"
        "          output: 0\n"
        "          cacheRead: 0\n"
        "          cacheWrite: 0\n"
        "        contextWindow: 128000\n"
        "        maxTokens: 8192\n"
    )


class PiRuntime:
    """把 pi CLI 的 JSONL 事件映射到 Arena EventBus。"""

    def __init__(self, variant: str = "pi") -> None:
        if variant not in VARIANTS:
            raise ValueError(f"unknown pi variant {variant}")
        self.name = variant
        self.variant = variant
        self._procs: dict[str, subprocess.Popen] = {}
        self._stderr: dict[str, list[str]] = {}
        self._tokens: dict[str, dict[str, int]] = {}

    # ---------------------------------------------------------------- config
    def _provider(self, session: Session) -> tuple[str, str, str, str, str]:
        """返回 provider, base_url, api, api_key, model_id。"""
        if session.meta.get("mode") != "real":
            return "mock", MOCK_BASE, "openai-completions", MOCK_KEY, "mock-pi"
        if os.environ.get("REAL_ANTHROPIC_BASE_URL"):
            return (
                "real",
                os.environ["REAL_ANTHROPIC_BASE_URL"].rstrip("/"),
                "anthropic-messages",
                os.environ.get("REAL_API_KEY", ""),
                os.environ.get("REAL_MODEL", "deepseek-flash"),
            )
        return (
            "real",
            os.environ.get("REAL_OPENAI_BASE_URL", "https://api.deepseek.com/v1").rstrip("/"),
            "openai-completions",
            os.environ.get("REAL_API_KEY", ""),
            os.environ.get("REAL_MODEL", "deepseek-chat"),
        )

    def _home(self, session: Session) -> tuple[Path, str]:
        provider, base, api, key, model_id = self._provider(session)
        model = f"{provider}/{model_id}"
        base_home = RUNS / session.id
        if self.variant == "omp":
            home = base_home / "omp-home"
            agent = home / ".omp" / "agent"
            agent.mkdir(parents=True, exist_ok=True)
            cfg = _models(provider, base, api, key, model_id)
            (agent / "models.json").write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
            (agent / "models.yml").write_text(_models_yaml(provider, base, api, key, model_id), encoding="utf-8")
            (home / "AGENTS.md").write_text(self._agents_md(session), encoding="utf-8")
            self._write_skills(home)
            if session.meta.get("mcp"):
                self._write_mcp(home, agent)
            return home, model

        home = base_home / "pi-home"
        if self.variant == "oh_my_pi" and not home.exists():
            src = DERIV / "pi_home"
            if src.exists():
                shutil.copytree(
                    src, home, dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns(
                        "auth.json", "models-store.json", "models.db",
                        "agent.db", "skill-descriptions.db", "logs", "*.db",
                    ),
                )
        home.mkdir(parents=True, exist_ok=True)
        cfg = _models(provider, base, api, key, model_id)
        (home / "models.json").write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
        (home / "AGENTS.md").write_text(self._agents_md(session), encoding="utf-8")
        self._write_skills(home)
        if session.meta.get("mcp"):
            self._write_mcp(home)
        return home, model

    def _agents_md(self, session: Session) -> str:
        return (
            "# Arena 约定\n\n"
            f"- 工作区：{Path(session.workspace).as_posix()}\n"
            "- 使用 read / write / edit / bash 工具完成任务。\n"
            "- 不要访问工作区之外的路径。\n"
            "- 输出使用中文，保持简洁。\n"
        )

    def _write_skills(self, home: Path) -> None:
        skill = home / "skills" / "arena-verify"
        skill.mkdir(parents=True, exist_ok=True)
        (skill / "SKILL.md").write_text(
            "---\n"
            "name: arena-verify\n"
            "description: 检查工作区产物是否齐全；当任务要求自检或核对文件时使用。\n"
            "---\n\n"
            "# Arena Verify\n\n"
            "使用 read 或 bash 检查工作区中的文件，确认任务要求的产物存在且内容符合预期。\n",
            encoding="utf-8",
        )

    def _write_mcp(self, home: Path, agent: Path | None = None) -> None:
        cfg = {
            "mcpServers": {
                "office": {
                    "url": f"http://127.0.0.1:{ports.OFFICE_MCP}/mcp",
                    "exposure": "direct",
                    "description": "办公文档结构校验工具",
                },
                "corp": {
                    "url": f"http://127.0.0.1:{ports.CORP_MCP}/mcp",
                    "exposure": "direct",
                    "description": "企业 CRM / 工单 / HR 工具",
                },
            }
        }
        text = json.dumps(cfg, ensure_ascii=False, indent=2)
        (home / "mcp.json").write_text(text, encoding="utf-8")
        if agent is not None:
            (agent / "mcp.json").write_text(text, encoding="utf-8")

    # ---------------------------------------------------------------- command
    def _command(self, session: Session, prompt: str | None = None, chat: bool = False, resume: bool = False) -> tuple[list[str], dict, Path, Path]:
        home, model = self._home(session)
        prompt = prompt if prompt is not None else _task_text(session)
        env = os.environ.copy()
        env.update({
            "NO_PROXY": "127.0.0.1,localhost",
            "no_proxy": "127.0.0.1,localhost",
            "PYTHONIOENCODING": "utf-8",
        })
        flags = ["--offline", "--model", model, "--mode", "json"]
        if chat:
            if resume:
                flags.append("-c")
        else:
            flags.append("--no-session")
        if self.variant == "omp":
            cli = _omp_cli()
            if not cli:
                raise FileNotFoundError("@oh-my-pi/pi-coding-agent 未安装")
            env["HOME"] = str(home)
            env["USERPROFILE"] = str(home)
            cmd = [_bun(), str(cli), *flags, "-p", prompt]
            return cmd, env, Path(session.workspace), home
        if self.variant == "oh_my_pi":
            cli = _pi_cli()
            if not cli:
                raise FileNotFoundError("pi 未安装")
            cmd = [
                _node(), str(cli), "--agent-dir", str(home), *flags, "-p", prompt,
            ]
            return cmd, env, Path(session.workspace), home
        if self.variant == "jamwil":
            cli = _jamwil_cli()
            if not cli:
                raise FileNotFoundError("@jamwil/pi-coding-agent 未安装")
            env["PI_CODING_AGENT_DIR"] = str(home)
            cmd = [_node(), str(cli), *flags, "-p", prompt]
            return cmd, env, Path(session.workspace), home
        cli = _pi_cli()
        if not cli:
            raise FileNotFoundError("pi 未安装")
        cmd = [
            _node(), str(cli), "--agent-dir", str(home), *flags, "-p", prompt,
        ]
        return cmd, env, Path(session.workspace), home

    # ---------------------------------------------------------------- events
    def _emit_event(self, session: Session, ev: dict) -> None:
        typ = ev.get("type")
        if typ == "message_end":
            msg = ev.get("message") or {}
            if msg.get("role") == "assistant":
                text = _text_of(msg.get("content"))
                if text:
                    session.bus.emit("message", title="assistant", body=_short(text))
                usage = msg.get("usage") or {}
                tok = self._tokens.setdefault(session.id, {"input": 0, "output": 0})
                tok["input"] = max(tok["input"], int(usage.get("input") or 0))
                tok["output"] = max(tok["output"], int(usage.get("output") or 0))
                if msg.get("stopReason") == "error":
                    session.bus.emit("error", title="model error", body=_short(ev))
            return
        if typ == "tool_execution_start":
            name = ev.get("toolName") or "tool"
            args = ev.get("args") or {}
            session.bus.emit("tool_call", title=name, body=_short(args))
            if name == "task":
                session.bus.emit("subagent", title="委派给子智能体", body=_short(args.get("description") or args, 800))
            return
        if typ == "tool_execution_end":
            name = ev.get("toolName") or "tool"
            result = ev.get("result") or {}
            body = _text_of(result.get("content")) or result.get("structuredContent") or result
            kind = "error" if ev.get("isError") else "tool_result"
            session.bus.emit(kind, title=f"{name} 返回", body=_short(body))
            return
        if typ in {"error", "agent_error"}:
            session.bus.emit("error", title=typ, body=_short(ev))
            return

    def _read_stderr(self, session: Session, proc: subprocess.Popen) -> None:
        lines: list[str] = []
        self._stderr[session.id] = lines
        try:
            for line in proc.stderr:
                lines.append(line.rstrip())
                if len(lines) > 80:
                    del lines[:40]
        except Exception:
            pass

    def start(self, session: Session, prompt: str | None = None, chat: bool = False, resume: bool = False) -> None:
        session.stop_flag.clear()
        self._join_previous(session)
        try:
            cmd, env, cwd, home = self._command(session, prompt, chat, resume)
        except Exception as exc:
            session.status = "error"
            session.bus.emit("error", title=type(exc).__name__, body=str(exc))
            return
        session.status = "running"
        session.bus.emit(
            "status",
            body="running",
            detail=f"{self.variant} · {home.name} · mcp={bool(session.meta.get('mcp'))}"
            + (" · chat" + (" (continue)" if resume else "") if chat else ""),
        )

        def runner() -> None:
            try:
                proc = subprocess.Popen(
                    cmd,
                    cwd=str(cwd),
                    env=env,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    bufsize=1,
                )
                self._procs[session.id] = proc
                err_thread = threading.Thread(target=self._read_stderr, args=(session, proc), daemon=True)
                err_thread.start()
                for line in proc.stdout:
                    line = line.strip()
                    if not line.startswith("{"):
                        continue
                    try:
                        ev = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    self._emit_event(session, ev)
                    if session.stop_flag.is_set():
                        proc.terminate()
                        break
                rc = proc.wait(timeout=30)
                err_thread.join(timeout=3)
                if session.status == "paused" or session.stop_flag.is_set():
                    session.status = "paused"
                    session.bus.emit("status", body="paused", detail="pi 进程已停止")
                elif rc == 0:
                    session.status = "done"
                    session.bus.emit("status", body="done", detail="pi finished")
                else:
                    tail = "\n".join(self._stderr.get(session.id, [])[-12:])
                    session.status = "error"
                    session.bus.emit("error", title=f"pi exit {rc}", body=_short(tail or "no stderr"))
            except Exception as exc:
                session.status = "error"
                session.bus.emit("error", title=type(exc).__name__, body=_short(str(exc)))
                session.bus.emit("error", title="traceback", body=_short(traceback.format_exc(), 2500))
            finally:
                self._procs.pop(session.id, None)

        t = threading.Thread(target=runner, daemon=True)
        session.thread = t
        t.start()

    def _join_previous(self, session: Session) -> None:
        prev = session.thread
        if prev is not None and prev.is_alive() and prev is not threading.current_thread():
            prev.join(timeout=5)

    def chat(self, session: Session, message: str, first: bool = False) -> dict:
        session.meta["chat"] = True
        self.start(session, prompt=message, chat=True, resume=not first)
        return {"result": "started"}

    def pause(self, session: Session) -> dict:
        proc = self._procs.get(session.id)
        session.status = "paused"
        session.bus.emit("status", body="pausing", detail="终止 pi 进程")
        if proc is not None and proc.poll() is None:
            proc.terminate()
        return {"result": "pause requested"}

    def resume(self, session: Session) -> dict:
        session.bus.emit("status", body="running", detail="pi 无检查点恢复，重新启动同一工作区")
        self.start(session)
        return {"result": "restarted"}

    def approve(self, session: Session) -> dict:
        session.bus.emit("status", body="running", detail="pi 无内置审批门，无需批准")
        return {"result": "pi has no approval gate"}

    def reject(self, session: Session) -> dict:
        session.status = "paused"
        session.bus.emit("status", body="rejected", detail="pi 无内置审批门，已标记拒绝")
        return {"result": "marked rejected"}

    def snapshot(self, session: Session) -> dict:
        events = session.bus.history()
        tool_calls = sum(1 for e in events if e.get("kind") == "tool_call")
        messages = sum(1 for e in events if e.get("kind") == "message")
        tok = self._tokens.get(session.id, {"input": 0, "output": 0})
        return {
            "status": session.status,
            "message_count": messages,
            "tool_calls": tool_calls,
            "checkpoints": 0,
            "todos": [],
            "condensations": 0,
            "meta": {
                "variant": self.variant,
                "model": "mock" if session.meta.get("mode") != "real" else "real",
                "mcp": bool(session.meta.get("mcp")),
                "skills": ["arena-verify"],
                "input_tokens": tok["input"],
                "output_tokens": tok["output"],
                "note": "pi 无检查点恢复；resume 会重新启动同一工作区",
            },
            "files": _list_files(Path(session.workspace)),
        }
