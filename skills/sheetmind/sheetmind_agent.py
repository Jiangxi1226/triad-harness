#!/usr/bin/env python3
"""SheetMind 式表格多 Agent 反思脚本。

Manager（规划）→ Executor（受限 BNF 命令执行）→ Reflection（验收与重试/止损）。
推理与定位解耦：先按表名/表头证据定位列，再决定执行动作；失败指纹重复即止损。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
CORE_ROOT = REPO_ROOT / "packages" / "core"
if str(CORE_ROOT) not in sys.path:
    sys.path.insert(0, str(CORE_ROOT))

from agentplatform.reflection import ReflectionTracker, locate_candidates  # noqa: E402
from openpyxl import load_workbook  # noqa: E402

VALID_COMMANDS = {"FILL_NULLS": 4, "NORMALIZE_WHITESPACE": 3, "DEDUP": 3, "ROUND_NUMBERS": 4, "CHECK": 3}
FILL_STRATEGIES = {"zero", "mean", "mode", "forward_fill", "text"}
FALLBACK_STRATEGIES = ("forward_fill", "mode", "zero", "text")


# ---------------------------------------------------------------- Manager：BNF 解析与规划

def parse_commands(plan_text: str) -> list[dict[str, Any]]:
    """解析 BNF 计划：命令以 ``;`` 或换行分隔，参数以空白分隔；非法命令直接报错。"""
    commands: list[dict[str, Any]] = []
    for raw in re.split(r"[;\n]+", str(plan_text or "")):
        part = raw.strip()
        if not part:
            continue
        tokens = part.split()
        verb = tokens[0].upper()
        if verb not in VALID_COMMANDS:
            raise ValueError(f"不支持的 BNF 命令：{tokens[0]}")
        expected = VALID_COMMANDS[verb]
        if len(tokens) < expected:
            raise ValueError(f"命令 {verb} 需要 {expected - 1} 个参数，实际 {part!r}")
        sheet, column = tokens[1], tokens[2]
        command: dict[str, Any] = {"verb": verb, "sheet": sheet, "column": column}
        if verb == "FILL_NULLS":
            strategy = tokens[3].lower()
            if strategy not in FILL_STRATEGIES:
                raise ValueError(f"FILL_NULLS 策略不支持：{tokens[3]}（可选：{', '.join(sorted(FILL_STRATEGIES))}）")
            command["strategy"] = strategy
        elif verb == "ROUND_NUMBERS":
            try:
                command["digits"] = max(0, min(10, int(tokens[3])))
            except ValueError as exc:
                raise ValueError(f"ROUND_NUMBERS 位数必须是整数：{tokens[3]}") from exc
        commands.append(command)
    if not commands:
        raise ValueError("计划为空：请提供至少一条 BNF 命令")
    return commands


def _sheet_headers(workbook_path: Path) -> list[dict[str, Any]]:
    wb = load_workbook(str(workbook_path), read_only=True, data_only=True)
    items: list[dict[str, Any]] = []
    for ws in wb.worksheets:
        first_row = next(ws.iter_rows(min_row=1, max_row=1, values_only=True), tuple())
        headers = [str(value).strip() for value in first_row if value is not None and str(value).strip()]
        items.append({"id": ws.title, "name": ws.title, "headers": " ".join(headers),
                      "description": f"工作表 {ws.title}，表头：{', '.join(headers[:20])}"})
    return items


def _sheet_from_goal(goal: str, items: list[dict[str, Any]]) -> str:
    candidates = locate_candidates(items, goal, limit=3)
    return candidates[0] if candidates else str(items[0]["id"])


def plan_from_goal(workbook_path: Path, goal: str) -> list[dict[str, Any]]:
    """把自然语言目标规划为 BNF 命令；无法确定列时按表头/空值证据定位。"""
    items = _sheet_headers(workbook_path)
    if not items:
        raise ValueError("工作簿中没有工作表")
    sheet = _sheet_from_goal(goal, items)
    wb = load_workbook(str(workbook_path), read_only=True, data_only=True)
    ws = wb[sheet]
    rows = list(ws.iter_rows(values_only=True))
    headers = [str(value).strip() for value in (rows[0] if rows else tuple()) if value is not None]
    data_rows = rows[1:]

    def first_column_with_nulls() -> str:
        for index, name in enumerate(headers):
            if any(index >= len(row) or row[index] is None or str(row[index]).strip() == "" for row in data_rows):
                return name
        return headers[0] if headers else "A"

    def column_from_text(segment: str) -> str:
        explicit = re.search(r"(?:列|字段)\s*(?:名)?\s*[=：:]?\s*([\w\u4e00-\u9fa5]+)", segment)
        if explicit:
            located = locate_candidates([{"id": name, "headers": name} for name in headers], explicit.group(1), limit=1)
            if located:
                return located[0]
            return explicit.group(1)
        located = locate_candidates([{"id": name, "headers": name} for name in headers], segment, limit=1)
        if located:
            return located[0]
        return headers[0] if headers else "A"

    commands: list[dict[str, Any]] = []
    for segment in re.split(r"[;；\n]+", goal):
        segment = segment.strip()
        if not segment:
            continue
        if re.search(r"空值|缺失|为空|补全|填充|null", segment, re.I):
            strategy = "forward_fill" if re.search(r"前向|上一行|forward", segment, re.I) else (
                "mean" if re.search(r"均值|平均|mean", segment, re.I) else (
                    "mode" if re.search(r"众数|most|mode", segment, re.I) else (
                        "zero" if re.search(r"填\s*0|zero|置零", segment, re.I) else (
                            "text" if re.search(r"文本|待补充|空格", segment, re.I) else "mean"))))
            column = column_from_text(segment) if re.search(r"列|字段", segment) else first_column_with_nulls()
            commands.append({"verb": "FILL_NULLS", "sheet": sheet, "column": column, "strategy": strategy})
        elif re.search(r"去重|重复", segment):
            column = column_from_text(segment) if re.search(r"列|字段|按|依据", segment) else (headers[0] if headers else "A")
            commands.append({"verb": "DEDUP", "sheet": sheet, "column": column})
        elif re.search(r"空白|空格|首尾|trim", segment, re.I):
            column = column_from_text(segment) if re.search(r"列|字段", segment) else (headers[0] if headers else "A")
            commands.append({"verb": "NORMALIZE_WHITESPACE", "sheet": sheet, "column": column})
        elif re.search(r"四舍五入|小数|取整|round", segment, re.I):
            match = re.search(r"(\d)\s*位", segment)
            digits = int(match.group(1)) if match else 2
            column = column_from_text(segment) if re.search(r"列|字段", segment) else (headers[0] if headers else "A")
            commands.append({"verb": "ROUND_NUMBERS", "sheet": sheet, "column": column, "digits": digits})
    if not commands:
        raise ValueError("无法从目标中识别出表格清洗动作，请改用 --plan 显式给出 BNF 命令")
    return commands


# ---------------------------------------------------------------- Executor：受限命令执行

def _resolve_column(ws: Any, name: str) -> int:
    header_row = next(ws.iter_rows(min_row=1, max_row=1, values_only=True), tuple())
    headers = [("" if value is None else str(value).strip()) for value in header_row]
    if name in headers:
        return headers.index(name) + 1
    for index, header in enumerate(headers):
        if header and (name in header or header in name):
            return index + 1
    raise ValueError(f"工作表 {ws.title} 中找不到列：{name}")


def _is_empty(value: Any) -> bool:
    return value is None or (isinstance(value, str) and value.strip() == "")


def execute_command(wb: Any, command: dict[str, Any]) -> dict[str, Any]:
    verb, sheet = command["verb"], command["sheet"]
    if sheet not in wb.sheetnames:
        raise ValueError(f"工作表不存在：{sheet}")
    ws = wb[sheet]
    col_index = _resolve_column(ws, command["column"])
    column_name = str(next(ws.iter_rows(min_row=1, max_row=1, values_only=True))[col_index - 1])
    max_row = ws.max_row
    if verb == "FILL_NULLS":
        strategy = str(command.get("strategy") or "mean")
        values = [ws.cell(row=row, column=col_index).value for row in range(2, max_row + 1)]
        numeric = [float(value) for value in values if isinstance(value, (int, float)) and not isinstance(value, bool)]
        replacement: Any = None
        if strategy == "zero":
            replacement = 0
        elif strategy == "text":
            replacement = "待补充"
        elif strategy == "mean":
            replacement = round(sum(numeric) / len(numeric), 2) if numeric else "待补充"
        elif strategy == "mode":
            counts: dict[str, int] = {}
            for value in values:
                if not _is_empty(value):
                    key = str(value)
                    counts[key] = counts.get(key, 0) + 1
            if counts:
                mode_text = max(counts.items(), key=lambda pair: pair[1])[0]
                if re.fullmatch(r"-?\d+(\.\d+)?", mode_text):
                    replacement = float(mode_text) if "." in mode_text else int(mode_text)
                else:
                    replacement = mode_text
            else:
                replacement = 0 if numeric else "待补充"
        filled = 0
        last: Any = None
        for row in range(2, max_row + 1):
            cell = ws.cell(row=row, column=col_index)
            if _is_empty(cell.value):
                if strategy == "forward_fill":
                    if last is None:
                        continue
                    cell.value = last
                else:
                    cell.value = replacement
                filled += 1
            else:
                last = cell.value
        return {"verb": verb, "sheet": sheet, "column": column_name, "strategy": strategy, "changed": filled}
    if verb == "NORMALIZE_WHITESPACE":
        changed = 0
        for row in range(2, max_row + 1):
            cell = ws.cell(row=row, column=col_index)
            if isinstance(cell.value, str):
                normalized = re.sub(r"\s+", " ", cell.value).strip()
                if normalized != cell.value:
                    cell.value = normalized
                    changed += 1
        return {"verb": verb, "sheet": sheet, "column": column_name, "changed": changed}
    if verb == "DEDUP":
        seen: set[str] = set()
        remove_rows: list[int] = []
        for row in range(2, max_row + 1):
            key = ws.cell(row=row, column=col_index).value
            key_text = "" if key is None else str(key).strip()
            if key_text in seen:
                remove_rows.append(row)
            else:
                seen.add(key_text)
        for row in reversed(remove_rows):
            ws.delete_rows(row, 1)
        return {"verb": verb, "sheet": sheet, "column": column_name, "removed": len(remove_rows)}
    if verb == "ROUND_NUMBERS":
        digits = int(command.get("digits", 2))
        changed = 0
        for row in range(2, max_row + 1):
            cell = ws.cell(row=row, column=col_index)
            if isinstance(cell.value, (int, float)) and not isinstance(cell.value, bool):
                rounded = round(float(cell.value), digits)
                if rounded != cell.value:
                    cell.value = rounded
                    changed += 1
        return {"verb": verb, "sheet": sheet, "column": column_name, "digits": digits, "changed": changed}
    if verb == "CHECK":
        nulls = sum(1 for row in range(2, max_row + 1) if _is_empty(ws.cell(row=row, column=col_index).value))
        return {"verb": verb, "sheet": sheet, "column": column_name, "nulls": nulls, "rows": max(0, max_row - 1)}
    raise ValueError(f"不支持的命令：{verb}")


def execute_plan(workbook_path: Path, output_path: Path, commands: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], Any]:
    wb = load_workbook(str(workbook_path))
    results: list[dict[str, Any]] = []
    for command in commands:
        results.append(execute_command(wb, command))
    output_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(str(output_path))
    return results, wb


def verify_plan(wb: Any, commands: list[dict[str, Any]], initial_rows: dict[str, int]) -> dict[str, Any]:
    """Reflection 验收：目标列无空值、去重键无重复、非去重场景行数不减少。"""
    failures: list[str] = []
    for command in commands:
        verb, sheet = command["verb"], command["sheet"]
        if sheet not in wb.sheetnames:
            failures.append(f"缺少工作表：{sheet}")
            continue
        ws = wb[sheet]
        col_index = _resolve_column(ws, command["column"])
        values = [ws.cell(row=row, column=col_index).value for row in range(2, max(ws.max_row, 1) + 1)]
        column_name = str(next(ws.iter_rows(min_row=1, max_row=1, values_only=True))[col_index - 1])
        if verb == "FILL_NULLS":
            nulls = sum(1 for value in values if _is_empty(value))
            if nulls > 0:
                failures.append(f"工作表 {sheet} 列 {column_name} 仍有 {nulls} 个空值")
        elif verb == "DEDUP":
            seen: set[str] = set()
            duplicates = 0
            for value in values:
                key = "" if value is None else str(value).strip()
                if key in seen:
                    duplicates += 1
                seen.add(key)
            if duplicates:
                failures.append(f"工作表 {sheet} 列 {column_name} 仍有 {duplicates} 条重复")
        elif verb in ("CHECK",):
            nulls = sum(1 for value in values if _is_empty(value))
            if nulls > 0:
                failures.append(f"工作表 {sheet} 列 {column_name} 检查到 {nulls} 个空值")
        else:
            rows_now = max(0, ws.max_row - 1)
            has_dedup = any(item["verb"] == "DEDUP" for item in commands)
            if not has_dedup and rows_now < initial_rows.get(sheet, 0):
                failures.append(f"工作表 {sheet} 行数异常减少：{initial_rows.get(sheet, 0)} → {rows_now}")
    # 若仅执行 CHECK，空值本身不是失败
    if all(command["verb"] == "CHECK" for command in commands):
        failures = []
    return {"ok": not failures, "failures": failures}


def _revise_commands(commands: list[dict[str, Any]], verification: dict[str, Any]) -> list[dict[str, Any]]:
    """反思后调整动作：对仍有空值的列切换 FILL_NULLS 策略，避免原地重复同一动作。"""
    revised: list[dict[str, Any]] = []
    hints = " ".join(str(item) for item in verification.get("failures") or [])
    for command in commands:
        updated = dict(command)
        if updated["verb"] == "FILL_NULLS" and (updated["column"] in hints or updated["sheet"] in hints):
            current = str(updated.get("strategy") or "mean")
            next_strategy = next((item for item in FALLBACK_STRATEGIES if item != current), "text")
            updated["strategy"] = next_strategy
        revised.append(updated)
    return revised


def run_agent(workbook_path: Path, output_path: Path, *, goal: str = "", plan_text: str = "") -> dict[str, Any]:
    if not workbook_path.is_file():
        return {"ok": False, "error": f"输入文件不存在：{workbook_path}"}
    try:
        commands = parse_commands(plan_text) if plan_text.strip() else plan_from_goal(workbook_path, goal)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    wb_init = load_workbook(str(workbook_path), read_only=True)
    initial_rows = {ws.title: max(0, ws.max_row - 1) for ws in wb_init.worksheets}
    tracker = ReflectionTracker(goal=goal or plan_text, max_retries=2, max_steps=8)
    tracker.record("plan", json.dumps(commands, ensure_ascii=False), {"ok": True})
    iterations: list[dict[str, Any]] = []
    verification: dict[str, Any] = {"ok": False, "failures": ["尚未执行"]}
    history: list[list[dict[str, Any]]] = []
    for index in range(tracker.max_retries + 1):
        results, wb = execute_plan(workbook_path, output_path, commands)
        verification = verify_plan(wb, commands, initial_rows)
        decision = tracker.decide(verification)
        tracker.record("reflect", "verify" if verification.get("ok") else "revise", {"ok": True}, verification)
        iterations.append({"iteration": index + 1, "commands": commands, "results": results,
                           "verification": verification, "decision": decision})
        history.append(commands)
        if not decision.get("retry"):
            break
        commands = _revise_commands(commands, verification)
    return {
        "ok": bool(verification.get("ok")), "input": str(workbook_path), "output": str(output_path),
        "commands": history[-1] if history else [], "iterations": iterations,
        "reflection": tracker.to_dict(), "verification": verification,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="SheetMind 表格多 Agent 反思（BNF 受限命令）")
    sub = parser.add_subparsers(dest="command", required=True)
    plan_parser = sub.add_parser("plan", help="仅生成 BNF 计划")
    plan_parser.add_argument("--input", required=True)
    plan_parser.add_argument("--goal", required=True)
    run_parser = sub.add_parser("run", help="规划并执行清洗，输出副本")
    run_parser.add_argument("--input", required=True)
    run_parser.add_argument("--output", required=True)
    run_parser.add_argument("--goal", default="")
    run_parser.add_argument("--plan", default="")
    args = parser.parse_args(argv)
    if args.command == "plan":
        try:
            commands = parse_commands(args.plan) if getattr(args, "plan", "").strip() else plan_from_goal(
                Path(args.input), args.goal)
            payload = {"ok": True, "plan": commands}
        except (ValueError, OSError) as exc:
            payload = {"ok": False, "error": str(exc)}
    else:
        payload = run_agent(Path(args.input), Path(args.output), goal=args.goal, plan_text=args.plan)
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0 if payload.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
