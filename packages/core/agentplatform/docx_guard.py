"""模板填充任务的 docx 写入守卫。

只拦截「用 python-docx 新建/重建/另存 docx」这一条路径；模板填充必须走
`.agent/skills/docx-report/word_tool.py fill-template`。读取与校验不拦截。
守卫本身不修改文件，也不依赖模板内容。
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

BLOCK_MESSAGE = (
    "【工具守卫】模板填充任务只允许用 `.agent/skills/docx-report/word_tool.py fill-template "
    "<模板> <输出> <fill.json>` 原地填充 docx；成稿后补页码/修正文用 "
    "`word_tool.py replace-text <docx> <replace.json>`。禁止用 python-docx、zipfile/XML、build "
    "或自定义脚本新建、重建或另存 .docx；不要对输出反复 fill-template，也不要把输出当模板。"
    "读取模板请用 inspect/extract，校验请用 validate 或 office_verify_docx。"
)

_WORD_TOOL_FILL = re.compile(r"word_tool\.py[\"']?\s+[\"']?fill-template\b", re.IGNORECASE)
_WORD_TOOL_EDIT = re.compile(r"word_tool\.py[\"']?\s+[\"']?replace-text\b", re.IGNORECASE)
_WORD_TOOL_READ = re.compile(r"word_tool\.py[\"']?\s+[\"']?(?:inspect|extract|validate)\b", re.IGNORECASE)
_PDF_TO_DOCX = re.compile(r"pdf_tool\.py[\"']?\s+[\"']?to-docx\b", re.IGNORECASE)
_PYDOCX = re.compile(r"(?:from\s+docx\b|import\s+docx\b|docx\.Document|python-docx)", re.IGNORECASE)
_DOCUMENT_CTOR = re.compile(r"(?:docx\.)?Document\s*\(", re.IGNORECASE)
_SAVE = re.compile(r"\.save\s*\(", re.IGNORECASE)
_DOCX_PATH = re.compile(r"\.docx?\b", re.IGNORECASE)
_PY_SCRIPT = re.compile(r"([\w./\\:-]+\.py)\b")
# 除 python-docx 外，OH 实测还会用 zipfile/XML 重建 docx，这里一并拦截写路径。
_ZIP_WRITE = re.compile(r"ZipFile\s*\([^)]*[\"'][wa][\"']", re.IGNORECASE)
_ZIP_WRITESTR = re.compile(r"\.writestr\s*\(", re.IGNORECASE)
_COPY_DOCX = re.compile(r"(?:shutil\.)?(?:copy2?|copyfile)\s*\([^)]*\.docx", re.IGNORECASE)
_WRITE_TOOLS = {
    "write_file", "edit_file", "create", "write", "edit",
    "str_replace", "insert", "append", "apply_patch",
}


def _script_text(path_text: str, workspace: Path | None) -> str:
    """把命令里引用的 .py 脚本读出来参与检查；读不到就跳过。"""
    candidates = [Path(path_text)]
    if workspace is not None and not Path(path_text).is_absolute():
        candidates.append(workspace / path_text)
    for candidate in candidates:
        try:
            if candidate.is_file() and candidate.suffix.lower() == ".py":
                return candidate.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
    return ""


def docx_write_violation(command: str, workspace: Path | str | None = None) -> str | None:
    """检查 shell 命令是否会用 python-docx 写 docx；返回拒绝原因，None 表示允许。"""
    text = str(command or "")
    if not text.strip():
        return None
    if _WORD_TOOL_FILL.search(text) or _WORD_TOOL_EDIT.search(text) or _WORD_TOOL_READ.search(text):
        return None
    if _PDF_TO_DOCX.search(text):
        return BLOCK_MESSAGE
    root = Path(workspace) if workspace else None
    script_text = "\n".join(
        filter(None, (_script_text(match.group(1), root) for match in _PY_SCRIPT.finditer(text)))
    )
    combined = text + "\n" + script_text
    has_docx = bool(_DOCX_PATH.search(combined))
    has_pydocx = bool(_PYDOCX.search(combined) or _DOCUMENT_CTOR.search(combined))
    has_save = bool(_SAVE.search(combined))
    if has_pydocx and has_save and has_docx:
        return BLOCK_MESSAGE
    if has_docx and (_ZIP_WRITE.search(combined) or _ZIP_WRITESTR.search(combined)
                     or _COPY_DOCX.search(combined)):
        return BLOCK_MESSAGE
    return None


def docx_file_violation(tool_name: str, args: dict[str, Any] | None) -> str | None:
    """检查文件类工具是否在写 docx；返回拒绝原因，None 表示允许。"""
    args = args or {}
    name = str(tool_name or "").lower()
    command = str(args.get("command") or "").lower()
    if name == "file_editor" and command in ("view", "view_range"):
        return None
    if name not in _WRITE_TOOLS and name != "file_editor":
        return None
    path = str(args.get("path") or args.get("file_path") or "")
    if re.search(r"\.docx?$", path, re.IGNORECASE):
        return BLOCK_MESSAGE
    return None
