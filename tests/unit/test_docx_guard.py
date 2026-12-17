"""模板 docx 写入守卫：只放行 fill-template，拦截 python-docx 重建。"""

from __future__ import annotations

from agentplatform.docx_guard import BLOCK_MESSAGE, docx_file_violation, docx_write_violation


def test_fill_template_is_allowed() -> None:
    assert docx_write_violation(
        r'python .agent/skills/docx-report/word_tool.py fill-template inbox/Template.v3.docx out.docx fill.json'
    ) is None
    assert docx_write_violation(
        r'& $env:PY ".agent\skills\docx-report\word_tool.py" fill-template "inbox\Template.v3.docx" "out.docx" f.json'
    ) is None


def test_read_only_word_tool_is_allowed() -> None:
    assert docx_write_violation(
        r'python .agent/skills/docx-report/word_tool.py inspect inbox/Template.v3.docx'
    ) is None


def test_replace_text_word_tool_is_allowed() -> None:
    assert docx_write_violation(
        r'python .agent/skills/docx-report/word_tool.py replace-text out.docx replace.json'
    ) is None


def test_inline_python_docx_save_is_blocked() -> None:
    command = r'python -c "from docx import Document; Document(\'t.docx\').save(\'out.docx\')"'
    assert docx_write_violation(command) == BLOCK_MESSAGE


def test_script_python_docx_save_is_blocked(tmp_path) -> None:
    script = tmp_path / "gen_fill.py"
    script.write_text(
        "from docx import Document\ndoc = Document('t.docx')\ndoc.save('out.docx')\n",
        encoding="utf-8",
    )
    assert docx_write_violation("python gen_fill.py out.docx", tmp_path) == BLOCK_MESSAGE


def test_read_only_script_is_allowed(tmp_path) -> None:
    script = tmp_path / "read_only.py"
    script.write_text(
        "from docx import Document\ndoc = Document('t.docx')\nprint(len(doc.paragraphs))\n",
        encoding="utf-8",
    )
    assert docx_write_violation("python read_only.py t.docx", tmp_path) is None


def test_zipfile_rewrite_is_blocked(tmp_path) -> None:
    script = tmp_path / "rewrite.py"
    script.write_text(
        "import zipfile\n"
        "with zipfile.ZipFile('out.docx', 'w') as z:\n"
        "    z.writestr('word/document.xml', '<xml/>')\n",
        encoding="utf-8",
    )
    assert docx_write_violation("python rewrite.py out.docx", tmp_path) == BLOCK_MESSAGE


def test_pdf_metrics_allowed_but_pdf_to_docx_blocked() -> None:
    assert docx_write_violation(
        "python .agent/skills/pdf-report/pdf_tool.py metrics inbox/a.pdf"
    ) is None
    assert docx_write_violation(
        "python .agent/skills/pdf-report/pdf_tool.py to-docx inbox/a.pdf out.docx"
    ) == BLOCK_MESSAGE


def test_copy_to_docx_is_blocked(tmp_path) -> None:
    script = tmp_path / "copy.py"
    script.write_text(
        "import shutil\nshutil.copy('t.docx', 'out.docx')\n",
        encoding="utf-8",
    )
    assert docx_write_violation("python copy.py", tmp_path) == BLOCK_MESSAGE


def test_file_tools_block_docx_writes_but_allow_view() -> None:
    assert docx_file_violation("file_editor", {"command": "view", "path": "out.docx"}) is None
    assert docx_file_violation("file_editor", {"command": "create", "path": "out.docx"}) == BLOCK_MESSAGE
    assert docx_file_violation("write_file", {"file_path": "out.docx"}) == BLOCK_MESSAGE
    assert docx_file_violation("write_file", {"file_path": "fill.json"}) is None
