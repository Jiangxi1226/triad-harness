"""办公 QA MCP 服务：结构校验与清洗结果核对。"""

import json
import sys
from pathlib import Path

from fastmcp import FastMCP

ARENA_ROOT = Path(__file__).resolve().parent
PLATFORM_ROOT = ARENA_ROOT.parent
for extra in (ARENA_ROOT, PLATFORM_ROOT, PLATFORM_ROOT / "packages" / "core"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

import office_tools as OT
import ports
from agentplatform.path_safety import resolve_workspace_path

mcp = FastMCP("office-qa")


def _p(value: str) -> str:
    """把入参路径限制在当前工作区/允许根目录内，阻止越权读取宿主机文件与凭据。"""
    return str(resolve_workspace_path(value))


@mcp.tool
def profile_xlsx(path: str) -> dict:
    """检查 xlsx 的 sheet、行数、图表数与公式数。"""
    return OT.profile_xlsx(_p(path))


@mcp.tool
def profile_docx(path: str) -> dict:
    """检查 docx 的段落、标题与表格数量。"""
    return OT.profile_docx(_p(path))


@mcp.tool
def profile_pptx(path: str) -> dict:
    """检查 pptx 的页数、图表数与备注覆盖。"""
    return OT.profile_pptx(_p(path))


@mcp.tool
def describe_document(path: str) -> dict:
    """按魔数识别文件真实类型（docx/xlsx/pptx/pdf/图片/CSV/旧版或加密格式等）与处理建议。

    不信任扩展名；变种文件（改后缀的 ppt/pdf、扫描件、旧版 xls/doc/ppt）据此选择正确工具。
    """
    return OT.describe_document(_p(path))


@mcp.tool
def read_sheet(path: str, sheet: str = "", max_rows: int = 200, max_cols: int = 60,
               include_hidden: bool = True, include_comments: bool = True) -> dict:
    """读取表格数据：支持 xlsx/xlsm 与 CSV/TSV（自动编码/分隔符），报告隐藏工作表、公式与单元格批注。"""
    return OT.read_sheet(_p(path), sheet=sheet, max_rows=max_rows, max_cols=max_cols,
                         include_hidden=include_hidden, include_comments=include_comments)


@mcp.tool
def extract_docx(path: str, include_headers: bool = True, include_comments: bool = True,
                 include_tables: bool = True, include_textboxes: bool = True,
                 max_chars: int = 20000) -> dict:
    """抽取 Word 正文、表格、页眉页脚、批注与文本框，用于填充/审计前的数据提取。"""
    return OT.extract_docx(_p(path), include_headers=include_headers, include_comments=include_comments,
                           include_tables=include_tables, include_textboxes=include_textboxes,
                           max_chars=max_chars)


@mcp.tool
def extract_pptx(path: str, include_notes: bool = True, include_tables: bool = True,
                 max_chars: int = 20000) -> dict:
    """抽取 PPT 每页正文、表格、图表系列与备注页内容。"""
    return OT.extract_pptx(_p(path), include_notes=include_notes, include_tables=include_tables,
                           max_chars=max_chars)


@mcp.tool
def extract_pdf(path: str, max_pages: int = 30, max_chars: int = 20000) -> dict:
    """抽取 PDF 每页文本与图片数量；扫描件会标记 scanned=true 并提示改用 OCR。"""
    return OT.extract_pdf(_p(path), max_pages=max_pages, max_chars=max_chars)


@mcp.tool
def verify_cleaning(before: str, after: str) -> dict:
    """核对清洗前后：原始 sheet 是否未变、空值/重复/日期/图表。"""
    return OT.verify_cleaning(_p(before), _p(after))


@mcp.tool
def verify_docx(output: str, template: str = "", min_content_ratio: float = 0.7,
                max_blanks: int = 4, max_blank_cells: int = -1,
                max_placeholders: int = 0, require_notes: bool = False,
                notes_keyword: str = "", require_pending: bool = False) -> dict:
    """验收 docx：模板表保留率、标题覆盖、标签空白、方括号占位符与填充说明。"""
    return OT.verify_docx(
        template=_p(template) if template else "", output=_p(output), min_content_ratio=min_content_ratio,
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
        template=_p(template) if template else "", output=_p(output), min_slides=min_slides,
        min_chart_pages=min_chart_pages, max_notes_cjk=max_notes_cjk,
        max_blank_placeholders=max_blank_placeholders, max_new_fonts=max_new_fonts,
    )


@mcp.tool
def verify_budget(xlsx_path: str, docx_path: str) -> dict:
    """核对预算分析产物结构与图表。"""
    return OT.verify_budget(_p(xlsx_path), _p(docx_path))


@mcp.tool
def acceptance_check(workspace: str, profile: str = "") -> dict:
    """平台统一验收：检查工作区内的办公交付物，返回 ok/failures/checks/items。

    workspace 传任务给出的工作区绝对路径；profile 可留空，按工作区内容自动选择
    质量档案（审计底稿 / 普通 Word 模板），阈值来自 config/quality_profiles.json。
    交付前调用；ok=false 时只修 failures 中列出的问题，已通过项不要重做。
    """
    from apps.worker import acceptance as AC

    workspace_path = Path(_p(workspace))
    if not workspace_path.is_dir():
        raise ValueError(f"工作区目录不存在：{workspace}")
    name = profile or AC.quality.profile_for_workspace(str(workspace_path))
    return AC.check_workspace(workspace_path, profile=name, use_target=True)


@mcp.tool
def verify_folder(folder: str, baseline_path: str) -> dict:
    """核对文件整理结果：整理前的每个文件都还在（按内容哈希比对），并报告缺失与新增数量。

    baseline_path 是整理前的哈希基线，固定为工作区下的 .agent/folder_baseline.json。
    """
    before = json.loads(Path(_p(baseline_path)).read_text(encoding="utf-8"))
    return OT.verify_folder(before, _p(folder))


@mcp.tool
def to_markdown(path: str, max_chars: int = 20000) -> dict:
    """把 docx/xlsx/pptx/pdf/html/csv/tsv/文本统一转为 Markdown，便于摘要、知识库与跨格式提取。"""
    return OT.to_markdown(_p(path), max_chars=max_chars)


@mcp.tool
def inspect_revisions(path: str) -> dict:
    """检查文档修订与批注：docx 统计 tracked changes（w:ins/w:del）与批注，xlsx 读取单元格批注。"""
    return OT.inspect_revisions(_p(path))


@mcp.tool
def add_docx_comment(path: str, text: str, comment: str, author: str = "Triad",
                     initials: str = "TR", output: str = "") -> dict:
    """在 docx 指定文本处插入批注，用于审计底稿留痕与复核意见标注。"""
    return OT.add_docx_comment(_p(path), text, comment, author=author, initials=initials,
                               output=_p(output) if output else "")


@mcp.tool
def template_contract_diff(template: str, output: str) -> dict:
    """对比模板与产物的结构契约：页面/样式/母版版式/字体/工作表顺序是否一致。"""
    return OT.template_contract_diff(_p(template), _p(output))


@mcp.tool
def verify_receipts(workspace: str) -> dict:
    """校验工作区内所有 apply receipt（*.receipt.json）的产物哈希与路径边界。"""
    return OT.verify_receipts(_p(workspace))


if __name__ == "__main__":
    mcp.run(transport="http", host="127.0.0.1", port=ports.OFFICE_MCP, show_banner=False)
