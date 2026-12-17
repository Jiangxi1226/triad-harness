"""代码工作流 Harness 命令行入口。

  python tools/harness.py status
  python tools/harness.py diff
  python tools/harness.py checkpoint -m "完成 X"
  python tools/harness.py checkpoints --limit 10
  python tools/harness.py restore --commit HEAD
  python tools/harness.py patch change.diff
  python tools/harness.py edit app.py "old" "new" --all
  python tools/harness.py test --command "pytest -q" --timeout 600

所有命令默认操作当前目录；用 ``--workspace`` 指定其他工作区。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
for extra in (ROOT, ROOT / "packages" / "core", ROOT / "tools"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

from agentplatform.harness import HarnessError, HarnessWorkspace  # noqa: E402


def _print(data: dict[str, Any]) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="harness", description="代码工作流 Harness")
    parser.add_argument("--workspace", default=".", help="工作区路径，默认当前目录")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("status", help="查看变更与检查点")

    diff = sub.add_parser("diff", help="查看相对最后一次检查点的 diff")
    diff.add_argument("--max-chars", type=int, default=20000)

    checkpoint = sub.add_parser("checkpoint", help="保存检查点")
    checkpoint.add_argument("-m", "--message", default="")

    checkpoints = sub.add_parser("checkpoints", help="列出检查点")
    checkpoints.add_argument("--limit", type=int, default=20)

    restore = sub.add_parser("restore", help="恢复到检查点")
    restore.add_argument("--commit", default="", help="检查点哈希或引用，默认 HEAD")
    restore.add_argument("--clean", action="store_true", help="同时删除未跟踪文件")
    restore.add_argument("--no-save-current", action="store_true", help="恢复前不自动保存当前改动")

    patch = sub.add_parser("patch", help="应用 unified diff")
    patch.add_argument("file", nargs="?", help="补丁文件；省略时从标准输入读取")

    edit = sub.add_parser("edit", help="精确字符串替换")
    edit.add_argument("path")
    edit.add_argument("old")
    edit.add_argument("new")
    edit.add_argument("--all", action="store_true", help="替换所有匹配")

    test = sub.add_parser("test", help="运行测试")
    test.add_argument("--command", default="", help="显式命令；省略时自动识别")
    test.add_argument("--timeout", type=int, default=600)

    exec_parser = sub.add_parser("exec", help="无头执行一个任务，输出 JSONL 事件")
    exec_parser.add_argument("text", help="任务内容")
    exec_parser.add_argument("--runtime", default="openhands", choices=["openhands"], help="运行时（仅支持 openhands）")
    exec_parser.add_argument("--scenario", default="main")
    exec_parser.add_argument("--session", default="", help="复用已有会话 ID")
    exec_parser.add_argument("--last", action="store_true", help="复用最近一个同类会话")
    exec_parser.add_argument("--title", default="")
    exec_parser.add_argument("--model-profile-id", default=None)
    exec_parser.add_argument("--api-url", default=os.environ.get("PLATFORM_API_URL", "http://127.0.0.1:8000"))
    exec_parser.add_argument("--email", default=os.environ.get("PLATFORM_EMAIL", "admin@example.com"))
    exec_parser.add_argument("--password", default=os.environ.get("PLATFORM_PASSWORD") or os.environ.get("PLATFORM_DEMO_PASSWORD") or "88888888")
    exec_parser.add_argument("--timeout", type=float, default=1800)
    exec_parser.add_argument("--approve", action="store_true", help="等待审批时自动批准")
    exec_parser.add_argument("--quiet", action="store_true", help="只输出最终结果")
    exec_parser.add_argument("--plan", action="store_true", help="只生成计划，不修改文件")
    exec_parser.add_argument("-o", "--output-last-message", default="", help="把最后一条消息写入文件")
    exec_parser.add_argument("--output-schema", default="", help="JSON Schema 文件：要求最终消息是符合该 schema 的 JSON")
    exec_parser.add_argument("--sandbox", choices=["read-only", "workspace-write", "danger-full-access"], default=None,
                             help="本次运行的 Linux 命令沙箱档位")
    exec_parser.add_argument("--approval-policy", choices=["untrusted", "on-request", "never"], default=None,
                             help="本次运行的人工审批策略")
    exec_parser.add_argument("--add-dir", action="append", default=[], dest="add_dirs",
                             help="额外只读目录，可重复；需在 PLATFORM_ADD_DIR_ROOTS 允许范围内")
    exec_parser.add_argument("--out-dir", default="", help="运行结束后把新增/修改的产物复制到该目录；需在 PLATFORM_OUTPUT_ROOTS 允许范围内")
    exec_parser.add_argument("--image", action="append", default=[],
                             help="附带图片，可重复；上传后作为视觉输入交给模型")
    exec_parser.add_argument("--search", action="store_true", help="启用联网搜索工具")
    exec_parser.add_argument("--no-network", action="store_true", help="沙箱内禁止网络（默认关闭网络）")
    exec_parser.add_argument("--network", action="store_true", help="沙箱内允许网络")

    return parser


def _ask_approval(client: Any, run_id: str) -> str:
    """交互式审批：返回 approved / rejected / hold。非交互环境保持等待。"""
    items = client.pending_approvals(run_id)
    if not items:
        return "hold"
    for item in items:
        print(json.dumps({"type": "approval", "id": item.get("id"), "title": item.get("title"),
                          "summary": str(item.get("summary") or "")[:4000]}, ensure_ascii=False), flush=True)
    if not sys.stdin.isatty():
        print(json.dumps({"type": "approval_hint",
                          "message": "非交互环境：用 --approve 自动批准，或保持等待"}, ensure_ascii=False), flush=True)
        return "hold"
    answer = input("批准这些操作？[y]批准 [n]拒绝 [回车]保持等待：").strip().lower()
    if answer in ("y", "yes"):
        for item in items:
            client.decide(str(item["id"]), "approve", note="CLI 交互批准")
        return "approved"
    if answer in ("n", "no"):
        for item in items:
            client.decide(str(item["id"]), "reject", note="CLI 交互拒绝")
        return "rejected"
    return "hold"


def _check_schema(message: str, schema: dict[str, Any]) -> str | None:
    """校验最终消息是否符合 output-schema；返回错误说明，通过时返回 None。"""
    try:
        payload = json.loads(message)
    except json.JSONDecodeError as exc:
        return f"最终消息不是合法 JSON：{exc}"
    try:
        import jsonschema
    except ImportError:
        return None  # 未安装 jsonschema 时只做 JSON 解析检查
    try:
        jsonschema.validate(payload, schema)
    except Exception as exc:  # noqa: BLE001 - 各种校验错误统一成一条说明
        return f"最终消息不符合 output-schema：{exc}"
    return None


def _exec(args: argparse.Namespace) -> int:
    from api_client import ApiClientError, PlatformClient

    try:
        with PlatformClient(args.api_url, args.email, args.password) as client:
            client.login()
            session_id = args.session
            kind = "chat" if args.plan else "task"
            scenario = "chat" if args.plan else args.scenario
            text = args.text
            schema: dict[str, Any] | None = None
            if args.output_schema:
                schema = json.loads(Path(args.output_schema).read_text(encoding="utf-8-sig"))
                text += ("\n\n最终输出必须是一个 JSON 值，且符合以下 JSON Schema，不要包在代码块里：\n"
                         + json.dumps(schema, ensure_ascii=False))
            if args.plan:
                text = (
                    "先不要修改任何文件，也不要运行会改文件的命令。请阅读当前工作区，输出一份可执行的计划："
                    "目标、涉及文件、步骤、验证命令、风险。\n\n任务：" + text
                )
            if not session_id and args.last:
                latest = client.latest_session(args.runtime)
                if latest:
                    session_id = str(latest["id"])
                    if not args.quiet:
                        print(json.dumps({"type": "resume", "session_id": session_id,
                                          "title": latest.get("title")}, ensure_ascii=False), flush=True)
            if not session_id:
                session = client.create_session(args.runtime, args.title or args.text[:40], kind=kind)
                session_id = session["id"]
            image_ids: list[str] = []
            for image in args.image:
                source = Path(image).expanduser()
                if source.stat().st_size > 20 * 1024 * 1024:
                    raise ValueError(f"图片 {source.name} 超过视觉输入 20MB 上限")
                uploaded = client.upload_file(session_id, image)
                image_ids.append(str(uploaded["id"]))
                if not args.quiet:
                    print(json.dumps({"type": "upload", "file": uploaded}, ensure_ascii=False), flush=True)
            network_access = True if args.network else (False if args.no_network else None)
            run = client.create_run(session_id, text, scenario, args.model_profile_id,
                                    sandbox_mode=args.sandbox, approval_policy=args.approval_policy,
                                    sandbox_network_access=network_access,
                                    add_dirs=[str(Path(item).expanduser().resolve()) for item in args.add_dirs] or None,
                                    images=image_ids or None, web_search=True if args.search else None,
                                    output_dir=str(Path(args.out_dir).expanduser().resolve()) if args.out_dir else None)
            run_id = run["id"]
            if not args.quiet:
                print(json.dumps({"type": "run", "run": run}, ensure_ascii=False), flush=True)

            printed = {"seq": 0}

            def on_event(event: dict[str, Any]) -> None:
                seq = int(event.get("seq") or 0)
                if seq <= printed["seq"]:
                    return
                printed["seq"] = seq
                if not args.quiet:
                    print(json.dumps({"type": "event", **event}, ensure_ascii=False), flush=True)

            status = ""
            while True:
                status = client.wait(run_id, on_event=on_event, timeout=args.timeout,
                                     auto_approve=args.approve, after=printed["seq"])
                if status != "waiting_approval" or args.approve:
                    break
                if _ask_approval(client, run_id) == "hold":
                    break
            detail = client.get_run(run_id)
            message = client.last_message(run_id)
            output_path = ""
            if args.output_last_message:
                output_path = str(Path(args.output_last_message).expanduser())
                Path(output_path).parent.mkdir(parents=True, exist_ok=True)
                Path(output_path).write_text(message, encoding="utf-8")
            schema_error = _check_schema(message, schema) if schema else None
            print(json.dumps({"type": "result", "status": status, "run": detail.get("run"),
                              "artifacts": detail.get("artifacts", []), "last_message": message,
                              "output_file": output_path or None, "schema_error": schema_error},
                             ensure_ascii=False, indent=2))
            if schema_error:
                return 4
            if status == "done":
                return 0
            if status == "waiting_approval":
                return 3
            return 1
    except TimeoutError as exc:
        print(json.dumps({"type": "result", "status": "timeout", "error": str(exc)}, ensure_ascii=False, indent=2))
        return 2
    except (ApiClientError, OSError, ValueError) as exc:
        print(json.dumps({"type": "error", "error": str(exc)}, ensure_ascii=False, indent=2))
        return 1


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        harness = HarnessWorkspace(args.workspace)
        if args.command == "status":
            _print({"ok": True, **harness.status()})
        elif args.command == "diff":
            _print({"ok": True, **harness.diff(args.max_chars)})
        elif args.command == "checkpoint":
            _print({"ok": True, **harness.checkpoint(args.message)})
        elif args.command == "checkpoints":
            _print({"ok": True, "checkpoints": harness.checkpoints(args.limit)})
        elif args.command == "restore":
            _print({"ok": True, **harness.restore(args.commit or None, clean=args.clean,
                                                   save_current=not args.no_save_current)})
        elif args.command == "patch":
            patch = Path(args.file).read_text(encoding="utf-8") if args.file else sys.stdin.read()
            _print({"ok": True, **harness.apply_patch(patch)})
        elif args.command == "edit":
            _print({"ok": True, **harness.edit_file(args.path, args.old, args.new, replace_all=args.all)})
        elif args.command == "test":
            _print(harness.run_tests(args.command or None, timeout=args.timeout))
        elif args.command == "exec":
            return _exec(args)
        else:  # pragma: no cover - argparse 已限制
            raise HarnessError(f"未知命令：{args.command}")
        return 0
    except (HarnessError, OSError, ValueError) as exc:
        _print({"ok": False, "error": str(exc)})
        return 1


if __name__ == "__main__":
    sys.exit(main())
