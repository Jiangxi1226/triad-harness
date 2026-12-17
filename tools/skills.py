"""技能互操作：列出/导出/导入 Claude Code、Codex、Trae、dsh 兼容的 SKILL.md。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
for extra in (ROOT, ROOT / "packages" / "core"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

from agentplatform.context import _skill_from_folder, builtin_skills, external_skills  # noqa: E402


def _write_skill(target: Path, skill: dict[str, Any]) -> None:
    folder = target / skill["name"]
    folder.mkdir(parents=True, exist_ok=True)
    description = str(skill.get("description") or skill["name"]).replace("\n", " ")
    (folder / "SKILL.md").write_text(
        f"---\nname: {skill['name']}\ndescription: {description}\n---\n\n{skill['content']}\n", encoding="utf-8"
    )
    for filename, content in (skill.get("files") or {}).items():
        (folder / Path(filename).name).write_text(content, encoding="utf-8")


def _skills_in(source: Path) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    if not source.is_dir():
        return result
    for folder in sorted(source.iterdir()):
        skill = _skill_from_folder(folder, source=str(source))
        if skill is not None:
            result.append(skill)
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="skills", description="技能互操作")
    parser.add_argument("--workspace", default=".")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list", help="列出内置与工作区外部技能")
    export = sub.add_parser("export", help="把内置技能导出到 Claude Code / Codex 等目录")
    export.add_argument("--target", default=".claude/skills")
    import_cmd = sub.add_parser("import", help="把外部技能复制到平台 .agent/skills")
    import_cmd.add_argument("--source", default=".claude/skills")
    args = parser.parse_args(argv)

    workspace = Path(args.workspace).resolve()
    if args.command == "list":
        items = [
            *({"name": skill["name"], "description": skill["description"], "source": "builtin"} for skill in builtin_skills()),
            *({"name": skill["name"], "description": skill["description"], "source": skill.get("source", "external")}
              for skill in external_skills(workspace)),
        ]
        print(json.dumps({"skills": items}, ensure_ascii=False, indent=2))
        return 0

    if args.command == "export":
        target = Path(args.target)
        if not target.is_absolute():
            target = workspace / target
        skills = builtin_skills()
        for skill in skills:
            _write_skill(target, skill)
        print(json.dumps({"target": str(target), "exported": [skill["name"] for skill in skills]}, ensure_ascii=False, indent=2))
        return 0

    source = Path(args.source)
    if not source.is_absolute():
        source = workspace / source
    skills = _skills_in(source)
    target = workspace / ".agent" / "skills"
    for skill in skills:
        _write_skill(target, skill)
    print(json.dumps({"source": str(source), "target": str(target),
                      "imported": [skill["name"] for skill in skills]}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
