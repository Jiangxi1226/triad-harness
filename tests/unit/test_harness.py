"""代码工作流 Harness 单元测试：全部在临时工作区内完成，不需要外部服务。"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from agentplatform.harness import HarnessError, HarnessWorkspace, detect_test_command
from agentplatform.context import external_instructions, external_skills, merge_skills


def test_status_checkpoint_diff_restore(tmp_path: Path) -> None:
    ws = tmp_path / "workspace"
    ws.mkdir()
    (ws / "a.txt").write_text("hello\n", encoding="utf-8")

    harness = HarnessWorkspace(ws)
    status = harness.status()
    assert status["head"] is None
    assert status["dirty"] is True
    assert any(item["path"] == "a.txt" for item in status["changes"])

    first = harness.checkpoint("first")
    assert first["commit"] and first["short"]
    assert first["file_count"] == 1

    (ws / "a.txt").write_text("changed\n", encoding="utf-8")
    diff = harness.diff()
    assert "-hello" in diff["patch"]
    assert "+changed" in diff["patch"]

    restored = harness.restore(first["commit"], save_current=False)
    assert restored["commit"] == first["commit"]
    assert (ws / "a.txt").read_text(encoding="utf-8") == "hello\n"


def test_edit_file_multiple_and_path_escape(tmp_path: Path) -> None:
    ws = tmp_path / "workspace"
    ws.mkdir()
    (ws / "b.txt").write_text("x x x\n", encoding="utf-8")
    harness = HarnessWorkspace(ws)

    with pytest.raises(HarnessError):
        harness.edit_file("b.txt", "x", "y")

    result = harness.edit_file("b.txt", "x", "y", replace_all=True)
    assert result["replacements"] == 3
    assert (ws / "b.txt").read_text(encoding="utf-8") == "y y y\n"

    with pytest.raises(HarnessError):
        harness.edit_file("../outside.txt", "a", "b")


def test_edit_file_preserves_gbk_encoding(tmp_path: Path) -> None:
    ws = tmp_path / "workspace"
    ws.mkdir()
    (ws / "gbk.txt").write_bytes("旧内容\n".encode("gbk"))
    harness = HarnessWorkspace(ws)

    result = harness.edit_file("gbk.txt", "旧", "新")
    assert result["encoding"] in ("gbk", "gb18030")
    assert (ws / "gbk.txt").read_bytes() == "新内容\n".encode("gbk")


def test_apply_patch_and_reject_escape(tmp_path: Path) -> None:
    ws = tmp_path / "workspace"
    ws.mkdir()
    harness = HarnessWorkspace(ws)

    patch = (
        "diff --git a/c.txt b/c.txt\n"
        "new file mode 100644\n"
        "--- /dev/null\n"
        "+++ b/c.txt\n"
        "@@ -0,0 +1,2 @@\n"
        "+one\n"
        "+two\n"
    )
    result = harness.apply_patch(patch)
    assert result["files"] == ["c.txt"]
    assert (ws / "c.txt").read_text(encoding="utf-8") == "one\ntwo\n"

    malicious = (
        "diff --git a/../outside.txt b/../outside.txt\n"
        "--- a/../outside.txt\n"
        "+++ b/../outside.txt\n"
        "@@ -0,0 +1 @@\n"
        "+bad\n"
    )
    with pytest.raises(HarnessError):
        harness.apply_patch(malicious)


def test_checkpoints_and_clean_restore(tmp_path: Path) -> None:
    ws = tmp_path / "workspace"
    ws.mkdir()
    (ws / "a.txt").write_text("one\n", encoding="utf-8")
    harness = HarnessWorkspace(ws)
    first = harness.checkpoint("first")

    (ws / "a.txt").write_text("two\n", encoding="utf-8")
    second = harness.checkpoint("second")
    items = harness.checkpoints()
    assert [item["message"] for item in items[:2]] == ["second", "first"]

    (ws / "untracked.txt").write_text("temp\n", encoding="utf-8")
    restored = harness.restore(first["commit"], clean=True, save_current=False)
    assert restored["commit"] == first["commit"]
    assert not (ws / "untracked.txt").exists()
    assert (ws / "a.txt").read_text(encoding="utf-8") == "one\n"
    assert restored["previous"] == second["short"]


def test_detect_test_command(tmp_path: Path) -> None:
    ws = tmp_path / "project"
    (ws / "tests").mkdir(parents=True)
    (ws / "tests" / "test_sample.py").write_text("def test_ok():\n    assert True\n", encoding="utf-8")

    detected = detect_test_command(ws)
    assert detected is not None
    assert detected["kind"] == "pytest"
    assert detected["command"][1:3] == ["-m", "pytest"]


def test_run_tests_custom_command(tmp_path: Path) -> None:
    ws = tmp_path / "workspace"
    ws.mkdir()
    harness = HarnessWorkspace(ws)
    result = harness.run_tests(f'"{sys.executable}" -c "print(42)"', timeout=30)
    assert result["exit_code"] == 0
    assert "42" in result["output"]


def test_run_tests_blocks_destructive_command(tmp_path: Path) -> None:
    ws = tmp_path / "workspace"
    ws.mkdir()
    harness = HarnessWorkspace(ws)
    with pytest.raises(HarnessError):
        harness.run_tests("git reset --hard", timeout=10)


def test_external_skills_and_instructions(tmp_path: Path) -> None:
    ws = tmp_path / "workspace"
    skill = ws / ".claude" / "skills" / "demo"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text(
        "---\nname: demo\ndescription: 演示技能\n---\n\n步骤：先读文件。\n", encoding="utf-8"
    )
    (ws / "CLAUDE.md").write_text("遵守团队约定。\n", encoding="utf-8")

    skills = external_skills(ws)
    assert [item["name"] for item in skills] == ["demo"]
    assert skills[0]["source"] == ".claude/skills"
    assert "遵守团队约定" in external_instructions(ws)
    merged = merge_skills([{"name": "a", "description": "old"}], [{"name": "a", "description": "new"}], skills)
    assert {item["name"]: item["description"] for item in merged}["a"] == "new"


def test_codex_patch_add_update_delete_move(tmp_path: Path) -> None:
    ws = tmp_path / "workspace"
    ws.mkdir()
    (ws / "a.txt").write_text("hello\nworld\n", encoding="utf-8")
    harness = HarnessWorkspace(ws)

    patch = """*** Begin Patch
*** Update File: a.txt
@@
 hello
-world
+there
*** Add File: nested/b.txt
+new file
*** End Patch
"""
    result = harness.apply_patch(patch)
    assert result["format"] == "codex"
    assert result["files"] == ["a.txt", "nested/b.txt"]
    assert (ws / "a.txt").read_text(encoding="utf-8") == "hello\nthere\n"
    assert (ws / "nested" / "b.txt").read_text(encoding="utf-8") == "new file\n"

    moved = harness.apply_patch("*** Begin Patch\n*** Update File: nested/b.txt\n*** Move to: moved.txt\n*** End Patch\n")
    assert moved["files"] == ["moved.txt"]
    assert not (ws / "nested" / "b.txt").exists()
    assert (ws / "moved.txt").exists()

    harness.apply_patch("*** Begin Patch\n*** Delete File: moved.txt\n*** End Patch\n")
    assert not (ws / "moved.txt").exists()


def test_codex_patch_preserves_crlf(tmp_path: Path) -> None:
    ws = tmp_path / "workspace"
    ws.mkdir()
    (ws / "crlf.txt").write_bytes(b"one\r\ntwo\r\n")
    harness = HarnessWorkspace(ws)
    harness.apply_patch("*** Begin Patch\n*** Update File: crlf.txt\n@@\n one\n-two\n+three\n*** End Patch\n")
    assert (ws / "crlf.txt").read_bytes() == b"one\r\nthree\r\n"


def test_plan_roundtrip_and_validation(tmp_path: Path) -> None:
    ws = tmp_path / "workspace"
    ws.mkdir()
    harness = HarnessWorkspace(ws)
    assert harness.read_plan()["steps"] == []

    saved = harness.update_plan([{"step": "读代码", "status": "completed"},
                                 {"step": "改代码", "status": "in_progress"}])
    assert [item["status"] for item in saved["steps"]] == ["completed", "in_progress"]
    assert harness.read_plan()["steps"] == saved["steps"]

    with pytest.raises(HarnessError):
        harness.update_plan([{"step": "a", "status": "in_progress"}, {"step": "b", "status": "in_progress"}])
    with pytest.raises(HarnessError):
        harness.update_plan([{"step": "a", "status": "unknown"}])
    with pytest.raises(HarnessError):
        harness.update_plan([])


def test_wrap_command_modes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import agentplatform.process_sandbox as ps

    ws = tmp_path / "workspace"
    (ws / ".git").mkdir(parents=True)
    (ws / ".agent").mkdir()
    monkeypatch.setattr(ps.shutil, "which", lambda name: "/usr/bin/bwrap" if name == "bwrap" else None)

    assert ps.wrap_command(["echo", "hi"], workspace=ws, mode="danger-full-access") == ["echo", "hi"]

    ro = ps.wrap_command(["echo", "hi"], workspace=ws, mode="read-only")
    assert ro[0] == "/usr/bin/bwrap" and "--unshare-net" in ro
    assert "--bind" not in ro

    rw = ps.wrap_command(["echo", "hi"], workspace=ws, mode="workspace-write", network_access=True)
    assert "--unshare-net" not in rw
    assert ["--bind", str(ws.resolve()), str(ws.resolve())] == rw[rw.index("--bind"):rw.index("--bind") + 3]
    assert rw.count("--ro-bind") >= 2  # .git 与 .agent 重新只读
    assert rw[-5:] == ["--chdir", str(ws.resolve()), "--", "echo", "hi"]


def test_build_sandbox_requires_bwrap_for_workspace_write(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import apps.worker.sandbox as sb
    from agentplatform.config import Settings

    monkeypatch.setattr(sb, "sandbox_available", lambda: False)
    settings = Settings(sandbox_backend="local", sandbox_mode="workspace-write")
    with pytest.raises(sb.SandboxError):
        sb.build_sandbox(settings, tmp_path, "sb-test", sandbox_mode="workspace-write")


def test_approval_policy_rules() -> None:
    from apps.worker.adapters import _interrupt_on, needs_approval

    class _Session:
        def __init__(self, policy: str) -> None:
            self.meta = {"approval_policy": policy, "harness": True}

    untrusted = _Session("untrusted")
    assert needs_approval(untrusted, False) is True
    rules = _interrupt_on(untrusted)
    assert rules["execute"] and rules["delete"] and rules["harness_apply_patch"]

    on_request = _Session("on-request")
    assert needs_approval(on_request, False) is False
    assert needs_approval(on_request, True) is True
    assert "execute" not in _interrupt_on(on_request)
    assert _interrupt_on(on_request)["harness_run_tests"] is True

    never = _Session("never")
    assert needs_approval(never, True) is False
    assert _interrupt_on(never) == {}


def test_cli_exec_parser_flags() -> None:
    from tools.harness import build_parser

    args = build_parser().parse_args([
        "exec", "任务", "--last", "--sandbox", "workspace-write", "--approval-policy", "never",
        "-o", "out.txt", "--output-schema", "schema.json", "--no-network",
        "--add-dir", "/tmp/lib", "--image", "a.png", "--search", "--out-dir", "out",
    ])
    assert args.last is True
    assert args.out_dir == "out"
    assert args.sandbox == "workspace-write"
    assert args.approval_policy == "never"
    assert args.output_last_message == "out.txt"
    assert args.output_schema == "schema.json"
    assert args.no_network is True
    assert args.add_dirs == ["/tmp/lib"]
    assert args.image == ["a.png"]
    assert args.search is True


def test_prepare_images(tmp_path: Path) -> None:
    from apps.worker.executor import prepare_images

    ws = tmp_path / "workspace"
    (ws / "inbox").mkdir(parents=True)
    (ws / "inbox" / "photo.PNG").write_bytes(b"image-bytes")
    result = prepare_images(["photo.PNG", "missing.png"], ws)
    assert result == [".agent/images/image-1.png"]
    assert (ws / ".agent" / "images" / "image-1.png").read_bytes() == b"image-bytes"


def test_export_outputs_includes_inbox(tmp_path: Path) -> None:
    from apps.worker.executor import export_outputs

    ws = tmp_path / "workspace"
    (ws / "inbox").mkdir(parents=True)
    (ws / "inbox" / "input.pdf").write_bytes(b"input")
    (ws / "结果" ).mkdir()
    (ws / "结果" / "报告.docx").write_bytes(b"doc")
    out = tmp_path / "out"
    entries = [{"name": "inbox/input.pdf"}, {"name": "结果/报告.docx"}, {"name": "../escape.txt"}]
    assert export_outputs(ws, entries, str(out)) == 2
    assert (out / "结果" / "报告.docx").read_bytes() == b"doc"
    assert (out / "inbox" / "input.pdf").read_bytes() == b"input"
    assert not (tmp_path / "escape.txt").exists()


def test_office_docs_scenario_present() -> None:
    from agentplatform.contracts import SCENARIOS

    assert "office_docs" in SCENARIOS
    assert "office" in SCENARIOS["office_docs"]["flows"]


def test_web_ssrf_guard() -> None:
    import sys as _sys

    arena = Path(__file__).resolve().parents[2] / "agent-arena"
    if str(arena) not in _sys.path:
        _sys.path.insert(0, str(arena))
    import web_mcp

    assert web_mcp._validate_url("http://127.0.0.1:8000") is not None
    assert web_mcp._validate_url("http://localhost/") is not None
    assert web_mcp._validate_url("http://[::1]/") is not None
    assert web_mcp._validate_url("ftp://example.com") is not None
    assert "world" in web_mcp._html_to_text("<p>Hello <b>world</b></p>")


def test_web_query_cleanup() -> None:
    import sys as _sys

    arena = Path(__file__).resolve().parents[2] / "agent-arena"
    if str(arena) not in _sys.path:
        _sys.path.insert(0, str(arena))
    import web_mcp

    cleaned = web_mcp._clean_query('site:cninfo.com.cn OR "招商证券" (2025年报)')
    assert "site:" not in cleaned
    assert " OR " not in f" {cleaned} "
    assert '"' not in cleaned
    assert "招商证券" in cleaned and "2025年报" in cleaned
    assert web_mcp._clean_query("   ") == ""
