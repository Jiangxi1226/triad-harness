"""办公 QA MCP 服务：结构校验与清洗结果核对。"""

import json
import sys
from pathlib import Path

from fastmcp import FastMCP

import office_tools as OT
import ports

mcp = FastMCP("office-qa")


@mcp.tool
def profile_xlsx(path: str) -> dict:
    """检查 xlsx 的 sheet、行数、图表数与公式数。"""
    return OT.profile_xlsx(path)


@mcp.tool
def profile_docx(path: str) -> dict:
    """检查 docx 的段落、标题与表格数量。"""
    return OT.profile_docx(path)


@mcp.tool
def profile_pptx(path: str) -> dict:
    """检查 pptx 的页数、图表数与备注覆盖。"""
    return OT.profile_pptx(path)


@mcp.tool
def verify_cleaning(before: str, after: str) -> dict:
    """核对清洗前后：原始 sheet 是否未变、空值/重复/日期/图表。"""
    return OT.verify_cleaning(before, after)


@mcp.tool
def verify_docx(output: str, template: str = "", min_content_ratio: float = 0.7,
                max_blanks: int = 4, max_blank_cells: int = -1,
                max_placeholders: int = 0, require_notes: bool = False,
                notes_keyword: str = "", require_pending: bool = False) -> dict:
    """验收 docx：模板表保留率、标题覆盖、标签空白、方括号占位符与填充说明。"""
    return OT.verify_docx(
        template=template, output=output, min_content_ratio=min_content_ratio,
        max_blanks=max_blanks, max_blank_cells=max_blank_cells,
        max_placeholders=max_placeholders, require_notes=require_notes,
        notes_keyword=notes_keyword, require_pending=require_pending,
    )


@mcp.tool
def verify_pptx(output: str, template: str = "", min_slides: int = 1,
                min_chart_pages: int = 0, max_notes_cjk: int = 50,
                max_blank_placeholders: int = 0, max_new_fonts: int = 0) -> dict:
    """验收 pptx：页数、图表页、备注、空白占位符、字体与母版结构。"""
    return OT.verify_pptx(
        template=template, output=output, min_slides=min_slides,
        min_chart_pages=min_chart_pages, max_notes_cjk=max_notes_cjk,
        max_blank_placeholders=max_blank_placeholders, max_new_fonts=max_new_fonts,
    )


@mcp.tool
def verify_budget(xlsx_path: str, docx_path: str) -> dict:
    """核对预算分析产物结构与图表。"""
    return OT.verify_budget(xlsx_path, docx_path)


@mcp.tool
def acceptance_check(workspace: str, profile: str = "") -> dict:
    """平台统一验收：检查工作区内的办公交付物，返回 ok/failures/checks/items。

    workspace 传任务给出的工作区绝对路径；profile 可留空，按工作区内容自动选择
    质量档案（审计底稿 / 普通 Word 模板），阈值来自 config/quality_profiles.json。
    交付前调用；ok=false 时只修 failures 中列出的问题，已通过项不要重做。
    """
    root = Path(__file__).resolve().parents[1]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    from apps.worker import acceptance as AC

    name = profile or AC.quality.profile_for_workspace(workspace)
    return AC.check_workspace(Path(workspace), profile=name, use_target=True)


@mcp.tool
def verify_folder(folder: str, baseline_path: str) -> dict:
    """核对文件整理结果：整理前的每个文件都还在（按内容哈希比对），并报告缺失与新增数量。

    baseline_path 是整理前的哈希基线，固定为工作区下的 .agent/folder_baseline.json。
    """
    before = json.loads(Path(baseline_path).read_text(encoding="utf-8"))
    return OT.verify_folder(before, folder)


if __name__ == "__main__":
    mcp.run(transport="http", host="127.0.0.1", port=ports.OFFICE_MCP, show_banner=False)
