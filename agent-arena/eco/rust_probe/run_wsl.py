"""pi-codes（Rust SDK）WSL 探针：在 WSL Ubuntu 内编译，并驱动真实 pi --mode rpc。

Windows 本机只有 MSVC 目标且缺 link.exe；WSL 内用 rustup stable + build-essential
完成编译。pi CLI 复用 Windows 侧已安装的 Node 包，通过 /mnt/c 互操作启动。
"""

from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from eco.common import OUT, tail, write  # noqa: E402

KEY = "pi_codes"
HERE = Path(__file__).resolve().parent
PI_CLI = Path(os.environ.get("APPDATA", "")) / "npm" / "node_modules" / "@earendil-works" / "pi-coding-agent" / "dist" / "bundle" / "cli.js"


def wsl_path(path: Path) -> str:
    text = str(path.resolve())
    return f"/mnt/{text[0].lower()}/" + text[3:].replace("\\", "/")


def run_wsl(script: str, timeout: int = 1800) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["wsl", "-d", "Ubuntu", "--", "bash", "-lc", script],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )


def main() -> int:
    home = OUT / "rust_pi_home"
    ws = OUT / "rust_ws"
    home.mkdir(parents=True, exist_ok=True)
    ws.mkdir(parents=True, exist_ok=True)
    (home / "models.json").write_text(
        json.dumps(
            {
                "providers": {
                    "mock": {
                        "baseUrl": "http://127.0.0.1:9/v1",
                        "api": "openai-completions",
                        "apiKey": "mock-key",
                        "models": [
                            {
                                "id": "mock-pi",
                                "name": "mock-pi",
                                "reasoning": False,
                                "input": ["text"],
                                "cost": {"input": 0, "output": 0, "cacheRead": 0, "cacheWrite": 0},
                                "contextWindow": 128000,
                                "maxTokens": 8192,
                            }
                        ],
                    }
                }
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    cli_wsl = wsl_path(PI_CLI)
    # wsl.exe 转发 bash -lc 时会剥掉 heredoc 定界符的单引号，导致正文里的 $ 被提前展开；
    # 这里用 base64 传入包装脚本，避免任何 shell 展开。
    wrapper = (
        "#!/bin/sh\n"
        "# WSL 互操作不会把新设环境变量传给 Windows 进程，改用 --agent-dir 显式传参。\n"
        'if [ -n "$PI_CODING_AGENT_DIR" ]; then\n'
        '  set -- --agent-dir "$(wslpath -w "$PI_CODING_AGENT_DIR")" "$@"\n'
        "fi\n"
        'exec "/mnt/c/Program Files/nodejs/node.exe" "$(wslpath -w "$PI_CLI_JS")" "$@"\n'
    )
    wrapper_b64 = base64.b64encode(wrapper.encode("utf-8")).decode("ascii")
    script = f"""
set -e
export PATH="$HOME/bin:$HOME/rust-1.100.1/bin:/usr/bin:/usr/local/bin:$PATH"
export CARGO_TARGET_DIR="$HOME/arena-rust-target"
export PI_CODING_AGENT_DIR="{wsl_path(home)}"
export PI_CLI_JS="{cli_wsl}"
export ARENA_RUST_WS="{wsl_path(ws)}"
mkdir -p "$HOME/bin"
echo '{wrapper_b64}' | base64 -d > "$HOME/bin/pi"
chmod +x "$HOME/bin/pi"
cd "{wsl_path(HERE)}"
cargo build --quiet
cargo run --quiet
"""
    try:
        result = run_wsl(script)
        output = (result.stdout or "") + (result.stderr or "")
        ok = result.returncode == 0 and "RUST_PROBE_DONE" in output and "RUST_RPC_OK" in output
        write(
            KEY,
            "pass" if ok else "partial",
            crate="pi-codes 1.7.0",
            transport="wsl-ubuntu",
            toolchain="rust 1.100.1 (WSL, 手动安装)",
            exit=result.returncode,
            output=tail(output, 2500),
        )
        return 0 if ok else 1
    except Exception as exc:  # noqa: BLE001
        write(KEY, "blocked", error=f"{type(exc).__name__}: {exc}", transport="wsl-ubuntu")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
