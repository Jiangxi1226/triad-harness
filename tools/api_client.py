"""控制面 HTTP 客户端：CLI exec 与对比基准共用。"""

from __future__ import annotations

import time
import uuid
from typing import Any, Callable

import httpx

TERMINAL_STATUSES = {"done", "error", "rejected", "cancelled", "expired", "needs_fix"}
DEFAULT_PASSWORD = "88888888"


class ApiClientError(RuntimeError):
    pass


class PlatformClient:
    def __init__(self, base_url: str, email: str | None = None, password: str | None = None,
                 timeout: float = 60.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.email = email or "admin@example.com"
        self.password = password or DEFAULT_PASSWORD
        self.http = httpx.Client(base_url=self.base_url, timeout=timeout, follow_redirects=True)
        self.csrf: str | None = None
        self.user: dict[str, Any] = {}

    def _headers(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        headers = {"X-CSRF-Token": self.csrf} if self.csrf else {}
        headers.update(extra or {})
        return headers

    def _json(self, response: httpx.Response) -> dict[str, Any]:
        if not response.is_success:
            try:
                detail = response.json()
            except Exception:  # noqa: BLE001
                detail = response.text[:1000]
            raise ApiClientError(f"HTTP {response.status_code}: {detail}")
        return response.json()

    def login(self) -> dict[str, Any]:
        data = self._json(self.http.post("/v1/auth/login", json={"email": self.email, "password": self.password}))
        self.csrf = data.get("csrf_token")
        self.user = data.get("user") or {}
        return data

    def create_session(self, runtime: str, title: str, kind: str = "task") -> dict[str, Any]:
        data = self._json(self.http.post("/v1/sessions", json={"runtime": runtime, "title": title[:200], "kind": kind},
                                         headers=self._headers()))
        return data["session"]

    def create_run(self, session_id: str, text: str, scenario: str = "main",
                   model_profile_id: str | None = None, *,
                   sandbox_mode: str | None = None, approval_policy: str | None = None,
                   sandbox_network_access: bool | None = None, add_dirs: list[str] | None = None,
                   images: list[str] | None = None, web_search: bool | None = None,
                   finance: bool | None = None, output_dir: str | None = None) -> dict[str, Any]:
        body: dict[str, Any] = {"session_id": session_id, "input": text, "scenario": scenario}
        if model_profile_id:
            body["model_profile_id"] = model_profile_id
        if sandbox_mode:
            body["sandbox_mode"] = sandbox_mode
        if approval_policy:
            body["approval_policy"] = approval_policy
        if sandbox_network_access is not None:
            body["sandbox_network_access"] = sandbox_network_access
        if add_dirs:
            body["add_dirs"] = add_dirs
        if output_dir:
            body["output_dir"] = output_dir
        if images:
            body["images"] = images
        if web_search is not None:
            body["web_search"] = web_search
        if finance is not None:
            body["finance"] = finance
        data = self._json(self.http.post("/v1/runs", json=body, headers=self._headers(
            {"Idempotency-Key": uuid.uuid4().hex})))
        return data["run"]

    def upload_file(self, session_id: str, path: str) -> dict[str, Any]:
        """把本地文件上传到会话；返回 file 字典（含 id、filename）。"""
        import mimetypes
        from pathlib import Path

        source = Path(path).expanduser()
        mime = mimetypes.guess_type(source.name)[0] or "application/octet-stream"
        with source.open("rb") as handle:
            response = self.http.post(f"/v1/sessions/{session_id}/files",
                                      files={"file": (source.name, handle, mime)}, headers=self._headers())
        return self._json(response)["file"]

    def latest_session(self, runtime: str | None = None) -> dict[str, Any] | None:
        """最近更新且未归档的会话；用于 exec --last 续跑。"""
        params: dict[str, Any] = {"limit": 50, "archived": "false"}
        data = self._json(self.http.get("/v1/sessions", params=params))
        for session in data.get("sessions") or []:
            if runtime is None or session.get("runtime") == runtime:
                return session
        return None

    def get_run(self, run_id: str) -> dict[str, Any]:
        return self._json(self.http.get(f"/v1/runs/{run_id}"))

    def catalog(self) -> dict[str, Any]:
        return self._json(self.http.get("/v1/catalog"))

    def events(self, run_id: str, after: int = 0, limit: int = 500) -> dict[str, Any]:
        return self._json(self.http.get(f"/v1/runs/{run_id}/events", params={"after": after, "limit": limit}))

    def pending_approvals(self, run_id: str | None = None) -> list[dict[str, Any]]:
        data = self._json(self.http.get("/v1/approvals", params={"status": "pending", "limit": 200}))
        items = list(data.get("approvals") or [])
        if run_id:
            items = [item for item in items if str(item.get("run_id")) == run_id]
        return items

    def decide(self, approval_id: str, decision: str, note: str = "",
               edited_action: dict[str, Any] | None = None) -> dict[str, Any]:
        body: dict[str, Any] = {"decision": decision, "note": note}
        if edited_action:
            body["edited_action"] = edited_action
        return self._json(self.http.post(f"/v1/approvals/{approval_id}/decide", json=body, headers=self._headers()))

    def approve_pending(self, run_id: str, note: str = "CLI auto approve") -> int:
        count = 0
        for approval in self.pending_approvals(run_id):
            self.decide(str(approval["id"]), "approve", note=note)
            count += 1
        return count

    def last_message(self, run_id: str) -> str:
        """运行事件里最后一条消息正文；适合作为 CLI 的最终结果输出。"""
        data = self.events(run_id, after=0, limit=2000)
        for event in reversed(data.get("events") or []):
            if event.get("kind") == "message" and str(event.get("body") or "").strip():
                return str(event["body"])
        return ""

    def wait(self, run_id: str, *, on_event: Callable[[dict[str, Any]], None] | None = None,
             timeout: float = 1800.0, auto_approve: bool = False, poll: float = 0.8,
             after: int = 0) -> str:
        """轮询事件直到终态；返回最终状态。等待审批且未开启 auto_approve 时返回 waiting_approval。"""
        deadline = time.monotonic() + timeout
        while True:
            try:
                data = self.events(run_id, after=after)
            except (httpx.HTTPError, OSError):
                # 事件轮询是只读的：网络短暂抖动不应把整个任务判失败，继续等到超时
                if time.monotonic() >= deadline:
                    raise
                time.sleep(max(poll, 2.0))
                continue
            for event in data.get("events") or []:
                if on_event is not None:
                    on_event(event)
            after = int(data.get("last_seq") or after)
            status = str(data.get("status") or "")
            if status in TERMINAL_STATUSES:
                return status
            if status == "waiting_approval":
                if not auto_approve:
                    return status
                count = self.approve_pending(run_id)
                if count == 0:
                    return status
            if time.monotonic() >= deadline:
                raise TimeoutError(f"运行 {run_id} 在 {timeout:.0f}s 内未结束")
            time.sleep(poll)

    def close(self) -> None:
        self.http.close()

    def __enter__(self) -> "PlatformClient":
        return self

    def __exit__(self, *_: Any) -> None:
        self.close()
