"""OpenHands Skills 探针：本地注册 SKILL.md 并验证加载与触发匹配。"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from eco.common import OUT, write  # noqa: E402

KEY = "skills_marketplace"
SKILL_MD = """---
name: arena-demo
description: Arena 生态探针技能；当任务提到 arena demo 时加载。
---

# Arena Demo Skill

这是用于验证 OpenHands Skills 加载链路的本地技能。
"""


def main() -> int:
    from openhands.sdk.skills.skill import Skill, load_project_skills, load_skills_from_dir

    ws = OUT / "skills_ws"
    skill_dir = ws / ".openhands" / "skills" / "arena-demo"
    skill_dir.mkdir(parents=True, exist_ok=True)
    (skill_dir / "SKILL.md").write_text(SKILL_MD, encoding="utf-8")

    project = load_project_skills(ws)
    names = [skill.name for skill in project]
    loaded = next((skill for skill in project if skill.name == "arena-demo"), None)

    direct = Skill.load(skill_dir / "SKILL.md")
    trigger = direct.match_trigger("请使用 arena demo 技能做一次自检") if hasattr(direct, "match_trigger") else None
    dir_loaded = load_skills_from_dir(skill_dir.parent)

    ok = loaded is not None and direct.name == "arena-demo" and bool(trigger or dir_loaded)
    write(
        KEY,
        "pass" if ok else "partial",
        workspace=str(ws),
        project_skills=names,
        direct_name=direct.name,
        trigger=trigger,
        dir_count=len(dir_loaded),
        content_preview=(direct.content or "")[:200],
    )
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
