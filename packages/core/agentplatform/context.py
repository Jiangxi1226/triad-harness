"""工作区长期上下文：工作区说明（团队共享的 AGENTS.md）与技能（SKILL.md）。

API 负责校验与保存；Worker 在每次运行前把它们写进工作区的 ``.agent`` 目录，并拼进系统提示词。
目录不进入产物清单，所以不会污染交付物；它随会话快照保留，恢复后场景基线（如文件整理前的哈希）不丢。
"""

from __future__ import annotations

import re
import shutil
from pathlib import Path
from typing import Any

AGENT_DIR = ".agent"
SKILLS_ROOT = Path(__file__).resolve().parents[3] / "skills"
SKILL_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
MAX_INSTRUCTIONS = 64_000
MAX_SKILL_CONTENT = 64_000
MAX_SKILL_DESCRIPTION = 500
MAX_SKILLS = 50

# 常见编码 Agent 的技能目录；平台只读取，不改写用户原有的目录
EXTERNAL_SKILL_DIRS = (".claude/skills", ".codex/skills", ".trae/skills", ".dsh/skills", ".github/skills")
EXTERNAL_INSTRUCTION_FILES = ("AGENTS.md", "CLAUDE.md", ".claude/CLAUDE.md", ".trae/rules.md")


def _skill_from_folder(folder: Path, *, source: str | None = None) -> dict[str, Any] | None:
    manifest = folder / "SKILL.md"
    if not folder.is_dir() or not manifest.is_file():
        return None
    text = manifest.read_text(encoding="utf-8", errors="replace")
    name = folder.name
    description = ""
    content = text
    if text.startswith("---"):
        parts = text.split("---", 2)
        if len(parts) >= 3:
            content = parts[2].lstrip()
            for line in parts[1].splitlines():
                key, _, value = line.partition(":")
                if key.strip() == "name" and value.strip():
                    name = value.strip()
                elif key.strip() == "description" and value.strip():
                    description = value.strip()
    # 外部目录不可信：名字必须能安全用作目录名，正文与说明也要限长
    if not SKILL_NAME.match(name):
        name = folder.name
    if not SKILL_NAME.match(name):
        return None
    content = content[:MAX_SKILL_CONTENT]
    description = (description or name)[:MAX_SKILL_DESCRIPTION]
    files = {
        item.name: item.read_text(encoding="utf-8", errors="replace")[:MAX_SKILL_CONTENT]
        for item in folder.iterdir()
        if item.is_file() and item.name != "SKILL.md"
    }
    skill: dict[str, Any] = {"name": name, "description": description, "content": content, "files": files}
    if source:
        skill["source"] = source
    return skill


def builtin_skills() -> list[dict[str, Any]]:
    """仓库 skills/ 下的内置技能；每次运行都随工作区上下文下发，三个运行时共用。"""
    if not SKILLS_ROOT.is_dir():
        return []
    result: list[dict[str, Any]] = []
    for folder in sorted(SKILLS_ROOT.iterdir()):
        skill = _skill_from_folder(folder, source="builtin")
        if skill is not None:
            result.append(skill)
    return result


def external_skills(workspace: Path | str) -> list[dict[str, Any]]:
    """读取工作区里 Claude Code / Codex / Trae / dsh 的技能目录，交给平台统一注入。"""
    root = Path(workspace)
    result: list[dict[str, Any]] = []
    for rel in EXTERNAL_SKILL_DIRS:
        base = root / rel
        if not base.is_dir():
            continue
        for folder in sorted(base.iterdir()):
            skill = _skill_from_folder(folder, source=rel)
            if skill is not None:
                result.append(skill)
    return result


def external_instructions(workspace: Path | str) -> str:
    """读取工作区根目录的 AGENTS.md / CLAUDE.md / Trae 规则，和平台说明合并。"""
    root = Path(workspace)
    parts: list[str] = []
    for rel in EXTERNAL_INSTRUCTION_FILES:
        path = root / rel
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            continue
        if text:
            parts.append(f"## {rel}\n\n{text}")

    rules_dir = root / ".trae" / "rules"
    if rules_dir.is_dir():
        for path in sorted(rules_dir.glob("*.md")):
            try:
                text = path.read_text(encoding="utf-8", errors="replace").strip()
            except OSError:
                continue
            if text:
                parts.append(f"## .trae/rules/{path.name}\n\n{text}")
    merged = "\n\n".join(parts)
    return merged[:MAX_INSTRUCTIONS]


def merge_skills(*groups: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """按名称去重，后面的组覆盖前面的组；最多 MAX_SKILLS 个。"""
    merged: dict[str, dict[str, Any]] = {}
    for group in groups:
        for skill in group:
            name = str(skill.get("name") or "").strip()
            if name:
                merged[name] = skill
    return list(merged.values())[:MAX_SKILLS]


def normalize_context(body: dict[str, Any], *, current: dict[str, Any]) -> dict[str, Any]:
    """校验并规范化要保存的上下文：只替换请求里出现的字段。"""
    instructions = current.get("instructions")
    skills = current.get("skills") or []
    if "instructions" in body:
        instructions = str(body["instructions"] or "").strip() or None
        if instructions and len(instructions) > MAX_INSTRUCTIONS:
            raise ValueError(f"工作区说明不能超过 {MAX_INSTRUCTIONS} 个字符")
    if "skills" in body:
        raw = body["skills"] or []
        if not isinstance(raw, list) or len(raw) > MAX_SKILLS:
            raise ValueError(f"技能必须是最多 {MAX_SKILLS} 个的列表")
        skills = []
        for item in raw:
            if not isinstance(item, dict):
                raise ValueError("每个技能必须是对象")
            name, description, content = (str(item.get(key) or "").strip() for key in ("name", "description", "content"))
            if not SKILL_NAME.match(name):
                raise ValueError("技能名只能用小写字母、数字和连字符，且以字母或数字开头")
            if not description or len(description) > MAX_SKILL_DESCRIPTION:
                raise ValueError(f"技能 {name} 需要一段 {MAX_SKILL_DESCRIPTION} 字以内的说明")
            if not content or len(content) > MAX_SKILL_CONTENT:
                raise ValueError(f"技能 {name} 的内容不能为空且不能超过 {MAX_SKILL_CONTENT} 个字符")
            if any(s["name"] == name for s in skills):
                raise ValueError(f"技能名重复：{name}")
            skills.append({"name": name, "description": description, "content": content})
    return {"instructions": instructions, "skills": skills}


def has_context(context: dict[str, Any] | None) -> bool:
    return bool(context and (context.get("instructions") or context.get("skills")))


def write_context(ws: Path, context: dict[str, Any] | None) -> int:
    """把说明与技能写进工作区（只替换自己写的那两个位置，目录里其他平台文件保留）。返回写入的文件数。"""
    root = ws / AGENT_DIR
    shutil.rmtree(root / "skills", ignore_errors=True)
    (root / "AGENTS.md").unlink(missing_ok=True)
    if not has_context(context):
        if root.is_dir() and not any(root.iterdir()):
            root.rmdir()
        return 0
    count = 0
    instructions = context.get("instructions")
    if instructions:
        root.mkdir(parents=True, exist_ok=True)
        (root / "AGENTS.md").write_text(f"# 工作区说明\n\n{instructions}\n", encoding="utf-8")
        count += 1
    for skill in context.get("skills") or []:
        folder = root / "skills" / skill["name"]
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "SKILL.md").write_text(
            f"---\nname: {skill['name']}\ndescription: {skill['description']}\n---\n\n{skill['content']}\n", encoding="utf-8"
        )
        for filename, file_content in (skill.get("files") or {}).items():
            target = folder / Path(filename).name
            target.write_text(file_content, encoding="utf-8")
            count += 1
        count += 1
    return count


def prompt_section(context: dict[str, Any] | None) -> str:
    """拼到系统提示词末尾的工作区上下文；没有配置时返回空串。"""
    if not has_context(context):
        return ""
    parts: list[str] = []
    instructions = context.get("instructions")
    if instructions:
        parts.append(f"## 工作区说明（团队为其定下的规矩，必须遵守）\n\n{instructions}")
    skills = context.get("skills") or []
    if skills:
        lines = "\n".join(f"- {s['name']}：{s['description']}（完整步骤见 {AGENT_DIR}/skills/{s['name']}/SKILL.md）" for s in skills)
        parts.append(f"## 技能\n\n任务与下列技能匹配时，先读取对应的 SKILL.md，按其中的步骤执行：\n\n{lines}")
    return "\n\n".join(parts)


def office_playbook() -> str:
    """办公任务的硬约束，三个运行时共用；具体工具用法见 office-delivery 技能。"""
    return (
        "## 办公交付硬约束\n\n"
        "- Word 模板带说明文字、[方括号]、【全角括号】或 {{占位符}} 时，必须用 word_tool.py fill-template 原地填充，"
        "不得用 build 重建文档，也不要用 edit_file/apply_patch 直接改 .docx（二进制会解码失败）；"
        "缺失内容写“待补充”，不要编造。\n"
        "- 成稿后补页码/修正文用 `word_tool.py replace-text <docx> <replace.json>`"
        "（spec 为 {\"replace\": {\"旧文字\": \"新文字\"}}）；不要对输出反复 fill-template，"
        "也不要用 build/XML/copy 改 docx。\n"
        "- 填写表格先分析结构（键值表/矩阵表、行列数、合并单元格、单位与期间）；行列、合并单元格和表头属于模板契约，"
        "除模板明确要求外不得增删或改写；无依据的值写“待补充”。\n"
        "- 固定模板保持结构与版式不变；占位符只有上下文能唯一确定时才填，否则写“待补充”；"
        "不得残留说明文字、示例值或“单击此处添加文本”等模板提示。\n"
        "- Excel 脏数据清洗必须优先用 sheet_tool.py clean；交付前必须调用 office_verify_cleaning，"
        "关键列空值必须为 0。\n"
        "- PPT 生成后必须调用 office_verify_pptx，检查页数、图表页、备注、空白占位符、字体与母版结构。\n"
        "- 交付前必须调用对应的 verify 工具；返回 ok=false 时按 failures 修复并重跑，不得直接结束。\n"
        "- 中间脚本、提取文本和调试文件放到 `.agent/work/`；工作区根目录只保留最终交付物和填写说明。\n"
        "- 收尾前调用平台统一验收：DA 用 office_acceptance_check()；OpenHands/Pi 用 "
        "mcp__office__acceptance_check(workspace=\"工作区绝对路径\")。ok=true 才能结束；只修未通过项，"
        "已通过的部分不要重做；连续两轮失败项没有改善就停止并说明原因，不要机械重做。\n"
        "- 页码/来源写成“（年报第 12 页）”或“年报 P12”，不要用方括号包住引用（如 [年报P12]），"
        "否则会被验收当成未填占位符。\n\n"
        "## 办公验收口径\n\n"
        "- 销售明细清洗：原 sheet 不变；关键列空值 0、无重复订单、日期统一；结论约 250—350 字。\n"
        "- 季度经营汇报：12 页，至少 2 页图表；每页备注不超过 50 个汉字；无空白占位符；"
        "不新增模板字体；母版/版式/页面尺寸不变。\n"
        "- 招标书 / KYC：保留模板章节、表格、合并单元格与编号；方括号占位符 0；"
        "生成对应填充说明 .md；无依据的内容写“待补充”。\n"
        "- 年报摘要：每份不超过 2 页；至少 1 张三年趋势表；至少 6 处页码引用；包含结论与风险段落。\n\n"
        "## 执行预算（避免重复检索）\n\n"
        "- 每份 PDF 只做一次指标检索（metrics，必要时再用一次 search 复核），把页码和关键数字写入 "
        "`.agent/work/evidence.json`；后续写 fill.json、填写说明和修复都读这个文件，不重复整本读取 PDF。\n"
        "- 证据足够后先 fill-template 出第一版，再按验收失败项补；不要等所有章节都查完才写文件。\n"
        "- 模板任务最多 1 个研究子代理；子代理只返回 evidence.json，不各自重复读年报。\n"
        "- 模板任务建议不超过 80 次工具调用；接近预算时停止扩展，用现有证据完成交付，"
        "缺失内容写“待补充（原因）”，再做一次最终验收。\n"
        "- 先一次性生成覆盖全部占位符的 fill.json，再 fill-template；不要 fill_plan_v1/v2... 反复试，"
        "也不要把输出当模板反复 fill。\n"
        "- 连续两轮验收失败项没有减少，或修改只会动措辞/版式时，停止改稿并交付当前版本，"
        "由平台验收给出剩余修复项。"
    )
