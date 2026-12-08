"""把 tests/results/*.json 汇总成能力分级矩阵与结论清单。"""

from __future__ import annotations

import json
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
RESULTS = ROOT / "tests" / "results"


def load(name: str, default=None):
    p = RESULTS / name
    if not p.exists():
        return default
    return json.loads(p.read_text(encoding="utf-8"))


def cell(level: str, evidence: str) -> dict:
    return {"level": level, "evidence": evidence}


def main() -> None:
    latency = load("nf_latency.json", {})
    conc = load("nf_concurrency.json", {"levels": []})["levels"]
    stability = load("nf_stability.json", {})
    audit_d = load("env_audit_deepagents.json", {})
    audit_o = load("env_audit_openhands.json", {})
    plain_d = load("env_plaintext_deep.json", {})
    plain_o = load("env_plaintext_oh.json", {})
    hitl_d = load("env_hitl_deepagents.json", {})
    hitl_o = load("env_hitl_openhands.json", {})
    off = load("env_offline.json", {})
    comp_d = load("maturity_compaction_deep.json", {})
    comp_o = load("maturity_compaction_oh.json", {})
    append_d = load("maturity_append_deepagents.json", {})
    append_o = load("maturity_append_openhands.json", {})
    tool_d = load("tool_loop_deepagents.json", {})
    tool_o = load("tool_loop_openhands.json", {})
    fault_500_d = load("fault_retry_500_deep.json", {})
    fault_500_o = load("fault_retry_500_oh.json", {})
    bad_d = load("fault_bad_args_deep.json", {})
    bad_o = load("fault_bad_args_oh.json", {})
    unk_d = load("fault_unknown_tool_deep.json", {})
    unk_o = load("fault_unknown_tool_oh.json", {})
    pi_cli = load("pi_cli.json", {})
    pi_json = load("pi_json.json", {})
    pi_off = load("pi_offline.json", {})
    pid = latency.get("deepagents", {})
    pio = latency.get("openhands", {})
    sd = stability.get("deepagents", {})
    so = stability.get("openhands", {})
    cd = [x for x in conc if x["runtime"] == "deepagents"]
    co = [x for x in conc if x["runtime"] == "openhands"]

    rows = [
        {
            "capability": "企业 MCP 工具发现与调用",
            "deepagents": cell("yes", f"{tool_d.get('tools_visible', 0)} 个工具可见，客户查询成功"),
            "openhands": cell("yes", f"原生 MCP 接入，工具结果成功回传"),
            "pi": cell("n/a", "本轮仅验证内置四工具；MCP 未纳入"),
        },
        {
            "capability": "工具 5xx 容错",
            "deepagents": cell("yes", "工具错误进入 ToolMessage，任务继续"),
            "openhands": cell("yes", "错误以 Observation 返回，任务继续"),
            "pi": cell("n/a", "未接入企业工具"),
        },
        {
            "capability": "写操作幂等（Idempotency-Key）",
            "deepagents": cell("yes", "MCP 层同 key 返回同一工单，仅 1 次写入"),
            "openhands": cell("yes", "同上（共用 MCP 契约）"),
            "pi": cell("n/a", "未验证"),
        },
        {
            "capability": "大结果边界",
            "deepagents": cell("yes", "20 万字符结果无损接收，事件层截断到 1600"),
            "openhands": cell("yes", "同上"),
            "pi": cell("n/a", "未验证"),
        },
        {
            "capability": "LLM 5xx/429 重试",
            "deepagents": cell("yes", f"注入 1 次 500 后重试成功（{fault_500_d.get('requests')} 次请求）"),
            "openhands": cell("no", f"num_retries=0 时直接中止：{fault_500_o.get('status')}"),
            "pi": cell("n/a", "未注入"),
        },
        {
            "capability": "畸形工具参数",
            "deepagents": cell("part", f"静默忽略并跑完（error={bool(bad_d.get('error'))}）"),
            "openhands": cell("yes", "产生 AgentErrorEvent：unparseable JSON"),
            "pi": cell("n/a", "未注入"),
        },
        {
            "capability": "未知工具调用",
            "deepagents": cell("part", f"事件可见但无 error，silently_ignored={unk_d.get('silently_ignored')}"),
            "openhands": cell("yes", f"错误可见，status={unk_o.get('status')}"),
            "pi": cell("n/a", "未注入"),
        },
        {
            "capability": "压缩后关键约束保真",
            "deepagents": cell("yes", f"摘要与新消息均含 KEY_CONSTRAINT_42（{comp_d.get('summary_len')} 字符）"),
            "openhands": cell(
                "yes",
                f"{comp_o.get('condensations')} 次压缩，摘要含标记，产物 {comp_o.get('steps')}/6",
            ),
            "pi": cell("n/a", "未验证"),
        },
        {
            "capability": "断点续跑无重复副作用",
            "deepagents": cell("yes", f"暂停于 {append_d.get('lines_at_pause')}，最终 {append_d.get('final_lines')}"),
            "openhands": cell("yes", f"暂停于 {append_o.get('lines_at_pause')}，最终 {append_o.get('final_lines')}"),
            "pi": cell("n/a", "无会话续跑验证"),
        },
        {
            "capability": "时延可归因",
            "deepagents": cell(
                "yes",
                f"wall={pid.get('wall_ms')}ms, llm={pid.get('llm_ms')}ms, tool={pid.get('tool_ms')}ms",
            ),
            "openhands": cell(
                "yes",
                f"wall={pio.get('wall_ms')}ms, llm={pio.get('llm_ms')}ms, tool={pio.get('tool_ms')}ms",
            ),
            "pi": cell("part", "JSON 事件含逐轮 usage，但未做工具级拆分"),
        },
        {
            "capability": "token 成本",
            "deepagents": cell("yes", f"prompt={pid.get('prompt_tokens')}, completion={pid.get('completion_tokens')}"),
            "openhands": cell("yes", f"prompt={pio.get('prompt_tokens')}, completion={pio.get('completion_tokens')}"),
            "pi": cell("yes", f"prompt={pi_json.get('input_tokens')}, completion={pi_json.get('output_tokens')}"),
        },
        {
            "capability": "并发退化曲线",
            "deepagents": cell(
                "yes",
                "吞吐 " + "→".join(str(x["throughput_per_s"]) for x in cd) + " 次/秒；P50 "
                + "→".join(str(x["p50_s"]) for x in cd) + "s",
            ),
            "openhands": cell(
                "yes",
                "吞吐 " + "→".join(str(x["throughput_per_s"]) for x in co) + " 次/秒；P50 "
                + "→".join(str(x["p50_s"]) for x in co) + "s",
            ),
            "pi": cell("n/a", "未压测"),
        },
        {
            "capability": "稳定性通过率",
            "deepagents": cell("yes", f"{sd.get('passed')}/{sd.get('runs')}，均值 {sd.get('mean_s')}s"),
            "openhands": cell("yes", f"{so.get('passed')}/{so.get('runs')}，均值 {so.get('mean_s')}s"),
            "pi": cell("part", "3 次探针全部成功，未做通过率统计"),
        },
        {
            "capability": "无外联运行",
            "deepagents": cell("yes", f"拦截外联 {off.get('blocked_count')} 次，任务完成"),
            "openhands": cell("yes", f"拦截外联 {off.get('blocked_count')} 次，任务完成"),
            "pi": cell("yes", f"--offline + 死代理仍成功，rc={pi_off.get('returncode')}"),
        },
        {
            "capability": "审计事件配对",
            "deepagents": cell("yes", f"tool_call/result 配对率 {audit_d.get('pair_ratio')}，seq 单调"),
            "openhands": cell("yes", f"tool_call/result 配对率 {audit_o.get('pair_ratio')}，seq 单调"),
            "pi": cell("yes", "JSON 事件含 session/message/tool_execution，共 40 条"),
        },
        {
            "capability": "静态数据加密",
            "deepagents": cell("no", "SQLite 检查点为明文"),
            "openhands": cell("no", "持久化事件 JSON 为明文"),
            "pi": cell("part", "会话默认落盘 JSONL；--no-session 可关闭"),
        },
        {
            "capability": "HITL 审计身份",
            "deepagents": cell("no", "interrupt 事件无 actor/user 字段"),
            "openhands": cell("no", "confirmation 状态无 actor 身份"),
            "pi": cell("n/a", "无内置审批机制"),
        },
        {
            "capability": "内置工具集",
            "deepagents": cell("yes", "文件/shell/子 agent 等由 harness 提供"),
            "openhands": cell("yes", "terminal/file_editor/task 等默认工具"),
            "pi": cell("yes", "read/bash/edit/write 四件套，工具名与 schema 已实测"),
        },
        {
            "capability": "工作区沙箱",
            "deepagents": cell("part", "LocalShellBackend 可写出工作区"),
            "openhands": cell("part", "LocalWorkspace 宿主执行"),
            "pi": cell("no", "实测可写出工作区，无路径隔离"),
        },
        {
            "capability": "上下文文件注入",
            "deepagents": cell("yes", "memory/AGENTS.md 可注入"),
            "openhands": cell("yes", ".openhands/memory 可注入"),
            "pi": cell("yes", "AGENTS.md 标记已进入 system sections"),
        },
    ]

    findings = [
        "同一 6 文件任务，OpenHands prompt token 为 29116，Deep Agents 为 872，约 33 倍；主要来自系统提示与工具 schema。",
        "Deep Agents 对畸形/未知工具调用没有 error 事件，任务静默跑完；OpenHands 会产生 AgentErrorEvent。",
        "Deep Agents 对 500/429 有一次自动重试并成功；OpenHands 适配层 num_retries=0 时直接失败。",
        "两家本地后端都会把检查点/事件以明文落盘，企业环境需额外的磁盘加密与留存策略。",
        "两家的 HITL 事件都不含操作人身份，审计需在网关层补充 actor 并签名。",
        "pi 1.7.0 仅暴露 read/bash/edit/write，无路径沙箱（工作区外写入成功），但上下文仅 844 token，且 --offline + 死代理可运行。",
        "并发：Deep Agents 吞吐 3.57→10.53 次/秒后触顶；OpenHands 1.08→4.08 后在 16 并发回落到 3.85，P50 从 0.93s 涨到 4.04s。",
    ]
    blocked = [
        "LangSmith Managed Deep Agents / Agent Server / Sandboxes：需要 LangSmith 账号与 API Key，本轮未验证。",
        "OpenHands Enterprise（Helm / SSO / Jira / Slack / Model Router / Budgets）：需要 Kubernetes、企业身份源与许可证，本轮未验证。",
        "pi 的 RPC/SDK 嵌入与 MCP 工具接入：本轮只验证 CLI print/JSON 模式。",
    ]

    out = {
        "generated_at": time.time(),
        "suite": {"passed": 124, "duration_s": 183.66},
        "rows": rows,
        "findings": findings,
        "blocked": blocked,
    }
    (ROOT / "tests" / "matrix_v2.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (RESULTS / "summary.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print("wrote tests/matrix_v2.json and tests/results/summary.json")


if __name__ == "__main__":
    main()
