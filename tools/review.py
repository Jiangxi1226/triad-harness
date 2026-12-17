"""代码审查入口：读取本地 git 改动，交给平台运行一次只读审查。

  python tools/review.py                       # 审查未提交的改动
  python tools/review.py --staged              # 审查已暂存的改动
  python tools/review.py --base origin/main    # 审查相对基线的差异
  python tools/review.py --commit HEAD~1       # 审查某个提交
  git diff | python tools/review.py --diff-file -

审查结果按严重程度输出；--json 输出机器可读结果，--output 写入文件。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
for extra in (ROOT, ROOT / "packages" / "core", ROOT / "tools"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

MAX_DIFF_CHARS = 12_000  # 单次运行的任务文本上限是 20000 字符，留出提示词与说明的余量
MAX_CHUNKS = 6

PROMPT = """你是资深代码审查者。审查下面的代码差异，只报告真实、可证实的问题，不要修改任何文件。

要求：
1. 每条 finding 标明严重程度（blocker / major / minor）、文件与行号、问题说明、修复建议。
2. 优先找正确性、安全、数据一致性与并发问题；其次才是性能与可维护性。
3. 没有发现问题时明确说「未发现需要修改的问题」，不要为了凑数编造。
4. 用中文输出，保持简洁。

代码差异：
```diff
{diff}
```
"""


def _git(args: list[str]) -> str:
    result = subprocess.run(["git", *args], cwd=Path.cwd(), capture_output=True, text=True,
                            encoding="utf-8", errors="replace")
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or f"git {' '.join(args)} 失败")
    return result.stdout


def collect_diff(args: argparse.Namespace) -> str:
    if args.diff_file:
        if args.diff_file == "-":
            return sys.stdin.read()
        return Path(args.diff_file).read_text(encoding="utf-8-sig")
    if args.commit:
        return _git(["show", "--format=", "--no-ext-diff", "--unified=3", args.commit])
    cmd = ["diff", "--no-ext-diff", "--unified=3"]
    if args.staged:
        cmd.append("--cached")
    if args.base:
        cmd.append(args.base)
    return _git(cmd)


def split_diff(diff: str, limit: int = MAX_DIFF_CHARS) -> list[str]:
    """按文件切分差异，避免单次运行超过任务文本上限；超长单文件再按字符切。"""
    parts = [part for part in re.split(r"(?m)(?=^diff --git )", diff) if part]
    chunks: list[str] = []
    current = ""
    for part in parts:
        if len(part) > limit:
            if current:
                chunks.append(current)
                current = ""
            chunks.extend(part[index:index + limit] for index in range(0, len(part), limit))
        elif len(current) + len(part) > limit:
            chunks.append(current)
            current = part
        else:
            current += part
    if current:
        chunks.append(current)
    return chunks


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="review", description="代码审查：本地 diff → 平台审查运行")
    parser.add_argument("--base", default="", help="相对基线审查，例如 origin/main")
    parser.add_argument("--commit", default="", help="审查指定提交")
    parser.add_argument("--staged", action="store_true", help="只审查已暂存的改动")
    parser.add_argument("--diff-file", default="", help="从文件读取 diff；- 表示标准输入")
    parser.add_argument("--runtime", default="openhands", choices=["openhands"], help="运行时（仅支持 openhands）")
    parser.add_argument("--model-profile-id", default=None)
    parser.add_argument("--timeout", type=float, default=1800)
    parser.add_argument("--api-url", default=os.environ.get("PLATFORM_API_URL", "http://127.0.0.1:8000"))
    parser.add_argument("--email", default=os.environ.get("PLATFORM_EMAIL", "admin@example.com"))
    parser.add_argument("--password", default=os.environ.get("PLATFORM_PASSWORD") or os.environ.get("PLATFORM_DEMO_PASSWORD") or "88888888")
    parser.add_argument("--output", default="", help="把审查结果写入文件")
    parser.add_argument("--json", action="store_true", help="输出 JSON 结果")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        diff = collect_diff(args)
    except (RuntimeError, OSError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 1
    if not diff.strip():
        print(json.dumps({"ok": True, "status": "empty", "message": "没有可审查的改动"}, ensure_ascii=False))
        return 0
    chunks = split_diff(diff)
    truncated = len(chunks) > MAX_CHUNKS
    chunks = chunks[:MAX_CHUNKS]

    from api_client import ApiClientError, PlatformClient

    sections: list[str] = []
    status = "done"
    try:
        with PlatformClient(args.api_url, args.email, args.password) as client:
            client.login()
            for index, chunk in enumerate(chunks, start=1):
                prompt = PROMPT.format(diff=chunk)
                session = client.create_session(args.runtime, f"代码审查 {index}/{len(chunks)}", kind="task")
                run = client.create_run(str(session["id"]), prompt, "main", args.model_profile_id)
                status = client.wait(str(run["id"]), timeout=args.timeout, auto_approve=True)
                message = client.last_message(str(run["id"]))
                if len(chunks) > 1:
                    sections.append(f"## 片段 {index}/{len(chunks)}\n\n{message}")
                else:
                    sections.append(message)
                if status != "done":
                    break
    except (ApiClientError, OSError, TimeoutError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 1

    message = "\n\n".join(sections)
    if truncated:
        message += f"\n\n（差异较大，只审查了前 {MAX_CHUNKS} 段）"
    if args.output:
        target = Path(args.output).expanduser()
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(message, encoding="utf-8")
    if args.json:
        print(json.dumps({"ok": status == "done", "status": status, "runtime": args.runtime,
                          "chunks": len(chunks), "diff_truncated": truncated,
                          "findings": message}, ensure_ascii=False, indent=2))
    else:
        print(message)
    return 0 if status == "done" else 1


if __name__ == "__main__":
    sys.exit(main())
