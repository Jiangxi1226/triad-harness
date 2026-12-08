"""Deep Agents 官方 quickstart 探针：create_deep_agent + 单轮调用。"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from eco._mock import start_mock, stop_mock  # noqa: E402
from eco.common import free_port, write  # noqa: E402

KEY = "deepagents_quickstarts"


def main() -> int:
    from langchain_core.messages import HumanMessage
    from langchain_openai import ChatOpenAI
    from deepagents import create_deep_agent

    port = free_port()
    server = start_mock(port)
    try:
        llm = ChatOpenAI(
            model="mock-deep",
            base_url=f"http://127.0.0.1:{port}/v1",
            api_key="mock-key",
            temperature=0,
        )
        agent = create_deep_agent(model=llm)
        result = agent.invoke({"messages": [HumanMessage(content="只回复 OK [[scenario:noop]]")]})
        messages = result.get("messages", [])
        replies = []
        for msg in messages:
            content = getattr(msg, "content", "")
            if isinstance(content, list):
                content = " ".join(str(b.get("text", "")) for b in content if isinstance(b, dict))
            if type(msg).__name__ == "AIMessage" and str(content).strip():
                replies.append(str(content))
        text = replies[-1] if replies else ""
        ok = "OK" in text
        write(
            KEY,
            "pass" if ok else "partial",
            pattern="create_deep_agent",
            message_count=len(messages),
            reply=text[:500],
        )
        return 0 if ok else 1
    except Exception as exc:  # noqa: BLE001
        write(KEY, "blocked", error=f"{type(exc).__name__}: {exc}")
        return 1
    finally:
        stop_mock(server)


if __name__ == "__main__":
    raise SystemExit(main())
