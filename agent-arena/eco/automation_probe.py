"""OpenHands Automation 本地 webhook 探针：GitHub issue / Slack 事件触发会话。"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from eco._mock import start_mock, stop_mock  # noqa: E402
from eco.common import free_port, write  # noqa: E402

KEY = "automation"


def wait_status(session, timeout: float = 120) -> str:
    end = time.time() + timeout
    while time.time() < end:
        if session.status in {"done", "error", "paused", "rejected"}:
            return session.status
        time.sleep(0.1)
    return session.status


def main() -> int:
    port = free_port()
    os.environ["MOCK_BASE"] = f"http://127.0.0.1:{port}/v1"
    server = start_mock(port)
    try:
        from fastapi.testclient import TestClient

        import app as arena

        client = TestClient(arena.app)
        health = client.get("/api/automation/health").json()

        resp = client.post(
            "/api/automation/github",
            json={
                "runtime": "deepagents",
                "mode": "mock",
                "scenario": "main",
                "payload": {
                    "action": "opened",
                    "issue": {"title": "自动触发：构建 todo CLI", "body": "[[scenario:main]]"},
                },
            },
        )
        if resp.status_code != 200:
            write(KEY, "blocked", error=f"HTTP {resp.status_code}: {resp.text[:400]}", health=health)
            return 1
        triggered = resp.json()
        session = arena.sessions[triggered["id"]]
        status = wait_status(session)
        files = sorted(
            str(path.relative_to(Path(session.workspace))).replace("\\", "/")
            for path in Path(session.workspace).rglob("*")
            if path.is_file()
        )

        slack = client.post(
            "/api/automation/slack",
            json={"runtime": "deepagents", "mode": "mock", "scenario": "noop", "payload": {"event": {"text": "自检"}}},
        ).json()
        slack_session = arena.sessions[slack["id"]]
        slack_status = wait_status(slack_session, 60)

        ok = status == "done" and "app/todo.py" in files and slack_status == "done"
        write(
            KEY,
            "pass" if ok else "partial",
            health=health,
            github=triggered,
            session_status=status,
            files=files,
            slack={"id": slack["id"], "task": slack.get("task"), "status": slack_status},
            note="本地 webhook 实现；真实 GitHub/Slack 应用需外部账号",
        )
        return 0 if ok else 1
    except Exception as exc:  # noqa: BLE001
        write(KEY, "blocked", error=f"{type(exc).__name__}: {exc}")
        return 1
    finally:
        stop_mock(server)


if __name__ == "__main__":
    raise SystemExit(main())
