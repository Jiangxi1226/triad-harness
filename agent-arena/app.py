"""Agent Arena Web 服务：同一任务并行驱动 deepagents / openhands，并输出事件流。"""

from __future__ import annotations

import asyncio
import json
import os
import threading
import time
import uuid
from pathlib import Path

import uvicorn
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse, StreamingResponse
from pydantic import BaseModel

from core import Session
import catalog
import ports
import runtimes as RT

ROOT = Path(__file__).resolve().parent
RUNS = ROOT / "_runs"
RUNS.mkdir(exist_ok=True)
STATIC = ROOT / "static"

app = FastAPI(title="Agent Arena")

sessions: dict[str, Session] = {}
adapters: dict[str, object] = {}
_lock = threading.Lock()


class CreateReq(BaseModel):
    runtime: str
    scenario: str = "main"
    task: str
    mode: str = "mock"
    mcp: bool = False
    persist: bool = False


class ChatReq(BaseModel):
    runtime: str
    mode: str = "mock"
    mcp: bool = False
    persist: bool = True


class ChatMsg(BaseModel):
    text: str


class AutomationReq(BaseModel):
    runtime: str = "deepagents"
    mode: str = "mock"
    scenario: str = "main"
    task: str = ""
    payload: dict = {}


def _adapter(runtime: str):
    with _lock:
        if runtime not in adapters:
            adapters[runtime] = RT.build(runtime)
        return adapters[runtime]


@app.get("/", response_class=HTMLResponse)
def index() -> HTMLResponse:
    return HTMLResponse((STATIC / "index.html").read_text(encoding="utf-8"))


@app.get("/chat", response_class=HTMLResponse)
def chat_page() -> HTMLResponse:
    return HTMLResponse((STATIC / "chat.html").read_text(encoding="utf-8"))


@app.get("/inbox", response_class=HTMLResponse)
def inbox_page() -> HTMLResponse:
    return HTMLResponse((STATIC / "inbox.html").read_text(encoding="utf-8"))


@app.get("/api/ecosystem")
def ecosystem() -> dict:
    path = ROOT.parent / "artifacts" / "ecosystem" / "summary.json"
    if not path.exists():
        return {"total": 0, "pass": 0, "partial": 0, "blocked": 0, "probes": []}
    return json.loads(path.read_text(encoding="utf-8"))


@app.get("/api/automation/health")
def automation_health() -> dict:
    return {"ok": True, "platforms": ["github", "slack", "manual"], "mode": "local-webhook"}


@app.post("/api/automation/{platform}")
def automation_trigger(platform: str, req: AutomationReq) -> dict:
    payload = req.payload or {}
    task = req.task
    if not task and platform == "github":
        issue = payload.get("issue") or {}
        task = f"{issue.get('title', '')}\n\n{issue.get('body', '')}".strip()
    if not task and platform == "slack":
        task = ((payload.get("event") or {}).get("text") or "").strip()
    if not task:
        raise HTTPException(400, "无法从 payload 提取任务，请传 task")
    sid = uuid.uuid4().hex[:10]
    ws = RUNS / sid / "workspace"
    ws.mkdir(parents=True, exist_ok=True)
    session = Session(
        id=sid,
        runtime=req.runtime,
        scenario=req.scenario,
        task=task,
        workspace=str(ws),
        meta={"mode": req.mode, "automation": platform, "persist": False},
    )
    sessions[sid] = session
    _adapter(req.runtime).start(session)
    return {"id": sid, "platform": platform, "runtime": req.runtime, "task": task}


@app.get("/api/health")
def health() -> dict:
    from importlib.metadata import version

    from mock_llm import CALL_LOG

    return {
        "ok": True,
        "mock_calls": len(CALL_LOG),
        "deepagents": version("deepagents"),
        "openhands": version("openhands-sdk"),
        "catalog": len(catalog.CATALOG),
        "real_model_configured": bool(
            os.environ.get("REAL_API_KEY")
            or os.environ.get("OPENAI_API_KEY")
            or os.environ.get("REAL_ANTHROPIC_BASE_URL")
        ),
    }


@app.get("/api/catalog")
def catalog_api() -> dict:
    return catalog.catalog_payload()


@app.get("/api/matrix")
def matrix() -> dict:
    path = ROOT / "tests" / "matrix.json"
    if not path.exists():
        return {"rows": []}
    return json.loads(path.read_text(encoding="utf-8"))


@app.get("/api/sessions")
def list_sessions() -> dict:
    return {"sessions": [s.public() for s in sessions.values()]}


@app.post("/api/sessions")
def create(req: CreateReq) -> dict:
    sid = uuid.uuid4().hex[:10]
    ws = RUNS / sid / "workspace"
    ws.mkdir(parents=True, exist_ok=True)
    meta = {"mode": req.mode, "mcp": req.mcp, "persist": req.persist}
    if req.mcp:
        meta.update({"office": True, "corp": True})
    session = Session(
        id=sid,
        runtime=req.runtime,
        scenario=req.scenario,
        task=req.task,
        workspace=str(ws),
        meta=meta,
    )
    sessions[sid] = session
    adapter = _adapter(req.runtime)
    adapter.start(session)
    return {"id": sid, "workspace": str(ws), "runtime": req.runtime}


@app.post("/api/chat/sessions")
def create_chat(req: ChatReq) -> dict:
    sid = uuid.uuid4().hex[:10]
    ws = RUNS / sid / "workspace"
    ws.mkdir(parents=True, exist_ok=True)
    meta = {"mode": req.mode, "mcp": req.mcp, "persist": req.persist, "chat": True}
    if req.mcp:
        meta.update({"office": True, "corp": True})
    session = Session(
        id=sid,
        runtime=req.runtime,
        scenario="chat",
        task="",
        workspace=str(ws),
        meta=meta,
    )
    sessions[sid] = session
    return {"id": sid, "workspace": str(ws), "runtime": req.runtime}


@app.post("/api/chat/sessions/{sid}/messages")
def chat_message(sid: str, req: ChatMsg) -> dict:
    s = _get(sid)
    text = req.text.strip()
    if not text:
        raise HTTPException(400, "empty message")
    adapter = _adapter(s.runtime)
    chat = getattr(adapter, "chat", None)
    if chat is None:
        raise HTTPException(400, f"{s.runtime} does not support chat")
    first = not s.meta.get("chat_started")
    prompt = text if s.meta.get("mode") == "real" else f"{text}\n\n[[scenario:chat]]"
    s.bus.emit("message", agent="user", title="user", body=text)
    result = chat(s, prompt, first=first)
    s.meta["chat_started"] = True
    return {"id": sid, "result": result, "first": first}


@app.get("/api/sessions/{sid}/events")
def events(sid: str, since: int = 0) -> dict:
    s = _get(sid)
    return {"events": s.bus.history()[since:], "status": s.status}


@app.get("/api/sessions/{sid}/stream")
async def stream(sid: str, since: int = 0) -> StreamingResponse:
    s = _get(sid)

    async def gen():
        idx = since
        idle = 0
        while True:
            hist = s.bus.history()
            if idx < len(hist):
                for ev in hist[idx:]:
                    yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"
                idx = len(hist)
                idle = 0
            else:
                idle += 1
            if s.status in ("done", "error", "rejected", "paused", "interrupted") and idx >= len(hist):
                idle += 1
                if idle > 3:
                    yield f"data: {json.dumps({'seq': -1, 'ts': time.time(), 'kind': 'status', 'agent': 'main', 'title': '', 'body': s.status, 'data': {'final': True}}, ensure_ascii=False)}\n\n"
                    break
            await asyncio.sleep(0.2)

    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.post("/api/sessions/{sid}/pause")
def pause(sid: str) -> dict:
    s = _get(sid)
    return _adapter(s.runtime).pause(s)


@app.post("/api/sessions/{sid}/resume")
def resume(sid: str) -> dict:
    s = _get(sid)
    s.stop_flag.clear()
    return _adapter(s.runtime).resume(s)


@app.post("/api/sessions/{sid}/approve")
def approve(sid: str) -> dict:
    s = _get(sid)
    return _adapter(s.runtime).approve(s)


@app.post("/api/sessions/{sid}/reject")
def reject(sid: str) -> dict:
    s = _get(sid)
    return _adapter(s.runtime).reject(s)


@app.get("/api/sessions/{sid}/state")
def state(sid: str) -> dict:
    s = _get(sid)
    snap = _adapter(s.runtime).snapshot(s)
    snap.setdefault("status", s.status)
    return snap


@app.get("/api/sessions/{sid}/export")
def export(sid: str) -> dict:
    s = _get(sid)
    return {
        "session": s.public(),
        "events": s.bus.history(),
        "state": _adapter(s.runtime).snapshot(s),
    }


@app.get("/api/sessions/{sid}/file", response_class=PlainTextResponse)
def file(sid: str, path: str = Query(...)) -> PlainTextResponse:
    s = _get(sid)
    base = Path(s.workspace).resolve()
    target = (base / path).resolve()
    if not str(target).startswith(str(base)) or not target.is_file():
        raise HTTPException(404, "file not found")
    return PlainTextResponse(target.read_text(encoding="utf-8", errors="replace"))


def _get(sid: str) -> Session:
    s = sessions.get(sid)
    if s is None:
        raise HTTPException(404, "session not found")
    return s


def _start_mock() -> None:
    from mock_llm import app as mock_app

    server = uvicorn.Server(uvicorn.Config(mock_app, host="127.0.0.1", port=ports.MOCK, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()


def _start_mcp() -> None:
    import corp_mcp
    import office_mcp

    def serve(app_obj, port: int) -> None:
        try:
            app_obj.run(transport="http", host="127.0.0.1", port=port, show_banner=False)
        except Exception as exc:  # noqa: BLE001
            print(f"MCP {port} failed: {exc}")

    threading.Thread(target=serve, args=(office_mcp.mcp, ports.OFFICE_MCP), daemon=True).start()
    threading.Thread(target=serve, args=(corp_mcp.mcp, ports.CORP_MCP), daemon=True).start()


if __name__ == "__main__":
    _start_mock()
    _start_mcp()
    time.sleep(1.0)
    uvicorn.run(app, host="127.0.0.1", port=ports.APP, log_level="info")
