"""技能 SkillHub 与 MCP 协同的纯函数与运行时约束测试。"""

from __future__ import annotations

from pathlib import Path

from agentplatform import skill_mcp
from agentplatform.context import normalize_context, prompt_section, write_context
from agentplatform.hook_bridge import _skill_mcp_decision

SERVERS = {
    "office": {
        "id": "office", "name": "办公套件", "type": "gateway", "available": True,
        "tools": ["read_sheet", "build_docx", "send_email"],
    },
    "finance": {
        "id": "finance", "name": "财务", "type": "gateway", "available": False,
        "tools": [],
    },
    "filesystem": {
        "id": "filesystem", "name": "文件系统", "type": "custom", "available": True,
        "tools": ["read_file", "write_file"],
    },
}


def test_normalize_mcp_bindings_accepts_list_and_csv() -> None:
    assert skill_mcp.normalize_mcp_bindings("office, corp,,office") == ["office", "corp"]
    assert skill_mcp.normalize_mcp_bindings(["filesystem", "bad name", "office"]) == ["filesystem", "office"]
    assert skill_mcp.normalize_mcp_bindings(None) == []
    assert skill_mcp.normalize_mcp_bindings("x" * 80) == []


def test_build_plan_scopes_gateway_tools_and_unions_skills() -> None:
    skills = [
        {"name": "sheet-reader", "enabled": True, "mcp_servers": ["office"], "allowed_tools": ["office.read_sheet"]},
        {"name": "doc-builder", "enabled": True, "mcp_servers": ["office"], "allowed_tools": ["mcp__office__build_docx", "terminal"]},
        {"name": "disabled-skill", "enabled": False, "mcp_servers": ["filesystem"], "allowed_tools": ["read_file"]},
        {"name": "file-helper", "enabled": True, "mcp_servers": ["filesystem"], "allowed_tools": []},
        {"name": "ghost-skill", "enabled": True, "mcp_servers": ["ghost"]},
    ]

    plan = skill_mcp.build_skill_mcp_plan(skills, SERVERS)

    assert plan["gateway_groups"] == ["office"]
    assert plan["custom_servers"] == ["filesystem"]
    assert plan["missing"] == ["ghost"]
    office = plan["bindings"]["office"]
    assert office["skills"] == ["sheet-reader", "doc-builder"]
    assert office["tools"] == ["read_sheet", "build_docx"]
    assert office["status"] == "ok"
    # 未声明 allowed_tools 时服务工具不收窄
    assert plan["bindings"]["filesystem"]["tools"] is None
    assert plan["bindings"]["filesystem"]["skills"] == ["file-helper"]


def test_build_plan_marks_unavailable_server() -> None:
    plan = skill_mcp.build_skill_mcp_plan(
        [{"name": "finance-report", "enabled": True, "mcp_servers": ["finance"], "allowed_tools": ["finance.export"]}],
        SERVERS,
    )
    assert plan["gateway_groups"] == []
    assert plan["unavailable"] == ["finance"]
    assert plan["bindings"]["finance"]["available"] is False
    assert plan["bindings"]["finance"]["status"] == "unavailable"


def test_build_plan_ignores_foreign_qualified_tools() -> None:
    plan = skill_mcp.build_skill_mcp_plan(
        [{"name": "mixed", "enabled": True, "mcp_servers": ["office"], "allowed_tools": ["filesystem.read_file", "office.send_email"]}],
        SERVERS,
    )
    assert plan["bindings"]["office"]["tools"] == ["send_email"]


def test_tool_matches_skill_and_prompt_section() -> None:
    skill = {"name": "doc-builder", "allowed_tools": ["office.build_docx"]}
    assert skill_mcp.tool_matches_skill(skill, "office.build_docx", "office", ["build_docx"])
    assert not skill_mcp.tool_matches_skill(skill, "office.send_email", "office", ["send_email"])
    assert not skill_mcp.tool_matches_skill({"name": "x", "allowed_tools": []}, "office.build_docx", "office", ["build_docx"])

    plan = skill_mcp.build_skill_mcp_plan(
        [{"name": "sheet-reader", "enabled": True, "mcp_servers": ["office"], "allowed_tools": ["office.read_sheet"]}],
        SERVERS,
    )
    text = skill_mcp.prompt_section(plan)
    assert "sheet-reader" in text and "office" in text and "read_sheet" in text


def test_context_preserves_mcp_binding_and_writes_frontmatter(tmp_path: Path) -> None:
    context = normalize_context(
        {
            "skills": [{
                "name": "report-writer", "description": "写周报", "content": "# 步骤",
                "mcp_servers": ["office", " filesystem "], "allowed_tools": ["office.build_docx"],
            }]
        },
        current={},
    )
    skill = context["skills"][0]
    assert skill["mcp_servers"] == ["office", "filesystem"]
    assert skill["allowed_tools"] == ["office.build_docx"]
    assert "关联 MCP：office, filesystem" in prompt_section(context)

    write_context(tmp_path, context)
    manifest = (tmp_path / ".agent" / "skills" / "report-writer" / "SKILL.md").read_text(encoding="utf-8")
    assert "mcp_servers: office, filesystem" in manifest
    assert "allowed_tools: office.build_docx" in manifest


def test_hook_blocks_tool_outside_skill_scope() -> None:
    ctx = {
        "skill_mcp": {
            "bindings": {
                "office": {"id": "office", "tools": ["read_sheet"], "available": True},
                "filesystem": {"id": "filesystem", "tools": None, "available": True},
            }
        }
    }
    assert _skill_mcp_decision("office.read_sheet", ctx) is None
    denied = _skill_mcp_decision("office.send_email", ctx)
    assert denied and denied["decision"] == "deny"
    assert "不在已启用技能绑定的允许范围内" in denied["reason"]
    # 未收窄服务与非 MCP 工具直接放行
    assert _skill_mcp_decision("filesystem.write_file", ctx) is None
    assert _skill_mcp_decision("terminal", ctx) is None
    assert _skill_mcp_decision("office.read_sheet", {}) is None
