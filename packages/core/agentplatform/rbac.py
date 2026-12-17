"""角色权限：内置角色到（资源, 动作）的正则表，按成员关系里的角色直接查表。

资源级授权靠成员关系上的 workspace_id：限定到单个工作区的成员关系，只在资源属于该工作区时参与判断。
"""

from __future__ import annotations

import re
from typing import Any

ANY_OBJ = ".*"
ANY_ACT = r"^.*$"

ROLE_POLICIES: dict[str, list[tuple[str, str]]] = {
    "admin": [(ANY_OBJ, ANY_ACT)],
    "approver": [
        (r"^(sessions|runs|events|artifacts|approvals|files|catalog|workspaces)$", r"^(read|list|create|cancel|decide|download|upload)$"),
        (r"^harness$", r"^(read|write)$"),
        (r"^sessions$", r"^(update|delete)$"),
        (r"^(usage|audit)$", r"^(read|list)$"),
        (r"^automations$", r"^(read|create|update|delete|run)$"),
        (r"^models$", r"^read$"),
        (r"^blueprint$", r"^(read|write)$"),
    ],
    "member": [
        (r"^(sessions|runs|events|artifacts|files|catalog|workspaces)$", r"^(read|list|create|cancel|download|upload)$"),
        (r"^harness$", r"^(read|write)$"),
        (r"^sessions$", r"^(update|delete)$"),
        (r"^automations$", r"^(read|create|run|update|delete)$"),
        (r"^models$", r"^read$"),
        (r"^blueprint$", r"^read$"),
    ],
    "viewer": [
        (r"^(sessions|runs|events|artifacts|catalog|workspaces)$", r"^(read|list|download)$"),
        (r"^harness$", r"^read$"),
        (r"^automations$", r"^read$"),
        (r"^models$", r"^read$"),
        (r"^blueprint$", r"^read$"),
    ],
}
"""member 对自动化的修改与删除只限自己创建的（接口里再按创建人判断）。"""

_COMPILED = {role: [(re.compile(obj), re.compile(act)) for obj, act in rules] for role, rules in ROLE_POLICIES.items()}


def permitted(memberships: list[dict[str, Any]], obj: str, act: str, workspace_id: str | None = None) -> bool:
    for membership in memberships:
        scope = membership.get("workspace_id")
        if scope and (workspace_id is None or str(scope) != str(workspace_id)):
            continue
        for obj_pattern, act_pattern in _COMPILED.get(str(membership.get("role")), ()):
            if obj_pattern.match(obj) and act_pattern.match(act):
                return True
    return False
