"""pi-codes（Rust SDK）探针：编译并跑通真实 pi --mode rpc 往返。"""

from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from eco._mock import start_mock, stop_mock  # noqa: E402
from eco.common import OUT, REPO, free_port, run, tail, write  # noqa: E402

KEY = "pi_codes"
HERE = Path(__file__).resolve().parent


def _cargo() -> str:
    exe = shutil.which("cargo")
    if exe:
        return exe
    candidate = Path.home() / ".cargo" / "bin" / ("cargo.exe" if os.name == "nt" else "cargo")
    return str(candidate)


def main() -> int:
    home = OUT / "rust_pi_home"
    ws = OUT / "rust_ws"
    home.mkdir(parents=True, exist_ok=True)
    ws.mkdir(parents=True, exist_ok=True)

    port = free_port()
    server = start_mock(port)
    try:
        base = f"http://127.0.0.1:{port}"
        (home / "models.json").write_text(
            json.dumps(
                {
                    "providers": {
                        "mock": {
                            "baseUrl": f"{base}/v1",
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
        env = {
            "PI_CODING_AGENT_DIR": str(home),
            "ARENA_RUST_WS": str(ws),
            "PATH": os.pathsep.join(
                [
                    str(Path(os.environ.get("APPDATA", "")) / "npm"),
                    str(Path.home() / ".cargo" / "bin"),
                    os.environ.get("PATH", ""),
                ]
            ),
            "RUSTUP_TOOLCHAIN": "stable",
        }
        build = run([_cargo(), "build", "--quiet"], cwd=HERE, timeout=900, env=env)
        if build.returncode != 0:
            write(
                KEY,
                "blocked",
                stage="cargo-build",
                output=tail((build.stdout or "") + (build.stderr or ""), 2500),
            )
            return 1
        execute = run([_cargo(), "run", "--quiet"], cwd=HERE, timeout=240, env=env)
        output = (execute.stdout or "") + (execute.stderr or "")
        ok = execute.returncode == 0 and "RUST_PROBE_DONE" in output and "RUST_RPC_OK" in output
        write(
            KEY,
            "pass" if ok else "partial",
            crate="pi-codes 1.7.0",
            rustc="1.100.1",
            exit=execute.returncode,
            output=tail(output, 2500),
        )
        return 0 if ok else 1
    finally:
        stop_mock(server)


if __name__ == "__main__":
    raise SystemExit(main())
