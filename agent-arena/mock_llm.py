"""OpenAI 兼容的脚本化 Mock LLM 服务。

两个 SDK（deepagents / openhands）都通过 OpenAI 协议访问本服务，
因此可以在完全离线、无 API Key 的情况下真实驱动 agent 循环：
模型决策是脚本化的，但工具调用、文件写入、shell 执行都是真实的。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import time
import uuid

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

import scenarios as SC

app = FastAPI(title="Agent Arena Mock LLM")

CALL_LOG: list[dict] = []
USAGE_LOG: list[dict] = []
REQUEST_LOG: list[dict] = []
LAST_REQUEST: dict = {}
INJECT: dict = {
    "mode": None,      # http_500 | http_429 | timeout | bad_json | unknown_tool | empty | truncated
    "turn": None,      # 只在该 turn 注入；None 表示首次调用
    "remaining": 0,    # 注入次数
    "delay": 3.0,      # timeout 模式的延迟秒数
    "status": 500,
}
AUX_PATTERNS = {
    "summary": ("summariz", "condens", "compact the conversation", "summary"),
    "title": ("generate a title", "conversation title", "short title"),
}


def _text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for p in content:
            if isinstance(p, dict) and isinstance(p.get("text"), str):
                parts.append(p["text"])
        return "\n".join(parts)
    return ""


def _aux_kind(messages: list[dict]) -> str | None:
    """只看最后一条 user 消息，避免系统提示里的 summarize/condense 误判。"""
    last_user = ""
    for m in reversed(messages):
        if m.get("role") == "user":
            last_user = _text(m.get("content"))
            break
    blob = last_user.lower()
    if not blob:
        return None
    if "conversation title" in blob or "generate a title" in blob or "short title" in blob:
        return "title"
    # OpenHands condenser：把事件列表直接作为 user 消息提交，没有 summarize 字样
    if "<event>" in blob and (
        "actionevent" in blob
        or "observationevent" in blob
        or "condensationsummaryevent" in blob
        or "now summarize the events" in blob
    ):
        return "summary"
    # pi 压缩：拆分轮次时的 turn-prefix 摘要、以及已有摘要时的增量更新请求（都不含 summarize 字样）
    if ("earlier context from an ongoing conversation" in blob
            or "context checkpoint summary" in blob
            or "incorporate into the existing summary" in blob):
        return "summary"
    # 压缩后的续跑消息：不当作摘要请求，也不让它重放脚本导致递归
    if "has been summarized" in blob or "condensed summary follows" in blob:
        return "post_compaction"
    if ("summariz" in blob or "condens" in blob or "compact the conversation" in blob) and (
        "conversation" in blob or "messages" in blob or "history" in blob or "context" in blob
    ):
        return "summary"
    return None


def _first_user(messages: list[dict]) -> str:
    for m in messages:
        if m.get("role") == "user":
            return _text(m.get("content"))
    return ""


def _conversation_key(model: str, messages: list[dict]) -> str:
    digest = hashlib.sha1(_first_user(messages).encode("utf-8")).hexdigest()[:12]
    return f"{model}|{digest}"


def _scenario_name(messages: list[dict]) -> str:
    first = _first_user(messages)
    if m := re.search(r"\[\[scenario:([a-zA-Z0-9_-]+)\]\]", first):
        return m.group(1)
    for m in messages:
        text = _text(m.get("content"))
        if hit := re.search(r"\[\[scenario:([a-zA-Z0-9_-]+)\]\]", text):
            return hit.group(1)
    return "main"


def _flavor(model: str) -> str:
    m = model.lower()
    if "pi" in m and "deep" not in m and "oh" not in m:
        return "pi"
    return "deep" if "deep" in m else "oh"


def _usage(messages: list[dict], out: str) -> dict:
    p = sum(len(_text(m.get("content"))) for m in messages) // 4
    c = len(out) // 4
    return {"prompt_tokens": p, "completion_tokens": c, "total_tokens": p + c}


def _log_usage(
    model: str,
    messages: list[dict],
    out: dict,
    finish: str,
    *,
    status: int = 200,
    turn: int = -1,
    t0: float = 0.0,
    key: str = "",
    scenario: str = "",
    tool_names: list | None = None,
    error: str | None = None,
) -> dict:
    usage = _usage(messages, json.dumps(out, ensure_ascii=False))
    row = {
        "ts": round(time.time(), 3),
        "duration_ms": round((time.time() - t0) * 1000, 1) if t0 else 0.0,
        "model": model,
        "key": key,
        "scenario": scenario,
        "turn": turn,
        "status": status,
        "finish": finish,
        "tools": tool_names or [],
        "prompt_tokens": usage["prompt_tokens"],
        "completion_tokens": usage["completion_tokens"],
        "total_tokens": usage["total_tokens"],
        "tool_calls": len(out.get("tool_calls") or []),
        "error": error,
    }
    USAGE_LOG.append(row)
    return row


def _sse(data: dict | str) -> str:
    if isinstance(data, str):
        return f"data: {data}\n\n"
    return f"data: {json.dumps(data, ensure_ascii=False)}\n\n"


async def _stream(body: dict, message: dict, finish: str):
    """OpenAI chat.completion.chunk 流，供 pi 等只支持流式的客户端使用。"""
    base = {
        "id": body["id"],
        "object": "chat.completion.chunk",
        "created": body["created"],
        "model": body["model"],
    }
    yield _sse({**base, "choices": [{"index": 0, "delta": {"role": "assistant"}, "finish_reason": None}]})
    content = message.get("content") or ""
    if content:
        yield _sse({**base, "choices": [{"index": 0, "delta": {"content": content}, "finish_reason": None}]})
    for i, call in enumerate(message.get("tool_calls") or []):
        yield _sse(
            {
                **base,
                "choices": [
                    {
                        "index": 0,
                        "delta": {"tool_calls": [{"index": i, **call}]},
                        "finish_reason": None,
                    }
                ],
            }
        )
    yield _sse({**base, "choices": [{"index": 0, "delta": {}, "finish_reason": finish}], "usage": body["usage"]})
    yield _sse("[DONE]")


def _completion(
    model: str,
    message: dict,
    finish: str,
    messages: list[dict],
    *,
    stream: bool = False,
    **log_kw,
):
    _log_usage(model, messages, message, finish, **log_kw)
    body = {
        "id": "chatcmpl-" + uuid.uuid4().hex[:24],
        "object": "chat.completion",
        "created": int(time.time()),
        "model": model,
        "choices": [{"index": 0, "message": message, "finish_reason": finish}],
        "usage": _usage(messages, json.dumps(message, ensure_ascii=False)),
    }
    if stream:
        return StreamingResponse(_stream(body, message, finish), media_type="text/event-stream")
    return JSONResponse(body, status_code=log_kw.get("status", 200))


def _error(model: str, messages: list[dict], status: int, text: str, **log_kw) -> JSONResponse:
    _log_usage(model, messages, {}, "error", status=status, error=text, **log_kw)
    return JSONResponse(
        status_code=status,
        content={"error": {"message": text, "type": "injected_error", "code": status}},
    )


def _take_inject(turn: int) -> str | None:
    """按 turn 消耗一次故障注入。"""
    mode = INJECT.get("mode")
    if not mode or INJECT.get("remaining", 0) <= 0:
        return None
    if INJECT.get("turn") is not None and turn != INJECT["turn"]:
        return None
    INJECT["remaining"] -= 1
    return mode


@app.post("/v1/chat/completions")
async def chat_completions(request: Request):
    t0 = time.time()
    payload = await request.json()
    model = payload.get("model") or "mock"
    stream = bool(payload.get("stream"))
    messages = payload.get("messages") or []
    tool_names = [t.get("function", {}).get("name") for t in (payload.get("tools") or [])]
    shaped = [
        {"role": m.get("role"), "content": _text(m.get("content"))[:30000]}
        for m in messages
    ]
    LAST_REQUEST.clear()
    LAST_REQUEST.update({"model": model, "tools": tool_names, "messages": shaped})
    REQUEST_LOG.append(
        {
            "ts": round(time.time(), 3),
            "model": model,
            "scenario": _scenario_name(messages),
            "turn": sum(1 for m in messages if m.get("role") == "assistant"),
            "roles": [m["role"] for m in shaped],
            "messages": shaped,
        }
    )
    if len(REQUEST_LOG) > 200:
        del REQUEST_LOG[:100]

    aux = _aux_kind(messages)
    if aux == "title":
        return _completion(
            model, {"role": "assistant", "content": "Agent Arena 演示任务"}, "stop", messages,
            t0=t0, scenario="aux:title", stream=stream,
        )
    if aux == "post_compaction":
        return _completion(
            model,
            {"role": "assistant", "content": "已收到压缩摘要，继续任务（mock 在此收尾）。"},
            "stop",
            messages,
            t0=t0,
            scenario="aux:post_compaction",
            stream=stream,
        )
    if aux == "summary":
        # 摘要里保留场景与工作区标记，压缩后仍能继续同一脚本任务
        hist = "\n".join(_text(m.get("content")) for m in messages)
        name = _scenario_name(messages)
        ws = ""
        if hit := re.search(r"\[\[ws:(.+?)\]\]", hist):
            ws = hit.group(1).replace("\\", "/")
        tail = f" [[scenario:{name}]]"
        if ws:
            tail += f" [[ws:{ws}]]"
        summary = (
            "【压缩摘要】此前用户要求构建一个 todo CLI 演示项目。已完成：写入 notes/plan.md、"
            "app/todo.py，并通过自检；子智能体补充了 tests/test_todo.py。"
            "关键约束：KEY_CONSTRAINT_42 必须保留；关键路径：app/todo.py、tests/。"
            + tail
        )
        return _completion(
            model, {"role": "assistant", "content": summary}, "stop", messages,
            t0=t0, scenario="aux:summary", stream=stream,
        )

    flavor = _flavor(model)
    scenario = _scenario_name(messages)
    key = _conversation_key(model, messages)
    turn = sum(1 for m in messages if m.get("role") == "assistant")

    inject = _take_inject(turn)
    if inject == "http_500":
        return _error(model, messages, 500, "injected 500 at turn %s" % turn,
                      turn=turn, t0=t0, key=key, scenario=scenario, tool_names=tool_names)
    if inject == "http_429":
        resp = _error(model, messages, 429, "injected 429 at turn %s" % turn,
                      turn=turn, t0=t0, key=key, scenario=scenario, tool_names=tool_names)
        resp.headers["Retry-After"] = "1"
        return resp
    if inject == "timeout":
        await asyncio.sleep(float(INJECT.get("delay", 3.0)))
        return _error(model, messages, 504, "injected timeout at turn %s" % turn,
                      turn=turn, t0=t0, key=key, scenario=scenario, tool_names=tool_names)
    if inject == "bad_json":
        # 畸形参数：工具名取各自运行时的真实写工具，才能验证参数解析而非“工具不存在”
        bad_name, bad_args = ("write", '{"path": ') if flavor == "pi" else ("write_file", '{"file_path": ')
        msg = {
            "role": "assistant",
            "content": "尝试调用工具。",
            "tool_calls": [{
                "id": f"call_{uuid.uuid4().hex[:8]}",
                "type": "function",
                "function": {"name": bad_name, "arguments": bad_args},
            }],
        }
        return _completion(model, msg, "tool_calls", messages, stream=stream,
                           turn=turn, t0=t0, key=key, scenario=scenario, tool_names=tool_names)
    if inject == "unknown_tool":
        msg = {
            "role": "assistant",
            "content": "调用一个不存在的工具。",
            "tool_calls": [{
                "id": f"call_{uuid.uuid4().hex[:8]}",
                "type": "function",
                "function": {"name": "__missing_tool__", "arguments": "{}"},
            }],
        }
        return _completion(model, msg, "tool_calls", messages, stream=stream,
                           turn=turn, t0=t0, key=key, scenario=scenario, tool_names=tool_names)
    if inject == "empty":
        return _completion(model, {"role": "assistant", "content": ""}, "stop", messages, stream=stream,
                           turn=turn, t0=t0, key=key, scenario=scenario, tool_names=tool_names)
    if inject == "truncated":
        return _completion(model, {"role": "assistant", "content": "输出被截断"}, "length", messages, stream=stream,
                           turn=turn, t0=t0, key=key, scenario=scenario, tool_names=tool_names)

    if scenario == "chat":
        last_user = next((m for m in reversed(messages) if m.get("role") == "user"), {})
        said = re.sub(r"\[\[(?:scenario|ws|py):[^\]]*\]\]", "", _text(last_user.get("content"))).strip()
        say = f"（Mock 回复）已收到：{said}" if said else "（Mock 回复）你好，我是 Arena 助手。"
        return _completion(model, {"role": "assistant", "content": say}, "stop", messages, stream=stream,
                           turn=turn, t0=t0, key=key, scenario=scenario, tool_names=tool_names)

    steps = SC.get(scenario, flavor)
    workspace = ""
    python_exe = ""
    for m in messages:
        text = _text(m.get("content"))
        if hit := re.search(r"\[\[ws:(.+?)\]\]", text):
            workspace = hit.group(1).replace("\\", "/")
        if hit := re.search(r"\[\[py:(.+?)\]\]", text):
            python_exe = hit.group(1).replace("\\", "/")
    CALL_LOG.append(
        {
            "t": round(time.time(), 3),
            "model": model,
            "flavor": flavor,
            "scenario": scenario,
            "key": key,
            "turn": turn,
            "tools": tool_names,
            "request_tail": messages[-1].get("role") if messages else None,
        }
    )

    if scenario == "long" and workspace and flavor in ("oh", "pi"):
        last = messages[-1] if messages else {}
        last_role = last.get("role")
        # 压缩请求不以工具结果结尾且不含任务标记，不应推进步数
        advance = last_role != "user" or "[[scenario:long]]" in _text(last.get("content"))
        step = SC.long_step(flavor, workspace, turn, advance)
    elif scenario == "pi_compact" and workspace:
        # pi 压缩保真：压缩后 turn 回退，按工作区产物推进，避免重放首步长文本
        last = messages[-1] if messages else {}
        advance = last.get("role") != "user" or "[[scenario:pi_compact]" in _text(last.get("content"))
        step = SC.pi_compact_step(flavor, workspace, turn, advance)
    else:
        step = steps[turn] if turn < len(steps) else {"say": "任务已完成（脚本结束）。"}
    need = step.get("needs_file")
    if need and not (workspace and os.path.exists(os.path.join(workspace, need))):
        # 依赖的文件不存在（例如 Arena 没有整理前哈希基线）：跳过这一步，直接走下一步
        step = steps[turn + 1] if turn + 1 < len(steps) else {"say": "任务已完成（脚本结束）。"}
    if step.get("delay"):
        await asyncio.sleep(float(step["delay"]))

    content = step.get("say")
    calls = step.get("calls") or []
    if calls:
        tool_calls = []
        for i, (name, args) in enumerate(calls):
            if name.startswith("@"):
                target = name[1:]
                match = next((t for t in tool_names if t and (t == target or t.endswith(target))), None)
                if not match:
                    continue
                name = match
            elif tool_names and name not in tool_names:
                # 平台给 terminal/file_editor 套了沙箱代理壳（proxy_/guard_ 前缀），按后缀对齐
                match = next((t for t in tool_names if t and t.endswith("_" + name)), None)
                if match:
                    name = match
            raw = json.dumps(args, ensure_ascii=False)
            if workspace:
                raw = raw.replace("{ws}", workspace)
            if python_exe:
                raw = raw.replace("{py}", python_exe)
            tool_calls.append(
                {
                    "id": f"call_{uuid.uuid4().hex[:8]}_{i}",
                    "type": "function",
                    "function": {"name": name, "arguments": raw},
                }
            )
        log_kw = {
            "turn": turn, "t0": t0, "key": key, "scenario": scenario,
            "tool_names": tool_names, "stream": stream,
        }
        if tool_calls:
            message = {"role": "assistant", "content": content, "tool_calls": tool_calls}
            return _completion(model, message, "tool_calls", messages, **log_kw)
        return _completion(model, {"role": "assistant", "content": content or "已完成。"}, "stop", messages, **log_kw)
    return _completion(
        model, {"role": "assistant", "content": content or ""}, "stop", messages, stream=stream,
        turn=turn, t0=t0, key=key, scenario=scenario, tool_names=tool_names,
    )


@app.get("/v1/models")
async def models():
    return {
        "object": "list",
        "data": [
            {"id": "mock-deep", "object": "model", "owned_by": "arena"},
            {"id": "mock-oh", "object": "model", "owned_by": "arena"},
        ],
    }


@app.get("/health")
async def health():
    return {"ok": True, "calls": len(CALL_LOG)}


@app.get("/_calls")
async def calls():
    return {"calls": CALL_LOG[-300:]}


@app.get("/_last")
async def last_request():
    return LAST_REQUEST


@app.post("/_fault")
async def fault(payload: dict):
    INJECT.update({k: v for k, v in payload.items() if k in INJECT})
    if "remaining" not in payload and INJECT.get("mode"):
        INJECT["remaining"] = 1
    if "turn" not in payload:
        INJECT["turn"] = None
    return dict(INJECT)


@app.get("/_usage")
async def usage(key: str | None = None):
    rows = [u for u in USAGE_LOG if not key or u["key"] == key]
    statuses: dict[str, int] = {}
    for r in rows:
        statuses[str(r["status"])] = statuses.get(str(r["status"]), 0) + 1
    return {
        "requests": len(rows),
        "prompt_tokens": sum(r["prompt_tokens"] for r in rows),
        "completion_tokens": sum(r["completion_tokens"] for r in rows),
        "total_tokens": sum(r["total_tokens"] for r in rows),
        "llm_ms": round(sum(r["duration_ms"] for r in rows), 1),
        "avg_ms": round(sum(r["duration_ms"] for r in rows) / len(rows), 1) if rows else 0.0,
        "statuses": statuses,
        "tool_calls": sum(r["tool_calls"] for r in rows),
        "rows": rows[-60:],
    }


@app.get("/_requests")
async def requests_log(since: float = 0.0):
    return {"requests": [r for r in REQUEST_LOG if r["ts"] >= since]}


@app.post("/_reset")
async def reset():
    CALL_LOG.clear()
    USAGE_LOG.clear()
    REQUEST_LOG.clear()
    INJECT.update({"mode": None, "turn": None, "remaining": 0, "delay": 3.0, "status": 500})
    return {"ok": True}
