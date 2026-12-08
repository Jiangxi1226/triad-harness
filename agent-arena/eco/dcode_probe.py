"""Deep Agents Code（dcode）探针：安装诊断 + headless 调用本地 mock。

Windows 官方不直接支持 dcode（需要 WSL/Linux 容器），本探针先验证
Windows 下 CLI 可启动与 doctor 诊断，再尝试 headless 调用本地 OpenAI 兼容端点。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from eco._mock import start_mock, stop_mock  # noqa: E402
from eco.common import OUT, free_port, run, write  # noqa: E402

KEY = "dcode"
REPO = Path(__file__).resolve().parents[2]
DCODE = REPO / "agent-arena" / "_eco" / "venvs" / "dcode" / "Scripts" / "dcode.exe"
HOME = OUT / "dcode_home"


def _env() -> dict:
    env = os.environ.copy()
    HOME.mkdir(parents=True, exist_ok=True)
    env.update(
        {
            "USERPROFILE": str(HOME),
            "HOME": str(HOME),
            "NO_PROXY": "127.0.0.1,localhost",
            "no_proxy": "127.0.0.1,localhost",
            "PYTHONIOENCODING": "utf-8",
        }
    )
    return env


def _requests(base: str) -> int:
    try:
        with urllib.request.urlopen(f"{base}/_requests", timeout=5) as resp:
            return len(json.loads(resp.read().decode("utf-8")).get("requests", []))
    except Exception:  # noqa: BLE001
        return 0


def main() -> int:
    exe = str(DCODE) if DCODE.exists() else "dcode"
    help_run = run([exe, "--help"], env=_env(), timeout=90)
    help_text = (help_run.stdout or "") + (help_run.stderr or "")
    version = next((line.strip() for line in help_text.splitlines() if "deepagents-code" in line), "")
    doctor = run([exe, "doctor"], env=_env(), timeout=120)
    doctor_text = (doctor.stdout or "") + (doctor.stderr or "")
    installed = "deepagents-code:" in doctor_text
    platform_note = next(
        (line.strip() for line in doctor_text.splitlines() if "Platform:" in line or "Platform" in line), ""
    )

    port = free_port()
    server = start_mock(port)
    base = f"http://127.0.0.1:{port}"
    headless = {"attempted": True}
    try:
        # LangChain 1.x 的 ChatOpenAI 默认走 OpenAI Responses API（/v1/responses），
        # 探针 mock 实现的是 chat completions，这里显式关闭 Responses API。
        params = json.dumps(
            {"base_url": f"{base}/v1", "api_key": "mock-key", "use_responses_api": False}
        )
        env = _env()
        env.update({"OPENAI_BASE_URL": f"{base}/v1", "OPENAI_API_BASE": f"{base}/v1", "OPENAI_API_KEY": "mock-key"})
        before = _requests(base)
        started = time.time()
        run_dcode = run(
            [
                exe,
                "-M",
                "openai:mock-deep",
                "--model-params",
                params,
                "-n",
                "只回复 OK [[scenario:noop]]",
                "--no-tracing",
            ],
            env=env,
            timeout=240,
        )
        out = ((run_dcode.stdout or "") + (run_dcode.stderr or ""))[-1800:]
        after = _requests(base)
        hit_mock = after > before
        headless.update(
            exit=run_dcode.returncode,
            duration_s=round(time.time() - started, 2),
            hit_mock=hit_mock,
            mock_requests=after - before,
            output=out,
        )
    except Exception as exc:  # noqa: BLE001
        headless.update(exit=-1, error=f"{type(exc).__name__}: {exc}")
    finally:
        stop_mock(server)

    ok = installed and headless.get("hit_mock") and "OK" in (headless.get("output") or "")
    status = "pass" if ok else ("partial" if installed else "blocked")
    write(
        KEY,
        status,
        version=version,
        installed=installed,
        platform=platform_note,
        doctor_excerpt=doctor_text[-900:],
        headless=headless,
        note="" if ok else "Windows 下 CLI/服务可启动，但 headless 服务未把本地 OpenAI 兼容 base_url 传给模型调用",
    )
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
