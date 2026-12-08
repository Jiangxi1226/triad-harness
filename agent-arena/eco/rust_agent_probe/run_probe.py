"""pi_agent_rust 探针：WSL 内 cargo install 后，用本地 mock 跑一次 headless 任务。"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from eco.common import OUT, REPO, free_port, tail, write  # noqa: E402

KEY = "pi_agent_rust"


def wsl_path(path: Path) -> str:
    text = str(path.resolve())
    return f"/mnt/{text[0].lower()}/" + text[3:].replace("\\", "/")


def run_wsl(script: str, timeout: int = 2400) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["wsl", "-d", "Ubuntu", "--", "bash", "-lc", script],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )


def main() -> int:
    port = free_port()
    home = "/tmp/arena-agent-rust-home"
    agent_dir = f"{home}/.pi/agent"
    repo = wsl_path(REPO / "agent-arena")
    version = os.environ.get("PI_AGENT_RUST_VERSION", "0.8.0")
    install_root = f"$HOME/pi-agent-rust-{version}"
    binary = f"{install_root}/bin/pi"

    build = run_wsl(
        f"""
set -e
export PATH="$HOME/rust-1.100.1/bin:/usr/bin:/usr/local/bin:$PATH"
# 该 crate 默认 release 使用 LTO + 单 codegen unit，会吃掉 WSL 全部内存；
# 探针只需可运行的二进制，显式关掉 LTO、提高并行度。
export CARGO_PROFILE_RELEASE_LTO=off
export CARGO_PROFILE_RELEASE_CODEGEN_UNITS=16
export CARGO_PROFILE_RELEASE_OPT_LEVEL=2
# ftui-runtime 0.9.0 在 stable 上使用了 #![feature(unix_send_signal)]，
# 这里用 RUSTC_BOOTSTRAP=1 放行；同时复用 target 目录，重试不必全量重编。
export RUSTC_BOOTSTRAP=1
export CARGO_TARGET_DIR="$HOME/pi-agent-rust-target"
rustc --version
if [ ! -x "{binary}" ]; then
  cargo install pi_agent_rust --version {version} --root "{install_root}" --locked -j 1
fi
"{binary}" --version
""",
        timeout=2400,
    )
    build_out = (build.stdout or "") + (build.stderr or "")
    if build.returncode != 0:
        write(
            KEY,
            "blocked",
            stage="cargo-install",
            crate=f"pi_agent_rust {version}",
            output=tail(build_out, 2500),
        )
        return 1

    # wsl.exe 转发 bash -lc 时会改写引号，直接把脚本落地成文件再执行，避免转义问题。
    script = f"""
set -e
mkdir -p "{agent_dir}"
cat > "{agent_dir}/models.json" <<'JSONEOF'
{{
  "providers": {{
    "mock": {{
      "api": "openai-completions",
      "baseUrl": "http://127.0.0.1:{port}/v1",
      "apiKey": "mock-key",
      "models": [
        {{"id": "mock-deep", "contextWindow": 128000, "maxTokens": 8192}}
      ]
    }}
  }}
}}
JSONEOF
cd "{repo}"
"$HOME/arena-eco/bin/python" -m uvicorn mock_llm:app --host 127.0.0.1 --port {port} >/tmp/arena-agent-rust-mock.log 2>&1 &
MOCK_PID=$!
for i in $(seq 1 50); do
  if curl -sf "http://127.0.0.1:{port}/health" >/dev/null; then break; fi
  sleep 0.2
done
set +e
HOME="{home}" "{binary}" --provider mock --model mock-deep -p "只回复 OK [[scenario:noop]]"
RC=$?
kill $MOCK_PID 2>/dev/null || true
exit $RC
"""
    OUT.mkdir(parents=True, exist_ok=True)
    script_path = OUT / "pi_agent_rust_run.sh"
    script_path.write_text(script, encoding="utf-8", newline="\n")
    run = subprocess.run(
        ["wsl", "-d", "Ubuntu", "--", "bash", wsl_path(script_path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=300,
    )
    output = (run.stdout or "") + (run.stderr or "")
    ok = run.returncode == 0 and "OK" in output
    write(
        KEY,
        "pass" if ok else "partial",
        crate=f"pi_agent_rust {version}",
        transport="wsl-ubuntu",
        version_excerpt=tail(build_out, 300),
        exit=run.returncode,
        output=tail(output, 2000),
    )
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
