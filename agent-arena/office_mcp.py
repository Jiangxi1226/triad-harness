"""办公 QA MCP 服务：结构校验与清洗结果核对。"""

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
def verify_budget(xlsx_path: str, docx_path: str) -> dict:
    """核对预算分析产物结构与图表。"""
    return OT.verify_budget(xlsx_path, docx_path)


if __name__ == "__main__":
    mcp.run(transport="http", host="127.0.0.1", port=ports.OFFICE_MCP, show_banner=False)
