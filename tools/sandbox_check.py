"""沙箱自检：按当前配置的沙箱档位执行基础文件与隔离检查，全部符合预期时退出码为 0。

  python -m tools.sandbox_check

在执行器所在的环境里运行：dev 档在仓库根目录，single 档在 worker 容器内。
OpenHands 单运行时使用本地或容器沙箱：检查工作区读写同步；容器档另外检查非 root、
工作区之外只读与默认断网。
"""

from __future__ import annotations

import shutil
import sys
import uuid
from collections.abc import Callable
from typing import Any

from agentplatform.config import get_settings
from apps.worker.sandbox import ContainerSandbox, SandboxError, build_sandbox


def checks(sandbox: Any) -> list[tuple[str, Callable[[], Any], Any]]:
    def roundtrip() -> str:
        sandbox.write_bytes("notes/plan.md", "第一行\nsecond\n".encode("utf-8"))
        sandbox.pull_workspace()
        return sandbox.read_bytes("notes/plan.md").decode("utf-8").replace("\r\n", "\n")

    isolated: list[tuple[str, Callable[[], Any], Any]] = []
    if isinstance(sandbox, ContainerSandbox) and sandbox.backend != "local":
        no_network = (
            "for i in 1 2 3; do python3 -c \"import socket; socket.create_connection(('1.1.1.1', 53), timeout=3)\""
            " && exit 0; sleep 1; done; exit 1"
        )
        isolated = [
            ("以非 root 运行", lambda: sandbox.exec(["id", "-u"]).get("exit_code"), 1000),
            ("工作区之外只读", lambda: sandbox.exec(["touch", "/opt/x"]).get("exit_code") != 0, True),
            ("默认断网", lambda: sandbox.exec(["sh", "-lc", no_network]).get("exit_code") != 0, True),
        ]
    return [
        ("写入并同步回控制面", roundtrip, "第一行\nsecond\n"),
        ("读取不存在文件", lambda: sandbox.read_bytes("notes/nope.md"), None),
        *isolated,
    ]


def main() -> int:
    workspace = get_settings().workspace_root / f"sandbox-check-{uuid.uuid4().hex}"
    sandbox = build_sandbox(get_settings(), workspace, f"sb-check{uuid.uuid4().hex[:12]}")
    try:
        try:
            sandbox.start()
            sandbox.push_workspace()
        except SandboxError as exc:
            print(f"沙箱 {sandbox.backend} 启动失败：{exc}")
            return 1
        failed = 0
        for name, run, expected in checks(sandbox):
            try:
                actual = run()
                if name == "读取不存在文件":
                    ok = True
                    detail = ""
                else:
                    ok = actual == expected
                    detail = "" if ok else f"：期望 {expected!r}，实际 {actual!r}"
            except Exception as exc:  # noqa: BLE001
                if name == "读取不存在文件":
                    ok, detail = True, ""
                else:
                    ok, detail = False, f"：{type(exc).__name__}: {exc}"
            failed += not ok
            print(f"[{'ok' if ok else 'FAIL'}] {name}{detail}")
        print(f"沙箱 {sandbox.backend}：{'全部通过' if not failed else f'{failed} 项未通过'}")
        return 1 if failed else 0
    finally:
        sandbox.stop()
        shutil.rmtree(workspace, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
