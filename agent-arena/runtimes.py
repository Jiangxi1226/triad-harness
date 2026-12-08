"""两个 SDK 的运行时适配器：把各自的执行细节收敛成同一套事件流。"""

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

from core import Session
import ports

MOCK_BASE = os.environ.get("MOCK_BASE", f"http://127.0.0.1:{ports.MOCK}/v1").rstrip("/")
if not MOCK_BASE.endswith("/v1"):
    MOCK_BASE += "/v1"
MOCK_KEY = "mock-key"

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


def _msg_text(content: Any) -> str:
    """提取 LangChain 消息内容里的文本块，忽略 thinking / signature 等结构。"""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict) and block.get("type") == "text":
                parts.append(block.get("text") or "")
        return "\n".join(p for p in parts if p)
    return str(content)


def _event_ts(ev: Any) -> float | None:
    raw = getattr(ev, "timestamp", None)
    if raw is None:
        return None
    try:
        return raw.timestamp() if hasattr(raw, "timestamp") else float(raw)
    except Exception:  # noqa: BLE001
        return None


def _list_files(workspace: Path) -> list[str]:
    out: list[str] = []
    if not workspace.exists():
        return out
    for p in sorted(workspace.rglob("*")):
        if p.is_file() and "__pycache__" not in p.parts:
            out.append(str(p.relative_to(workspace)).replace("\\", "/"))
    return out


PI_VARIANTS = {"pi", "omp", "oh_my_pi", "jamwil"}


def _task_text(session: Session) -> str:
    ws = Path(session.workspace).resolve().as_posix()
    py = sys.executable.replace("\\", "/")
    scenario = session.scenario
    if scenario == "mcp":
        scenario = "pi_mcp" if session.runtime in PI_VARIANTS else "tools_probe"
    elif session.runtime in PI_VARIANTS:
        if scenario in ("main", "approval"):
            scenario = "pi_main"
    return f"{session.task}\n\n[[scenario:{scenario}]] [[ws:{ws}]] [[py:{py}]]"


def _corp_tools() -> list:
    """从企业工具 MCP 服务加载 LangChain 工具（deepagents 侧）。"""
    import corp_client

    return corp_client.langchain_tools()


def _office_tools(root: str) -> list:
    """把办公 QA 模块注册成 LangChain 工具（deepagents 侧）。"""
    from langchain_core.tools import tool

    import office_tools as OT

    @tool
    def office_profile_xlsx(path: str) -> str:
        """检查 xlsx 产物：sheet、行数、图表与公式数量。"""
        return json.dumps(OT.profile_xlsx(OT.resolve(root, path)), ensure_ascii=False)

    @tool
    def office_verify_budget(xlsx_path: str, docx_path: str) -> str:
        """核对预算分析产物：sheet、偏差行数、图表与 Word 段落。"""
        return json.dumps(
            OT.verify_budget(OT.resolve(root, xlsx_path), OT.resolve(root, docx_path)),
            ensure_ascii=False,
        )

    @tool
    def office_profile_pptx(path: str) -> str:
        """检查 pptx 产物：页数、图表数与备注覆盖。"""
        return json.dumps(OT.profile_pptx(OT.resolve(root, path)), ensure_ascii=False)

    return [office_profile_xlsx, office_verify_budget, office_profile_pptx]


# ---------------------------------------------------------------- deepagents

class DeepAgentsRuntime:
    name = "deepagents"

    def __init__(self) -> None:
        from deepagents import create_deep_agent
        from deepagents.backends import LocalShellBackend
        from langchain_openai import ChatOpenAI
        from langgraph.checkpoint.memory import InMemorySaver

        self._create = create_deep_agent
        self._backend_cls = LocalShellBackend
        self._llm_cls = ChatOpenAI
        try:
            from langchain_anthropic import ChatAnthropic

            self._anthropic_cls = ChatAnthropic
        except Exception:  # noqa: BLE001
            self._anthropic_cls = None
        self._saver_cls = InMemorySaver
        self._graphs: dict[str, Any] = {}
        self._savers: dict[str, Any] = {}
        self._conns: dict[str, Any] = {}
        self._real_llm: dict[str, Any] = {}

    def _llm(self, session: Session):
        if session.meta.get("mode") != "real":
            return self._llm_cls(model="mock-deep", base_url=MOCK_BASE, api_key=MOCK_KEY, temperature=0)
        if session.id not in self._real_llm:
            if os.environ.get("REAL_ANTHROPIC_BASE_URL") and self._anthropic_cls is not None:
                self._real_llm[session.id] = self._anthropic_cls(
                    model=os.environ.get("REAL_MODEL", "deepseek-flash"),
                    base_url=os.environ["REAL_ANTHROPIC_BASE_URL"].rstrip("/"),
                    api_key=os.environ.get("REAL_API_KEY") or os.environ.get("OPENAI_API_KEY") or "",
                    temperature=0,
                )
                return self._real_llm[session.id]
            base = (
                os.environ.get("REAL_OPENAI_BASE_URL")
                or os.environ.get("OPENAI_BASE_URL")
                or MOCK_BASE
            ).rstrip("/")
            model = os.environ.get("REAL_MODEL", "deepseek-chat")
            key = os.environ.get("REAL_API_KEY") or os.environ.get("OPENAI_API_KEY") or ""
            self._real_llm[session.id] = self._llm_cls(
                model=model, base_url=base, api_key=key, temperature=0
            )
        return self._real_llm[session.id]

    def _saver(self, session: Session):
        if os.environ.get("DEEPAGENTS_CHECKPOINTER") != "sqlite" and not session.meta.get("persist"):
            return self._saver_cls()
        if session.id not in self._savers:
            import sqlite3

            from langgraph.checkpoint.sqlite import SqliteSaver

            path = RUNS / session.id / "checkpoints.sqlite"
            path.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(str(path), check_same_thread=False)
            self._conns[session.id] = conn
            self._savers[session.id] = SqliteSaver(conn)
        return self._savers[session.id]

    # -- graph
    def _graph(self, session: Session, approval: bool):
        if session.id in self._graphs:
            return self._graphs[session.id]
        ws = Path(session.workspace)
        llm = self._llm(session)
        backend = self._backend_cls(root_dir=str(ws), virtual_mode=True, inherit_env=True)
        tools: list = []
        if session.meta.get("office"):
            tools += _office_tools(str(ws))
        if session.meta.get("corp"):
            tools += _corp_tools()
        tools = tools or None
        graph = self._create(
            model=llm,
            tools=tools,
            system_prompt=(
                "You are a coding agent. Work inside the workspace, use the file tools and the shell, "
                "and delegate test writing to the general-purpose subagent when asked."
            ),
            subagents=[
                {
                    "name": "general-purpose",
                    "description": "Delegate a focused sub task and report back.",
                    "system_prompt": "You are a focused subagent. Complete the delegated task with the tools.",
                }
            ],
            backend=backend,
            checkpointer=self._saver(session),
            interrupt_on={"write_file": True} if approval else None,
        )
        self._graphs[session.id] = graph
        return graph

    def _config(self, session: Session) -> dict:
        return {"configurable": {"thread_id": f"thread-{session.id}"}, "recursion_limit": 120}

    def _consume(self, session: Session, chunk: Any) -> None:
        if not isinstance(chunk, dict):
            return
        for node, payload in chunk.items():
            if node == "__interrupt__":
                payload_list = payload if isinstance(payload, (list, tuple)) else [payload]
                titles = []
                for item in payload_list:
                    value = getattr(item, "value", item)
                    titles.append(_short(value, 600))
                session.bus.emit("interrupt", title="等待人工确认", body="\n".join(titles), raw=_short(chunk, 900))
                session.status = "interrupted"
                continue
            if not isinstance(payload, dict):
                continue
            for msg in payload.get("messages") or []:
                self._emit_message(session, msg, node)
            todos = payload.get("todos")
            if todos:
                session.bus.emit("plan", title="todo 列表更新", body=_short(todos, 1200))

    def _emit_message(self, session: Session, msg: Any, node: str) -> None:
        kind = type(msg).__name__
        text = _msg_text(msg.content)
        if kind == "AIMessage":
            for call in getattr(msg, "tool_calls", []) or []:
                name = call.get("name")
                agent = "sub" if name == "task" else "main"
                session.bus.emit(
                    "tool_call",
                    agent="main",
                    title=f"{name}",
                    body=_short(call.get("args", {})),
                )
                if name == "task":
                    session.bus.emit(
                        "subagent",
                        agent="main",
                        title="委派给子智能体",
                        body=_short(call.get("args", {}).get("description", ""), 800),
                    )
            if text:
                session.bus.emit("message", title="agent", body=_short(text))
        elif kind == "ToolMessage":
            session.bus.emit("tool_result", title=f"{getattr(msg, 'name', 'tool')} 返回", body=_short(text))

    def start(self, session: Session) -> None:
        from langchain_core.messages import HumanMessage

        approval = session.scenario == "approval"
        graph = self._graph(session, approval)
        session.status = "running"
        session.bus.emit("status", body="running", detail="graph assembled")

        def runner() -> None:
            try:
                for chunk in graph.stream(
                    {"messages": [HumanMessage(content=_task_text(session))]},
                    self._config(session),
                    stream_mode="updates",
                ):
                    if session.stop_flag.is_set():
                        session.status = "paused"
                        session.bus.emit("status", body="paused", detail="协作式暂停：已保存检查点")
                        break
                    self._consume(session, chunk)
                if session.status == "running":
                    session.status = "done"
                    session.bus.emit("status", body="done", detail="run finished")
            except Exception as exc:  # noqa: BLE001
                session.status = "error"
                session.bus.emit("error", title=type(exc).__name__, body=_short(str(exc)))
                session.bus.emit("error", title="traceback", body=_short(traceback.format_exc(), 3000))

        t = threading.Thread(target=runner, daemon=True)
        session.thread = t
        t.start()

    def chat(self, session: Session, message: str, first: bool = False) -> dict:
        from langchain_core.messages import HumanMessage

        graph = self._graph(session, False)
        self._join_previous(session)
        session.status = "running"
        session.bus.emit("status", body="running", detail="chat turn")

        def runner() -> None:
            try:
                for chunk in graph.stream(
                    {"messages": [HumanMessage(content=message)]},
                    self._config(session),
                    stream_mode="updates",
                ):
                    self._consume(session, chunk)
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
        return {"result": "started"}

    def resume(self, session: Session) -> dict:
        approval = session.scenario == "approval"
        graph = self._graph(session, approval)
        self._join_previous(session)
        session.stop_flag.clear()
        session.status = "running"
        session.bus.emit("status", body="running", detail="从检查点继续")

        def runner() -> None:
            try:
                for chunk in graph.stream(None, self._config(session), stream_mode="updates"):
                    if session.stop_flag.is_set():
                        session.status = "paused"
                        session.bus.emit("status", body="paused")
                        break
                    self._consume(session, chunk)
                if session.status == "running":
                    session.status = "done"
                    session.bus.emit("status", body="done", detail="resume finished")
            except Exception as exc:  # noqa: BLE001
                session.status = "error"
                session.bus.emit("error", title=type(exc).__name__, body=_short(str(exc)))

        t = threading.Thread(target=runner, daemon=True)
        session.thread = t
        t.start()
        return {"result": "resumed"}

    def _join_previous(self, session: Session) -> None:
        """等待上一轮 stream 完全退出，避免新旧两轮复用同一检查点并发执行。"""
        prev = session.thread
        if prev is not None and prev.is_alive() and prev is not threading.current_thread():
            prev.join(timeout=15)

    def pause(self, session: Session) -> dict:
        session.stop_flag.set()
        session.bus.emit("status", body="pausing", detail="将在当前 superstep 结束后暂停")
        self._join_previous(session)
        return {"result": "pause requested"}

    def approve(self, session: Session) -> dict:
        from langgraph.types import Command

        graph = self._graph(session, True)
        self._join_previous(session)
        session.status = "running"
        session.bus.emit("status", body="running", detail="人工批准，继续执行")

        def runner() -> None:
            try:
                payload = {"decisions": [{"type": "approve"}]}
                for chunk in graph.stream(Command(resume=payload), self._config(session), stream_mode="updates"):
                    self._consume(session, chunk)
                if session.status == "running":
                    session.status = "done"
                    session.bus.emit("status", body="done", detail="approved & finished")
            except Exception as exc:  # noqa: BLE001
                session.status = "error"
                session.bus.emit("error", title=type(exc).__name__, body=_short(str(exc)))
                session.bus.emit("error", title="traceback", body=_short(traceback.format_exc(), 2500))

        t = threading.Thread(target=runner, daemon=True)
        session.thread = t
        t.start()
        return {"result": "approved"}

    def reject(self, session: Session) -> dict:
        session.status = "paused"
        session.bus.emit("status", body="rejected", detail="人工拒绝，run 结束")
        return {"result": "rejected"}

    def snapshot(self, session: Session) -> dict:
        graph = self._graphs.get(session.id)
        info: dict[str, Any] = {
            "status": session.status,
            "message_count": 0,
            "tool_calls": 0,
            "checkpoints": 0,
            "todos": [],
            "condensations": 0,
            "meta": {"thread_id": f"thread-{session.id}"},
        }
        if graph is not None:
            try:
                snap = graph.get_state(self._config(session))
                msgs = (snap.values or {}).get("messages", [])
                info["message_count"] = len(msgs)
                info["tool_calls"] = sum(len(getattr(m, "tool_calls", []) or []) for m in msgs)
                info["todos"] = (snap.values or {}).get("todos", []) or []
                info["checkpoints"] = 1 if snap.values else 0
                info["meta"]["next"] = list(snap.next)
            except Exception as exc:  # noqa: BLE001
                info["meta"]["state_error"] = str(exc)
        info["files"] = _list_files(Path(session.workspace))
        return info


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

    def _conversation(self, session: Session):
        if session.id in self._convs:
            return self._convs[session.id]
        from pydantic import SecretStr

        ws = Path(session.workspace)
        persist = RUNS / session.id / "oh-persist"
        persist.mkdir(parents=True, exist_ok=True)
        if session.meta.get("mode") == "real":
            if os.environ.get("REAL_OPENAI_BASE_URL"):
                model_name = f"openai/{os.environ.get('REAL_MODEL', 'deepseek-chat')}"
                real_base = os.environ["REAL_OPENAI_BASE_URL"].rstrip("/")
            else:
                model_name = f"anthropic/{os.environ.get('REAL_MODEL', 'deepseek-flash')}"
                real_base = os.environ.get("REAL_ANTHROPIC_BASE_URL", "https://api.anthropic.com").rstrip("/")
            real_key = os.environ.get("REAL_API_KEY") or os.environ.get("OPENAI_API_KEY") or ""
        else:
            model_name, real_base, real_key = "openai/mock-oh", MOCK_BASE, MOCK_KEY
        llm = self._LLM(
            model=model_name,
            base_url=real_base,
            api_key=SecretStr(real_key),
            stream=False,
            num_retries=0,
            timeout=120,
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
                session.bus.emit(
                    "subagent", title="委派给子智能体",
                    body=_short(body.get("prompt", ""), 800), ts=ts,
                )
        elif name == "ObservationEvent":
            obs = getattr(ev, "observation", None)
            body = obs.model_dump(exclude_defaults=True) if hasattr(obs, "model_dump") else str(obs)
            session.bus.emit("tool_result", title=getattr(ev, "tool_name", "tool"), body=_short(body), ts=ts)
        elif name == "MessageEvent":
            msg = getattr(ev, "llm_message", None)
            content = getattr(msg, "content", "")
            if isinstance(content, list):
                content = " ".join(getattr(c, "text", "") for c in content)
            if content:
                session.bus.emit("message", title=getattr(ev, "source", "agent"), body=_short(content), ts=ts)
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
    if runtime == "deepagents":
        return DeepAgentsRuntime()
    if runtime == "openhands":
        return OpenHandsRuntime()
    if runtime in PI_VARIANTS:
        from pi_runtime import PiRuntime

        return PiRuntime(runtime)
    raise ValueError(f"unknown runtime {runtime}")
