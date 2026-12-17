"""直接驱动执行器跑一条流程（不经 API 与队列），用于快速验证运行时适配层。

  python tools/dev_flow.py --runtime openhands --scenario office_budget
  python tools/dev_flow.py --runtime openhands --scenario approval --decision approve
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "packages" / "core"))

SCENARIO_TEXT = {
    "main": "构建 todo CLI 演示项目",
    "approval": "写一个受保护文件。",
    "office_budget": "预算偏差分析",
    "office_clean": "清洗销售明细",
    "office_pptx": "制作预算汇报 PPT",
    "tools_probe": "查询客户 C001",
}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--runtime", default="openhands", choices=["openhands"])
    parser.add_argument("--scenario", default="main")
    parser.add_argument("--decision", default=None, choices=["approve", "reject"])
    parser.add_argument("--chat", action="store_true")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    for name in ("httpx", "httpx2", "urllib3", "httpcore", "openai", "LiteLLM"):
        logging.getLogger(name).setLevel(logging.WARNING)

    from agentplatform import repo
    from agentplatform.db import db_session, tenant_scope
    from agentplatform.models import Tenant, Workspace
    from apps.worker import executor

    with db_session(admin=True) as db:
        tenant = db.query(Tenant).filter(Tenant.slug == "acme").first()
        ws = db.query(Workspace).filter(Workspace.tenant_id == tenant.id).first()
        user = repo.find_user_by_email(db, "admin@example.com")
        tid, wid, uid = str(tenant.id), str(ws.id), str(user.id)
    kind = "chat" if args.chat else "task"
    text = "你好，介绍一下你自己" if args.chat else SCENARIO_TEXT.get(args.scenario, args.scenario)
    with tenant_scope(tid), db_session() as db:
        srow = repo.create_session(db, tenant_id=tid, workspace_id=wid, owner_id=uid, runtime=args.runtime,
                                   title=f"dev_flow {args.runtime} {args.scenario}", kind=kind)
        run, _ = repo.create_run(db, session=srow, owner_id=uid, input=text, scenario=args.scenario, sandbox="local", kind=kind)
        rid = str(run.id)

    def show(out: dict) -> None:
        print("OUTCOME", json.dumps(out, ensure_ascii=False))

    started = time.time()
    out = executor.run_job(rid, "start")
    if out.get("status") == "waiting_approval" and args.decision:
        out = executor.run_job(rid, args.decision)
    show(out)
    with tenant_scope(tid), db_session() as db:
        r = repo.get_run(db, tid, rid)
        events = repo.list_events(db, tid, rid)
        print(f"status={r.status} error={r.error} events={len(events)} tool_calls={r.tool_calls} "
              f"artifacts={len(repo.list_artifacts(db, tid, rid))} wall={round(time.time() - started, 1)}s")
        if args.verbose:
            for e in events:
                print(f"  #{e.seq} {e.kind:11s} {e.agent:5s} {e.title[:36]!r} {e.body[:80]!r}")
        approvals = repo.list_approvals(db, tid)[0]
        for a in approvals:
            print(f"approval {a.id} {a.status} decided_by={a.decided_by}")
        print("files:", [a.name for a in repo.list_artifacts(db, tid, rid)])
    return 0 if out.get("status") in ("done", "rejected", "paused") else 1


if __name__ == "__main__":
    sys.exit(main())
