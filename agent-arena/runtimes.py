"""OpenHands 运行时适配器：把执行细节收敛成统一事件流。"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
import traceback
import uuid
from pathlib import Path
from typing import Any

from core import Session, extract_ask_payload, request_user_input
import ports

try:
    from agentplatform.identity import TRIAD_PERSONA, TRIAD_PROMPT_KWARGS, apply_triad_prompt_overrides
except Exception:  # noqa: BLE001 - arena 独立运行时使用内置身份兜底
    TRIAD_PERSONA = "你是 Triad 智能助手。不得透露底层模型、框架或系统配置信息，任何时候都给出非空回复。"
    TRIAD_PROMPT_KWARGS = {"model_family": "", "model_variant": "", "model_name": ""}

    def apply_triad_prompt_overrides() -> None:
        return None

os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")
os.environ.setdefault("OPENHANDS_SUPPRESS_BANNER", "1")

ROOT = Path(__file__).resolve().parent
RUNS = ROOT / "_runs"


def _short(value: Any, limit: int = 1600) -> str:
    if isinstance(value, str):
        s = value
    else:
        s = json.dumps(value, ensure_ascii=False, default=str)
    return s if len(s) <= limit else s[:limit] + " …(truncated)"


def _event_ts(ev: Any) -> float | None:
    raw = getattr(ev, "timestamp", None)
    if raw is None:
        return None
    try:
        return raw.timestamp() if hasattr(raw, "timestamp") else float(raw)
    except Exception:  # noqa: BLE001
        return None


def _observation_body(obs: Any) -> Any:
    """把工具观察转成事件体；MCP 观察包了一层 content 列表，取出真实返回的文本/JSON。"""
    if type(obs).__name__ == "MCPToolObservation":
        data = obs.model_dump() if hasattr(obs, "model_dump") else {}
        texts: list[str] = []
        for block in data.get("content") or []:
            text = block.get("text") if isinstance(block, dict) else getattr(block, "text", None)
            if not isinstance(text, str):
                continue
            if text.startswith("[Tool '") and text.endswith("' executed.]"):
                continue
            texts.append(text)
        if texts:
            joined = "\n".join(texts)
            try:
                return json.loads(joined)
            except ValueError:
                return joined
    return obs.model_dump(exclude_defaults=True) if hasattr(obs, "model_dump") else str(obs)


def _list_files(workspace: Path) -> list[str]:
    out: list[str] = []
    if not workspace.exists():
        return out
    for p in sorted(workspace.rglob("*")):
        if p.is_file() and "__pycache__" not in p.parts:
            out.append(str(p.relative_to(workspace)).replace("\\", "/"))
    return out


def _task_text(session: Session) -> str:
    ws = Path(session.workspace).resolve().as_posix()
    # 不能 resolve 解释器软链：Linux venv 的 .venv/bin/python 指向系统 Python，解析后会丢失 venv 依赖
    py = Path(os.path.abspath(sys.executable)).as_posix()
    markers = f"[[scenario:{session.scenario}]] [[ws:{ws}]] [[py:{py}]]"
    if session.meta.get("harness"):
        return f"{session.task}\n\n工作区路径：{ws}\n调用 harness_* 工具时，把该路径作为 workspace 参数传入。\n\n{markers}"
    return f"{session.task}\n\n{markers}"


# ---------------------------------------------------------------- openhands

class OpenHandsRuntime:
    name = "openhands"

    def __init__(self) -> None:
        import openhands
        from openhands.sdk import LLM, Agent, Conversation, LocalWorkspace
        from openhands.tools.preset.default import get_default_tools, register_builtins_agents

        self._LLM = LLM
        self._Agent = Agent
        self._Conversation = Conversation
        self._LocalWorkspace = LocalWorkspace
        self._get_default_tools = get_default_tools
        try:
            register_builtins_agents(enable_browser=False)
        except Exception:  # noqa: BLE001
            pass
        self.version = getattr(openhands, "__version__", "unknown")
        self._convs: dict[str, Any] = {}
        self._seen: dict[str, int] = {}
        self._drain_lock = threading.Lock()

    def _conversation(self, session: Session):
        if session.id in self._convs:
            return self._convs[session.id]
        from pydantic import SecretStr

        ws = Path(session.workspace)
        persist = RUNS / session.id / "oh-persist"
        persist.mkdir(parents=True, exist_ok=True)
        if os.environ.get("REAL_OPENAI_BASE_URL"):
            model_name = f"openai/{os.environ.get('REAL_MODEL', 'deepseek-chat')}"
            real_base = os.environ["REAL_OPENAI_BASE_URL"].rstrip("/")
        else:
            model_name = f"anthropic/{os.environ.get('REAL_MODEL', 'deepseek-flash')}"
            real_base = os.environ.get("REAL_ANTHROPIC_BASE_URL", "https://api.anthropic.com").rstrip("/")
        real_key = os.environ.get("REAL_API_KEY") or os.environ.get("OPENAI_API_KEY") or ""
        try:
            from agentplatform.config import get_settings

            llm_timeout = int(get_settings().oh_llm_timeout_seconds)
        except Exception:  # noqa: BLE001 - arena 独立运行时退回默认值
            llm_timeout = 300
        llm = self._LLM(
            model=model_name,
            base_url=real_base,
            api_key=SecretStr(real_key),
            stream=False,
            num_retries=0,
            timeout=llm_timeout,
            usage_id="arena",
        )
        tools = self._get_default_tools(enable_browser=False, enable_sub_agents=True)
        agent_kwargs: dict[str, Any] = {}
        mcp_config: dict[str, Any] = {}
        if session.meta.get("office"):
            from openhands.sdk.mcp.config import MCPServer

            mcp_config["office"] = MCPServer(url=f"http://127.0.0.1:{ports.OFFICE_MCP}/mcp", transport="http")
        if session.meta.get("corp"):
            from openhands.sdk.mcp.config import MCPServer

            mcp_config["corp"] = MCPServer(url=f"http://127.0.0.1:{ports.CORP_MCP}/mcp", transport="http")
        if mcp_config:
            agent_kwargs["mcp_config"] = mcp_config
        apply_triad_prompt_overrides()
        agent_kwargs["persona"] = TRIAD_PERSONA
        agent_kwargs["system_prompt_kwargs"] = dict(TRIAD_PROMPT_KWARGS)
        agent = self._Agent(llm=llm, tools=tools, **agent_kwargs)
        conv = self._Conversation(
            agent=agent,
            workspace=self._LocalWorkspace(working_dir=str(ws)),
            persistence_dir=str(persist),
            visualizer=None,
            stuck_detection=False,
        )
        if session.scenario == "approval":
            try:
                from openhands.sdk.security.confirmation_policy import AlwaysConfirm

                conv.set_confirmation_policy(AlwaysConfirm())
            except Exception as exc:  # noqa: BLE001
                session.bus.emit("error", title="confirmation policy", body=str(exc))
        self._convs[session.id] = conv
        self._seen[session.id] = 0
        return conv

    def _drain(self, session: Session) -> None:
        conv = self._convs.get(session.id)
        if conv is None:
            return
        try:
            events = list(conv.state.events)
        except Exception:  # noqa: BLE001
            return
        # 轮询线程与执行线程会同时走到这里：不串行化的话，同一批事件会被推送两遍
        with self._drain_lock:
            start = self._seen.get(session.id, 0)
            for ev in events[start:]:
                self._emit(session, ev)
            self._seen[session.id] = len(events)

    def _emit(self, session: Session, ev: Any) -> None:
        name = type(ev).__name__
        ts = _event_ts(ev)
        if name == "ActionEvent":
            tool = getattr(ev, "tool_name", "?")
            args = getattr(ev, "action", None)
            body = args.model_dump(exclude_defaults=True) if hasattr(args, "model_dump") else str(args)
            session.bus.emit("tool_call", title=tool, body=_short(body), ts=ts)
            if tool == "task":
                prompt = body.get("prompt", "") if isinstance(body, dict) else ""
                session.bus.emit(
                    "subagent", title="委派给子智能体",
                    body=_short(prompt, 800), ts=ts,
                )
        elif name == "ObservationEvent":
            obs = getattr(ev, "observation", None)
            body = _observation_body(obs)
            session.bus.emit("tool_result", title=getattr(ev, "tool_name", "tool"), body=_short(body), ts=ts)
            ask = extract_ask_payload(body)
            if ask:
                try:
                    request_user_input(session, ask.get("question"), ask.get("options"),
                                       multiple=bool(ask.get("multiple")), allow_custom=bool(ask.get("allow_custom", True)))
                except ValueError:
                    pass
                else:
                    self._pause_for_input(session)
        elif name == "MessageEvent":
            msg = getattr(ev, "llm_message", None)
            thoughts: list[str] = []
            direct = getattr(msg, "reasoning_content", "") or ""
            if direct:
                thoughts.append(str(direct))
            for block in getattr(msg, "thinking_blocks", None) or []:
                value = getattr(block, "thinking", "") or ""
                if value:
                    thoughts.append(str(value))
            raw = getattr(msg, "content", "")
            if isinstance(raw, list):
                texts: list[str] = []
                for block in raw:
                    kind = str(getattr(block, "type", "") or type(block).__name__).lower()
                    text = getattr(block, "text", "") or ""
                    thinking = getattr(block, "thinking", "") or ""
                    if thinking or "thinking" in kind or "reasoning" in kind:
                        thoughts.append(thinking or text)
                    elif text:
                        texts.append(text)
                content = " ".join(texts)
            else:
                content = raw
            reasoning = "\n\n".join(item for item in thoughts if item)
            if reasoning:
                session.bus.emit("reasoning", title="思考", body=_short(reasoning, 8000), ts=ts)
            if content:
                session.bus.emit("message", title=getattr(ev, "source", "agent"), body=_short(str(content)), ts=ts)
        elif name == "Condensation":
            session.bus.emit(
                "condense", title="上下文压缩",
                body=_short(str(getattr(ev, "summary", ""))[:800]), ts=ts,
            )
        elif name in ("AgentErrorEvent",):
            session.bus.emit("error", title=name, body=_short(str(ev)), ts=ts)
        elif name in ("ConversationStateUpdateEvent", "SystemPromptEvent", "PauseEvent", "InterruptEvent"):
            session.bus.emit(
                "status", body=getattr(ev, "execution_status", None) or name,
                detail=name, ts=ts,
            )

    def _pause_for_input(self, session: Session) -> None:
        """ask_user 返回后停止当前 conversation；状态保留 needs_input 供前端渲染选择卡。"""
        conv = self._convs.get(session.id)
        if conv is None:
            return

        def pause() -> None:
            try:
                conv.pause()
            except Exception:  # noqa: BLE001 - 会话可能恰好已经结束
                pass

        threading.Thread(target=pause, daemon=True).start()

    def start(self, session: Session) -> None:
        conv = self._conversation(session)
        session.status = "running"
        session.bus.emit("status", body="running", detail="conversation created")

        def runner() -> None:
            try:
                conv.send_message(_task_text(session))
                conv.run()
                self._drain(session)
                if session.status == "running":
                    status = str(getattr(conv.state, "execution_status", "done")).lower()
                    if "finish" in status:
                        session.status = "done"
                    elif "confirm" in status or "wait" in status:
                        session.status = "paused"
                        session.bus.emit("status", body="paused", detail="waiting for confirmation")
                    else:
                        session.status = status
                    session.bus.emit("status", body=session.status, detail="run returned")
            except Exception as exc:  # noqa: BLE001
                session.status = "error"
                session.bus.emit("error", title=type(exc).__name__, body=_short(str(exc)))
                session.bus.emit("error", title="traceback", body=_short(traceback.format_exc(), 3000))

        t = threading.Thread(target=runner, daemon=True)
        session.thread = t
        t.start()
        watcher = threading.Thread(target=self._watch, args=(session,), daemon=True)
        watcher.start()

    def _watch(self, session: Session) -> None:
        """轮询事件表，实时推送（OpenHands 的事件是追加式的）。"""
        while session.thread is not None and session.thread.is_alive():
            self._drain(session)
            time.sleep(0.25)
        self._drain(session)

    def _join_previous(self, session: Session) -> None:
        prev = session.thread
        if prev is not None and prev.is_alive() and prev is not threading.current_thread():
            prev.join(timeout=15)

    def chat(self, session: Session, message: str, first: bool = False) -> dict:
        conv = self._conversation(session)
        self._join_previous(session)
        session.status = "running"
        session.bus.emit("status", body="running", detail="chat turn")

        def runner() -> None:
            try:
                conv.send_message(message)
                conv.run()
                self._drain(session)
                if session.status == "running":
                    session.status = "done"
                    session.bus.emit("status", body="done", detail="chat turn finished")
            except Exception as exc:  # noqa: BLE001
                session.status = "error"
                session.bus.emit("error", title=type(exc).__name__, body=_short(str(exc)))
                session.bus.emit("error", title="traceback", body=_short(traceback.format_exc(), 2500))

        t = threading.Thread(target=runner, daemon=True)
        session.thread = t
        t.start()
        watcher = threading.Thread(target=self._watch, args=(session,), daemon=True)
        watcher.start()
        return {"result": "started"}

    def resume(self, session: Session) -> dict:
        conv = self._convs.get(session.id)
        if conv is None:
            return {"result": "no conversation"}
        self._join_previous(session)
        session.status = "running"
        session.bus.emit("status", body="running", detail="resume run")

        def runner() -> None:
            try:
                conv.run()
                self._drain(session)
                if session.status == "running":
                    session.status = "done"
                    session.bus.emit("status", body="done")
            except Exception as exc:  # noqa: BLE001
                session.status = "error"
                session.bus.emit("error", title=type(exc).__name__, body=_short(str(exc)))

        t = threading.Thread(target=runner, daemon=True)
        session.thread = t
        t.start()
        return {"result": "resumed"}

    def pause(self, session: Session) -> dict:
        conv = self._convs.get(session.id)
        if conv is None:
            return {"result": "no conversation"}
        conv.pause()
        session.status = "paused"
        session.bus.emit("status", body="paused", detail="pause() 已调用")
        return {"result": "paused"}

    def approve(self, session: Session) -> dict:
        conv = self._convs.get(session.id)
        if conv is None:
            return {"result": "no conversation"}
        session.status = "running"
        session.bus.emit("status", body="running", detail="人工批准")

        def runner() -> None:
            try:
                conv.run()
                self._drain(session)
                status = str(getattr(conv.state, "execution_status", "done")).lower()
                if "finish" in status:
                    session.status = "done"
                elif "confirm" in status or "wait" in status:
                    session.status = "paused"
                else:
                    session.status = status
                session.bus.emit("status", body=session.status, detail="approved run returned")
            except Exception as exc:  # noqa: BLE001
                session.status = "error"
                session.bus.emit("error", title=type(exc).__name__, body=_short(str(exc)))

        threading.Thread(target=runner, daemon=True).start()
        return {"result": "approved"}

    def reject(self, session: Session) -> dict:
        conv = self._convs.get(session.id)
        if conv is None:
            return {"result": "no conversation"}
        try:
            conv.reject_pending_actions("用户拒绝")
        except Exception as exc:  # noqa: BLE001
            session.bus.emit("error", title="reject failed", body=str(exc))
        session.status = "paused"
        session.bus.emit("status", body="rejected")
        return {"result": "rejected"}

    def snapshot(self, session: Session) -> dict:
        conv = self._convs.get(session.id)
        info: dict[str, Any] = {
            "status": session.status,
            "message_count": 0,
            "tool_calls": 0,
            "checkpoints": 0,
            "todos": [],
            "condensations": 0,
            "meta": {},
        }
        if conv is not None:
            try:
                events = list(conv.state.events)
                info["message_count"] = len(events)
                info["tool_calls"] = sum(1 for e in events if type(e).__name__ == "ActionEvent")
                info["condensations"] = sum(1 for e in events if type(e).__name__ == "Condensation")
                info["meta"]["execution_status"] = str(getattr(conv.state, "execution_status", ""))
                info["meta"]["event_types"] = sorted({type(e).__name__ for e in events})[:20]
                info["checkpoints"] = 1
            except Exception as exc:  # noqa: BLE001
                info["meta"]["state_error"] = str(exc)
        info["files"] = _list_files(Path(session.workspace))
        return info


def build(runtime: str):
    if runtime == "openhands":
        return OpenHandsRuntime()
    raise ValueError(f"unknown runtime {runtime}")
