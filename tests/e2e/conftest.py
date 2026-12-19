"""端到端测试的公共夹具：假设 bootstrap 已把 API、Worker、MCP 网关、Mock 模型拉起。

  PLATFORM_API_URL          控制面地址，默认 http://127.0.0.1:8000
  PLATFORM_MCP_GATEWAY_URL  MCP 网关地址，默认 http://127.0.0.1:8810
"""

from __future__ import annotations

import os
import time
from typing import Any

import httpx
import pytest

from agentplatform.contracts import LOCAL_ONLY_RUNTIMES, TERMINAL_RUN_STATUSES, runtimes_for

API_URL = os.environ.get("PLATFORM_API_URL", "http://127.0.0.1:8000")
GATEWAY_URL = os.environ.get("PLATFORM_MCP_GATEWAY_URL", "http://127.0.0.1:8810")
PASSWORD = os.environ.get("PLATFORM_DEMO_PASSWORD", "88888888")


def new_run(api: "Api", runtime: str, scenario: str, text: str, kind: str = "task") -> dict[str, Any]:
    """新建会话并发起一次运行。"""
    session = api.post("/v1/sessions", json={"runtime": runtime, "title": f"e2e {scenario}", "kind": kind}).json()["session"]
    resp = api.post("/v1/runs", json={"session_id": session["id"], "input": text, "scenario": scenario})
    assert resp.status_code == 201, resp.text
    return resp.json()["run"]


class Api:
    def __init__(self, base_url: str = API_URL) -> None:
        self.client = httpx.Client(base_url=base_url, timeout=60.0)
        self.csrf: str | None = None
        self.user: dict[str, Any] = {}

    def login(self, email: str, password: str = PASSWORD) -> dict[str, Any]:
        resp = self.client.post("/v1/auth/login", json={"email": email, "password": password})
        assert resp.status_code == 200, resp.text
        self.csrf = resp.json()["csrf_token"]
        self.user = resp.json()["user"]
        return self.user

    def _headers(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        headers = {"X-CSRF-Token": self.csrf} if self.csrf else {}
        headers.update(extra or {})
        return headers

    def get(self, path: str, **kw: Any) -> httpx.Response:
        return self.client.get(path, **kw)

    def post(self, path: str, json: Any = None, **kw: Any) -> httpx.Response:
        return self.client.post(path, json=json, headers=self._headers(kw.pop("headers", None)), **kw)

    def put(self, path: str, json: Any = None, **kw: Any) -> httpx.Response:
        return self.client.put(path, json=json, headers=self._headers(kw.pop("headers", None)), **kw)

    def patch(self, path: str, json: Any = None, **kw: Any) -> httpx.Response:
        return self.client.patch(path, json=json, headers=self._headers(kw.pop("headers", None)), **kw)

    def delete(self, path: str, **kw: Any) -> httpx.Response:
        return self.client.delete(path, headers=self._headers(kw.pop("headers", None)), **kw)

    def wait_run(self, run_id: str, statuses: set[str], timeout: float = 180.0) -> dict[str, Any]:
        """等到运行进入目标状态；提前进入其他终态时立刻失败，不再空等。"""
        deadline = time.time() + timeout
        while time.time() < deadline:
            run = self.get(f"/v1/runs/{run_id}").json()["run"]
            if run["status"] in statuses:
                return run
            if run["status"] in TERMINAL_RUN_STATUSES:
                raise AssertionError(f"运行 {run_id} 提前结束：{run['status']} {run.get('error')}")
            time.sleep(0.5)
        raise AssertionError(f"运行 {run_id} 未在 {timeout}s 内进入 {statuses}，当前 {run['status']} {run.get('error')}")

    def close(self) -> None:
        self.client.close()


@pytest.fixture(scope="session")
def admin() -> Any:
    api = Api()
    api.login("admin@example.com")
    yield api
    api.close()


@pytest.fixture(scope="session", autouse=True)
def allow_subagent_writes(admin: Api) -> None:
    """验收流程包含子代理写文件；测试租户显式关闭子代理只读约束。"""
    resp = admin.put("/v1/harness/swarm", json={"read_only_subagents": False})
    assert resp.status_code == 200, resp.text


@pytest.fixture(scope="session")
def approver() -> Any:
    api = Api()
    api.login("approver@example.com")
    yield api
    api.close()


@pytest.fixture(scope="session")
def viewer() -> Any:
    api = Api()
    api.login("viewer@example.com")
    yield api
    api.close()


@pytest.fixture(scope="session")
def catalog(admin: Any) -> dict[str, Any]:
    """平台能力目录：运行时、场景、沙箱档位。"""
    return admin.get("/v1/catalog").json()


def skip_unless_local_sandbox(catalog: dict[str, Any], runtime: str) -> None:
    """仅当运行时不支持当前沙箱后端时跳过（OpenHands 已支持 docker 容器工具代理）。"""
    backend = catalog["sandbox"]["backend"]
    if runtime in LOCAL_ONLY_RUNTIMES and backend != "local":
        pytest.skip(f"{runtime} 运行时只在 local 沙箱可用，当前为 {backend}")
    if runtime not in runtimes_for(backend):
        pytest.skip(f"{runtime} 运行时在当前沙箱 {backend} 下不可用")
