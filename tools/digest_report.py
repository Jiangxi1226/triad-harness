"""导出一次运行的产物哈希与事件序列，用于 Windows / Linux 两平台的一致性验收。

  python tools/digest_report.py <run_id> [--out report.json]                            导出已有运行
  python tools/digest_report.py --scenario main [--runtime openhands] --out a.json    新发起一次运行，结束后导出
  python tools/digest_report.py --compare windows.json linux.json [--ignore-hashes]    比较两份导出

导出内容：产物的名称与 sha256、事件序列（每条事件的 kind 与 agent）、运行状态。
事件正文里可能带有本机路径与耗时，不参与比较；比较的是产物哈希与事件序列。
文本产物另记一份「统一成 LF 换行后」的哈希：Windows 上以文本模式写出的文件是 CRLF，
字节不同但内容相同，比较时不算差异（会单独提示）。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import httpx

API_URL = os.environ.get("PLATFORM_API_URL", "http://127.0.0.1:8000")
PASSWORD = os.environ.get("PLATFORM_DEMO_PASSWORD", "88888888")
TERMINAL = {"done", "needs_fix", "error", "rejected", "cancelled", "expired", "waiting_approval"}
SCENARIO_TEXT = {"main": "构建 todo CLI 演示项目", "office_budget": "预算偏差分析", "approval": "写一个受保护文件。",
                 "office_clean": "清洗销售明细", "office_pptx": "制作预算汇报 PPT", "tools_probe": "查询客户 C001"}


@contextmanager
def api() -> Iterator[httpx.Client]:
    """以管理员身份登录后的客户端。"""
    with httpx.Client(base_url=API_URL, timeout=60.0) as client:
        login = client.post("/v1/auth/login", json={"email": "admin@example.com", "password": PASSWORD})
        login.raise_for_status()
        client.headers["X-CSRF-Token"] = login.json()["csrf_token"]
        yield client


def launch(scenario: str, runtime: str, timeout: float = 300.0) -> str:
    """经控制面新发起一次运行并等到结束，返回运行 id。"""
    with api() as client:
        session = client.post("/v1/sessions", json={"runtime": runtime, "title": f"digest {scenario}", "kind": "task"})
        session.raise_for_status()
        run = client.post("/v1/runs", json={"session_id": session.json()["session"]["id"],
                                            "input": SCENARIO_TEXT.get(scenario, scenario), "scenario": scenario})
        run.raise_for_status()
        run_id = run.json()["run"]["id"]
        deadline = time.time() + timeout
        while time.time() < deadline:
            status = client.get(f"/v1/runs/{run_id}").json()["run"]["status"]
            if status in TERMINAL:
                return run_id
            time.sleep(1)
        raise SystemExit(f"运行 {run_id} 未在 {timeout}s 内结束")


def text_hash(data: bytes) -> str | None:
    """文本产物统一成 LF 换行后的哈希；二进制内容返回 None。"""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return None
    if "\0" in text:
        return None
    return hashlib.sha256(text.replace("\r\n", "\n").encode("utf-8")).hexdigest()


def export(run_id: str) -> dict[str, Any]:
    with api() as client:
        run = client.get(f"/v1/runs/{run_id}")
        run.raise_for_status()
        events = client.get(f"/v1/runs/{run_id}/events", params={"limit": 2000}).json()["events"]
        digest = client.get(f"/v1/runs/{run_id}/digest").json()
        detail = run.json()
        text_hashes: dict[str, str] = {}
        for artifact in detail["artifacts"]:
            content = client.get(artifact["download_url"])
            content.raise_for_status()
            normalized = text_hash(content.content)
            if normalized:
                text_hashes[artifact["name"]] = normalized
    return {
        "run_id": run_id,
        "status": detail["run"]["status"],
        "runtime": detail["run"]["runtime"],
        "scenario": detail["run"]["scenario"],
        "artifacts": {a["name"]: a["sha256"] for a in detail["artifacts"]},
        "text_hashes": text_hashes,
        "artifact_sizes": {a["name"]: a["size"] for a in detail["artifacts"]},
        "event_sequence": [[e["seq"], e["kind"], e["agent"]] for e in events],
        "artifact_digest": digest["artifact_digest"],
        "event_digest": digest["event_digest"],
    }


def newline_only_diffs(left: dict[str, Any], right: dict[str, Any]) -> list[str]:
    """原始哈希不同、但统一换行符后内容相同的产物。"""
    right_hashes = right.get("text_hashes", {})
    return sorted(
        name for name, raw in left["artifacts"].items()
        if name in right["artifacts"] and right["artifacts"][name] != raw
        and left.get("text_hashes", {}).get(name) is not None and left["text_hashes"][name] == right_hashes.get(name)
    )


def compare(left: dict[str, Any], right: dict[str, Any], *, ignore_hashes: bool = False) -> list[str]:
    """ignore_hashes：办公文档库里会写入生成时间戳，xlsx / docx 的字节每次都不同，只比较产物清单。"""
    problems = []
    if set(left["artifacts"]) != set(right["artifacts"]):
        only_left = sorted(set(left["artifacts"]) - set(right["artifacts"]))
        only_right = sorted(set(right["artifacts"]) - set(left["artifacts"]))
        problems.append(f"产物不一致：仅左侧 {only_left}，仅右侧 {only_right}")
    elif not ignore_hashes and left["artifacts"] != right["artifacts"]:
        eol_only = set(newline_only_diffs(left, right))
        changed = sorted(k for k in left["artifacts"] if left["artifacts"][k] != right["artifacts"][k] and k not in eol_only)
        if changed:
            problems.append(f"产物哈希不一致：{changed}")
    if left["event_sequence"] != right["event_sequence"]:
        kinds_left = [k for _, k, _ in left["event_sequence"]]
        kinds_right = [k for _, k, _ in right["event_sequence"]]
        first = next((i for i, (a, b) in enumerate(zip(kinds_left, kinds_right, strict=False)) if a != b), min(len(kinds_left), len(kinds_right)))
        problems.append(f"事件序列不一致：首个差异在第 {first + 1} 条，左侧 {len(kinds_left)} 条，右侧 {len(kinds_right)} 条")
    if left["status"] != right["status"]:
        problems.append(f"运行状态不一致：{left['status']} vs {right['status']}")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="产物哈希与事件序列的导出与比较")
    parser.add_argument("run_id", nargs="?", help="要导出的运行 id")
    parser.add_argument("--scenario", default=None, help="新发起一次运行：场景 id")
    parser.add_argument("--runtime", default="openhands", choices=["openhands"], help="配合 --scenario：运行时，默认 openhands")
    parser.add_argument("--out", default=None, help="导出到的 JSON 文件（缺省打印到标准输出）")
    parser.add_argument("--compare", nargs=2, metavar=("A", "B"), help="比较两份导出文件")
    parser.add_argument("--ignore-hashes", action="store_true", help="比较时只看产物清单，不比较字节哈希")
    args = parser.parse_args(argv)

    if args.compare:
        left = json.loads(Path(args.compare[0]).read_text(encoding="utf-8"))
        right = json.loads(Path(args.compare[1]).read_text(encoding="utf-8"))
        problems = compare(left, right, ignore_hashes=args.ignore_hashes)
        if not args.ignore_hashes:
            for name in newline_only_diffs(left, right):
                print(f"换行符不同（CRLF / LF），内容一致：{name}")
        print("一致" if not problems else "\n".join(problems))
        print(f"产物 {len(left['artifacts'])} 个，事件 {len(left['event_sequence'])} 条；"
              f"右侧产物 {len(right['artifacts'])} 个，事件 {len(right['event_sequence'])} 条")
        return 1 if problems else 0

    if args.scenario:
        args.run_id = launch(args.scenario, args.runtime)
        print(f"运行 {args.run_id}（{args.runtime} / {args.scenario}）已结束", file=sys.stderr)
    if not args.run_id:
        parser.error("需要运行 id、--scenario，或 --compare")
    report = export(args.run_id)
    if args.out:
        Path(args.out).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"已导出 {args.out}：产物 {len(report['artifacts'])} 个，事件 {len(report['event_sequence'])} 条，状态 {report['status']}")
    else:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
