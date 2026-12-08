"""真实模型 smoke：验证兼容端点的对话与工具调用能力。

支持两种协议，默认按 base_url 自动识别：
- OpenAI 兼容：POST {base}/chat/completions，Bearer 鉴权
- Anthropic 兼容：POST {base}/v1/messages，x-api-key 鉴权（如 DeepSeek 的 /anthropic 端点）

安全与成本：
- 默认不运行；需显式设置 RUN_REAL_MODEL=1。
- API Key 只从环境变量读取，不写入任何输出。
- 请求数与 max_tokens 固定为小值，并支持 MAX_USD 预算上限。
"""

from __future__ import annotations

import argparse
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

import httpx

DEFAULT_BASE = "https://api.openai.com/v1"
DEFAULT_MAX_TOKENS = 256
DEFAULT_MAX_USD = 0.05
ANTHROPIC_VERSION = "2023-06-01"


def env_bool(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in {"1", "true", "yes", "on"}


def env_int(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    return int(raw) if raw else default


def env_float(name: str, default: float) -> float:
    raw = os.environ.get(name, "").strip()
    return float(raw) if raw else default


def protocol_for(base_url: str) -> str:
    raw = os.environ.get("SMOKE_PROTOCOL", "auto").strip().lower()
    if raw in {"openai", "anthropic"}:
        return raw
    return "anthropic" if "/anthropic" in base_url.lower() else "openai"


def fail(status: str, message: str, **extra) -> dict:
    return {
        "status": status,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "checks": [],
        "error": message,
        **extra,
    }


def post(client: httpx.Client, url: str, headers: dict, body: dict) -> tuple[dict | None, dict]:
    started = time.time()
    try:
        response = client.post(url, headers=headers, json=body)
        elapsed = round(time.time() - started, 3)
        if response.status_code >= 400:
            return None, {
                "http_status": response.status_code,
                "error_body": response.text[:400],
                "latency_s": elapsed,
            }
        return response.json(), {"http_status": response.status_code, "latency_s": elapsed}
    except Exception as exc:  # noqa: BLE001
        return None, {"error": f"{type(exc).__name__}: {exc}"[:300], "latency_s": round(time.time() - started, 3)}


def call_openai(client: httpx.Client, base_url: str, api_key: str, body: dict) -> tuple[dict | None, dict]:
    return post(
        client,
        f"{base_url.rstrip('/')}/chat/completions",
        {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        body,
    )


def call_anthropic(client: httpx.Client, base_url: str, api_key: str, body: dict) -> tuple[dict | None, dict]:
    return post(
        client,
        f"{base_url.rstrip('/')}/v1/messages",
        {
            "x-api-key": api_key,
            "anthropic-version": ANTHROPIC_VERSION,
            "Content-Type": "application/json",
        },
        body,
    )


def tool_schema() -> dict:
    return {
        "type": "object",
        "properties": {"customer_id": {"type": "string"}},
        "required": ["customer_id"],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="真实模型 smoke")
    parser.add_argument("--out", default=None, help="结果 JSON 输出路径")
    parser.add_argument("--dry-run", action="store_true", help="只校验配置，不发起请求")
    parser.add_argument("--max-usd", type=float, default=env_float("MAX_USD", DEFAULT_MAX_USD))
    args = parser.parse_args()

    base_url = os.environ.get("OPENAI_BASE_URL", DEFAULT_BASE).rstrip("/")
    model = os.environ.get("REAL_MODEL", "").strip()
    api_key = os.environ.get("OPENAI_API_KEY", "").strip()
    max_tokens = env_int("MAX_TOKENS", DEFAULT_MAX_TOKENS)
    price_in = env_float("PRICE_INPUT_PER_1M", 0)
    price_out = env_float("PRICE_OUTPUT_PER_1M", 0)
    protocol = protocol_for(base_url)

    common = {
        "protocol": protocol,
        "model": model or None,
        "base_url_host": urlparse(base_url).netloc,
        "max_tokens": max_tokens,
        "max_usd": args.max_usd,
    }

    if not env_bool("RUN_REAL_MODEL"):
        result = fail("skipped", "未设置 RUN_REAL_MODEL=1，跳过真实模型验证", **common)
    elif not model:
        result = fail("blocked", "缺少 REAL_MODEL", **common)
    elif not api_key:
        result = fail("blocked", "缺少 OPENAI_API_KEY", **common)
    elif args.dry_run:
        result = {
            "status": "dry-run",
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "checks": [],
            **common,
        }
    else:
        result = {
            "status": "pass",
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "checks": [],
            **common,
        }
        total_in = 0
        total_out = 0
        with httpx.Client(timeout=env_float("TIMEOUT", 60)) as client:
            if protocol == "anthropic":
                chat_body = {
                    "model": model,
                    "max_tokens": 16,
                    "temperature": 0,
                    "system": "You are a terse assistant.",
                    "messages": [{"role": "user", "content": "Reply with exactly: OK"}],
                }
                data, meta = call_anthropic(client, base_url, api_key, chat_body)
                blocks = (data or {}).get("content") or []
                content = "".join(b.get("text", "") for b in blocks if b.get("type") == "text")
                usage = (data or {}).get("usage") or {}
                total_in += int(usage.get("input_tokens", 0))
                total_out += int(usage.get("output_tokens", 0))
            else:
                chat_body = {
                    "model": model,
                    "messages": [
                        {"role": "system", "content": "You are a terse assistant."},
                        {"role": "user", "content": "Reply with exactly: OK"},
                    ],
                    "temperature": 0,
                    "max_tokens": 16,
                }
                data, meta = call_openai(client, base_url, api_key, chat_body)
                content = ""
                if data:
                    content = (data.get("choices") or [{}])[0].get("message", {}).get("content") or ""
                    usage = data.get("usage") or {}
                    total_in += int(usage.get("prompt_tokens", 0))
                    total_out += int(usage.get("completion_tokens", 0))
            result["checks"].append({
                "name": "chat",
                "status": "pass" if "OK" in content.upper() else "fail",
                "latency_s": meta.get("latency_s"),
                "http_status": meta.get("http_status"),
                "content": content[:120],
                "error": meta.get("error_body") or meta.get("error"),
            })

            if protocol == "anthropic":
                tool_body = {
                    "model": model,
                    "max_tokens": max_tokens,
                    "temperature": 0,
                    "messages": [
                        {
                            "role": "user",
                            "content": "Look up customer C001 using the get_customer tool, then answer briefly.",
                        }
                    ],
                    "tools": [
                        {
                            "name": "get_customer",
                            "description": "Query CRM customer by id",
                            "input_schema": tool_schema(),
                        }
                    ],
                    "tool_choice": {"type": "auto"},
                }
                data, meta = call_anthropic(client, base_url, api_key, tool_body)
                blocks = (data or {}).get("content") or []
                tool_uses = [b for b in blocks if b.get("type") == "tool_use"]
                parsed_args = tool_uses[0].get("input") if tool_uses else None
                tool_name = tool_uses[0].get("name") if tool_uses else None
                usage = (data or {}).get("usage") or {}
                total_in += int(usage.get("input_tokens", 0))
                total_out += int(usage.get("output_tokens", 0))
            else:
                tool_body = {
                    "model": model,
                    "messages": [
                        {
                            "role": "user",
                            "content": "Look up customer C001 using the get_customer tool, then answer briefly.",
                        }
                    ],
                    "tools": [
                        {
                            "type": "function",
                            "function": {
                                "name": "get_customer",
                                "description": "Query CRM customer by id",
                                "parameters": tool_schema(),
                            },
                        }
                    ],
                    "tool_choice": "auto",
                    "temperature": 0,
                    "max_tokens": max_tokens,
                }
                data, meta = call_openai(client, base_url, api_key, tool_body)
                tool_calls = []
                if data:
                    tool_calls = (data.get("choices") or [{}])[0].get("message", {}).get("tool_calls") or []
                    usage = data.get("usage") or {}
                    total_in += int(usage.get("prompt_tokens", 0))
                    total_out += int(usage.get("completion_tokens", 0))
                parsed_args = None
                if tool_calls:
                    try:
                        parsed_args = json.loads(tool_calls[0].get("function", {}).get("arguments") or "{}")
                    except json.JSONDecodeError:
                        parsed_args = None
                tool_name = tool_calls[0].get("function", {}).get("name") if tool_calls else None
                tool_uses = tool_calls
            result["checks"].append({
                "name": "tool_call",
                "status": "pass" if tool_uses and parsed_args and "customer_id" in parsed_args else "fail",
                "latency_s": meta.get("latency_s"),
                "http_status": meta.get("http_status"),
                "tool_name": tool_name,
                "arguments": parsed_args,
                "error": meta.get("error_body") or meta.get("error"),
            })

        estimated = (total_in / 1_000_000) * price_in + (total_out / 1_000_000) * price_out
        result["usage"] = {"prompt_tokens": total_in, "completion_tokens": total_out}
        result["estimated_usd"] = round(estimated, 6) if (price_in or price_out) else None
        if any(check["status"] != "pass" for check in result["checks"]):
            result["status"] = "fail"
        if result["estimated_usd"] is not None and result["estimated_usd"] > args.max_usd:
            result["status"] = "fail"
            result["error"] = f"预算超限：${result['estimated_usd']} > ${args.max_usd}"

    text = json.dumps(result, ensure_ascii=False, indent=2)
    if args.out:
        target = Path(args.out)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    print(text)
    raise SystemExit(0 if result["status"] in {"pass", "skipped", "dry-run"} else 1)


if __name__ == "__main__":
    main()
