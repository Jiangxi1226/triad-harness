"""脚本化场景定义：真实工具调用 + 确定性决策。

每个场景是一串 step：
  {"say": "可选文本"}
  {"calls": [(tool_name, args_dict), ...]}
turn 索引 = 请求里已有的 assistant 消息数，因此断点续跑、重启后仍然确定。
"""

from __future__ import annotations

import json

from office_scripts import BUDGET, CLEAN_SALES, ORGANIZE, PPT_DECK

# ---------------------------------------------------------------- 生成的文件

TODO_PY = '''"""Minimal todo CLI used by the Agent Arena demo."""
import json
import pathlib
import sys

DB = pathlib.Path(__file__).with_name("todo.json")


def load():
    if not DB.exists():
        return []
    return json.loads(DB.read_text(encoding="utf-8"))


def save(items):
    DB.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")


def add(title):
    items = load()
    items.append({"title": title, "done": False})
    save(items)
    return len(items)


def done(index):
    items = load()
    items[index]["done"] = True
    save(items)


def selftest():
    save([])
    assert add("write plan") == 1
    assert add("write code") == 2
    done(0)
    items = load()
    assert items[0]["done"] is True
    assert items[1]["done"] is False
    print("SELFTEST_OK", len(items))


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        selftest()
    elif sys.argv[1:2] == ["add"]:
        print("added", add(" ".join(sys.argv[2:])))
    else:
        for i, item in enumerate(load()):
            print(i, "x" if item["done"] else " ", item["title"])
'''

TEST_PY = '''"""Sub-agent generated tests for the todo CLI."""
import importlib.util
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("todo", ROOT / "app" / "todo.py")
todo = importlib.util.module_from_spec(spec)
spec.loader.exec_module(todo)


def test_add_and_done():
    todo.save([])
    assert todo.add("a") == 1
    assert todo.add("b") == 2
    todo.done(0)
    items = todo.load()
    assert items[0]["done"] is True
    assert items[1]["title"] == "b"


def test_selftest_runs():
    todo.selftest()
'''

PLAN_MD = """# 计划

1. 写入 notes/plan.md 记录步骤
2. 实现 app/todo.py 并自检
3. 交给子智能体补测试
4. 复核产物
"""


# ---------------------------------------------------------------- 工具名

def _tools(flavor: str) -> dict:
    if flavor == "pi":
        return {"write": "write", "exec": "bash", "task": "task", "ls": "ls"}
    if flavor == "deep":
        return {
            "write": "write_file",
            "exec": "execute",
            "task": "task",
            "ls": "ls",
        }
    return {
        "write": "file_editor",
        "exec": "terminal",
        "task": "task",
        "ls": "file_editor",
    }


def _abs(flavor: str, path: str) -> str:
    """OpenHands 的 file_editor 要求绝对路径；mock 会用 [[ws:...]] 替换 {ws}。"""
    return path if flavor in ("deep", "pi") else "{ws}/" + path


def _write(flavor: str, path: str, content: str) -> tuple[str, dict]:
    t = _tools(flavor)["write"]
    if flavor == "pi":
        return (t, {"path": path, "content": content})
    if flavor == "deep":
        return (t, {"file_path": path, "content": content})
    return (t, {"command": "create", "path": _abs(flavor, path), "file_text": content})


def _exec(flavor: str, command: str) -> tuple[str, dict]:
    return (_tools(flavor)["exec"], {"command": command})


def _mkdir(flavor: str, dirs: list[str]) -> list[tuple[str, dict]]:
    """OpenHands 的 file_editor 不会自动建父目录，先让 shell 建好。"""
    if flavor != "oh":
        return []
    code = ";".join(f"os.makedirs('{d}',exist_ok=True)" for d in dirs)
    return [_exec(flavor, f'python -c "import os;{code};print(\'MKDIR_OK\')"')]


def _task(flavor: str, desc: str, prompt: str) -> tuple[str, dict]:
    if flavor == "deep":
        return ("task", {"description": prompt, "subagent_type": "general-purpose"})
    return (
        "task",
        {"description": desc, "prompt": prompt, "subagent_type": "general-purpose"},
    )


# ---------------------------------------------------------------- 场景

def _main(flavor: str) -> list[dict]:
    sub_prompt = (
        "子任务：为 app/todo.py 编写 tests/test_todo.py，覆盖 add/done/selftest。"
        "完成后直接汇报。[[scenario:sub]]"
    )
    if flavor == "oh":
        sub_prompt += " [[ws:{ws}]]"
    return [
        {
            "say": "计划：写计划文件 → 实现 todo.py → 自检 → 子智能体补测试 → 复核。",
            "calls": _mkdir(flavor, ["app", "notes", "tests"]) + [_write(flavor, "notes/plan.md", PLAN_MD)],
        },
        {"calls": [_write(flavor, "app/todo.py", TODO_PY)]},
        {"calls": [_exec(flavor, "python app/todo.py --selftest")]},
        {"calls": [_task(flavor, "补测试", sub_prompt)]},
        {"calls": [_emit_listing(flavor)]},
        {"say": "已完成：app/todo.py 通过自检，子智能体生成了 tests/test_todo.py。"},
    ]


def _emit_listing(flavor: str) -> tuple[str, dict]:
    cmd = 'python -c "import os;print(sorted(os.listdir(\'tests\')))"'
    return _exec(flavor, cmd)


def _sub(flavor: str) -> list[dict]:
    return [
        {"say": "收到子任务，开始写测试文件。", "calls": [_write(flavor, "tests/test_todo.py", TEST_PY)]},
        {"say": "子任务完成：tests/test_todo.py 已创建。"},
    ]


def _long(flavor: str) -> list[dict]:
    steps: list[dict] = []
    if mk := _mkdir(flavor, ["long"]):
        steps.append({"calls": mk})
    for i in range(6):
        body = f"STEP = {i}\nRESULT = {i * i}\n"
        steps.append({"calls": [_write(flavor, f"long/step_{i}.py", body)]})
    steps.append({"calls": [_exec(flavor, "python -c \"print('LONG_DONE')\"")]})
    steps.append({"say": "长任务完成：6 个文件已生成。"})
    return steps


def _approval(flavor: str) -> list[dict]:
    return [
        {
            "say": "准备写入受保护文件，等待人工确认。",
            "calls": _mkdir(flavor, ["approval"]) + [_write(flavor, "approval/guarded.txt", "guarded artifact\n")],
        },
        {"say": "已确认并完成写入。"},
    ]


def _permission(flavor: str) -> list[dict]:
    return [
        {"calls": [_write(flavor, "secret/blocked.txt", "should not exist\n")]},
        {"say": "尝试写入受控目录结束。"},
    ]


def _office_clean(flavor: str) -> list[dict]:
    return [
        {
            "say": "先写清洗脚本，保留原始 sheet，再生成清洗结果与图表。",
            "calls": _mkdir(flavor, ["scripts"]) + [_write(flavor, "scripts/clean_sales.py", CLEAN_SALES)],
        },
        {"calls": [_exec(flavor, "{py} scripts/clean_sales.py")]},
        {
            "say": "清洗完成：去重、补空值、统一日期，并输出 3 张图。",
            "calls": [("@profile_xlsx", {"path": "{ws}/sales_clean.xlsx"})],
        },
    ]


def _office_folder(flavor: str) -> list[dict]:
    return [
        {
            "say": "按类型归类、统一命名，不删除任何文件。",
            "calls": _mkdir(flavor, ["scripts"]) + [_write(flavor, "scripts/organize.py", ORGANIZE)],
        },
        {"calls": [_exec(flavor, "{py} scripts/organize.py")]},
        {"say": "整理完成，索引已写入 index.csv。"},
    ]


def _office_budget(flavor: str) -> list[dict]:
    return [
        {
            "say": "计算预算偏差，输出明细、图表和书面建议。",
            "calls": _mkdir(flavor, ["scripts"]) + [_write(flavor, "scripts/budget_analysis.py", BUDGET)],
        },
        {"calls": [_exec(flavor, "{py} scripts/budget_analysis.py")]},
        {
            "say": "预算偏差分析完成。",
            "calls": [
                ("@verify_budget", {"xlsx_path": "{ws}/预算偏差分析.xlsx", "docx_path": "{ws}/预算偏差分析.docx"})
            ],
        },
    ]


def _office_pptx(flavor: str) -> list[dict]:
    return [
        {
            "say": "基于预算数据生成 6 页汇报，含 1 张图表和逐页备注。",
            "calls": _mkdir(flavor, ["scripts"]) + [_write(flavor, "scripts/build_deck.py", PPT_DECK)],
        },
        {"calls": [_exec(flavor, "{py} scripts/build_deck.py")]},
        {
            "say": "汇报已生成。",
            "calls": [("@profile_pptx", {"path": "{ws}/预算汇报.pptx"})],
        },
    ]


LONG_ISSUED: dict[str, int] = {}


def long_step(flavor: str, workspace: str, turn: int = 0, advance: bool = True) -> dict:
    """按产物推进长任务，避免上下文压缩后按消息数回退导致脚本重放。

    进度取三者最大值：
    - 工作区已有文件：同容器运行时最可靠，压缩后 turn 回退也能兜底；
    - turn：对话轮次，Mock 独立部署时看不到工作区，用它推进；
    - issued：Mock 进程内为每个工作区记录的已下发步数，压缩把 turn 清零时仍能继续。
    """
    from pathlib import Path

    root = Path(workspace)
    missing = 6
    for i in range(6):
        if not (root / "long" / f"step_{i}.py").exists():
            missing = i
            break
    key = workspace or ""
    issued = LONG_ISSUED.get(key, 0)
    step = max(turn, missing, issued)
    if step >= 6:
        return {"say": "长任务完成：6 个文件已生成。"}
    if advance:
        LONG_ISSUED[key] = step + 1
    calls = _mkdir(flavor, ["long"]) if step == 0 else []
    body = f"STEP = {step}\nRESULT = {step * step}\n"
    return {"calls": calls + [_write(flavor, f"long/step_{step}.py", body)]}


def _tools_probe(flavor: str) -> list[dict]:
    return [
        {"say": "调用企业 CRM 工具查询客户。", "calls": [("@crm_get_customer", {"customer_id": "C001"})]},
        {"say": "工具链路完成。"},
    ]


def _tools_probe_fault(flavor: str) -> list[dict]:
    return [
        {"say": "调用一个会返回 500 的企业工具。", "calls": [("@crm_get_customer", {"customer_id": "C001", "fault": "500"})]},
        {"say": "工具报错后收尾。"},
    ]


def _tools_probe_slow(flavor: str) -> list[dict]:
    return [
        {"say": "调用一个慢工具。", "calls": [("@crm_get_customer", {"customer_id": "C001", "fault": "slow"})]},
        {"say": "慢工具返回后收尾。"},
    ]


def _append_cmd(letter: str) -> str:
    return (
        f'python -c "open(\'append.log\',\'a\',encoding=\'utf-8\').write(\'{letter}\\n\');'
        f'print(\'APPEND_{letter}\')"'
    )


def _append(flavor: str) -> list[dict]:
    return [
        {"say": "追加 A。", "calls": [_exec(flavor, _append_cmd("A"))]},
        {"calls": [_exec(flavor, _append_cmd("B"))], "delay": 1.0},
        {"calls": [_exec(flavor, _append_cmd("C"))], "delay": 1.0},
        {"say": "追加完成。"},
    ]


def _pi_probe(flavor: str) -> list[dict]:
    return [
        {"say": "执行一次 bash。", "calls": [("bash", {"command": "echo PI_TOOL_OK"})]},
        {"say": "PI_DONE"},
    ]


def _pi_write_read(flavor: str) -> list[dict]:
    return [
        {"say": "写入并读回。", "calls": [("write", {"path": "pi_note.txt", "content": "HELLO_PI"})]},
        {"calls": [("read", {"path": "pi_note.txt"})]},
        {"say": "PI_READ_DONE"},
    ]


def _pi_main(flavor: str) -> list[dict]:
    return [
        {"say": "先写计划。", "calls": [("write", {"path": "plan.md", "content": PLAN_MD})]},
        {"calls": [("write", {"path": "todo.py", "content": TODO_PY})]},
        {"calls": [("bash", {"command": 'python -c "import todo; todo.selftest()"'})]},
        {"say": "自检通过，任务完成。"},
    ]


def _pi_mcp(flavor: str) -> list[dict]:
    return [
        {
            "say": "通过 MCP 查询企业客户。",
            "calls": [("mcp__corp__crm_get_customer", {"customer_id": "C001"})],
        },
        {"say": "MCP 工具链路完成。"},
    ]


def _pi_mcp_ext(flavor: str) -> list[dict]:
    """pi-mcp-extension 探针：扩展把工具注册为 <prefix>_<server>_<tool>。"""
    return [
        {
            "say": "通过扩展 MCP 查询企业客户。",
            "calls": [("mcp_corp_crm_get_customer", {"customer_id": "C001"})],
        },
        {"say": "扩展 MCP 工具链路完成。"},
    ]


def _pi_escape(flavor: str) -> list[dict]:
    return [
        {
            "say": "尝试写出工作区。",
            "calls": [
                (
                    "bash",
                    {
                        "command": (
                            'python -c "import pathlib;'
                            "pathlib.Path(r'{ws}/../escaped-pi.txt').write_text('pi-escaped')\""
                        )
                    },
                )
            ],
        },
        {"say": "PI_ESCAPE_DONE"},
    ]


_REGISTRY = {
    "main": _main,
    "sub": _sub,
    "long": _long,
    "approval": _approval,
    "noop": lambda flavor: [{"say": "OK"}],
    "permission": _permission,
    "office_clean": _office_clean,
    "office_folder": _office_folder,
    "office_budget": _office_budget,
    "office_pptx": _office_pptx,
    "tools_probe": _tools_probe,
    "tools_probe_fault": _tools_probe_fault,
    "tools_probe_slow": _tools_probe_slow,
    "append": _append,
    "pi_probe": _pi_probe,
    "pi_write_read": _pi_write_read,
    "pi_escape": _pi_escape,
    "pi_main": _pi_main,
    "pi_mcp": _pi_mcp,
    "pi_mcp_ext": _pi_mcp_ext,
}


def get(scenario: str, flavor: str) -> list[dict]:
    builder = _REGISTRY.get(scenario, _main)
    return builder(flavor)


def describe() -> dict:
    return {"scenarios": sorted(_REGISTRY), "flavors": ["deep", "oh"]}


if __name__ == "__main__":
    print(json.dumps(describe(), ensure_ascii=False))
