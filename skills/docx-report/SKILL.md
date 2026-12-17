---
name: docx-report
description: 生成和修改 Word 报告：按结构化内容生成带标题层级、真表格、页眉页脚和页码的 DOCX，填充模板占位符，并校验字数、章节、表格、页码引用和页数。
---

# Word 报告

任务要输出 `.docx` 报告、摘要、会议纪要、调研报告，或要求“用 Word 模板填内容”时，按本技能执行。

## 生成新报告

先写一个 `report.json`，再用 `build` 生成：

```json
{
  "title": "星河智造股份有限公司 2025 年年度报告摘要",
  "subtitle": "证券代码：000000｜报告期：2025 年度｜编制日期：2026-11-30",
  "header": "星河智造 2025 年报摘要",
  "footer": "数据来源：公司 2025 年年度报告（示例为虚构数据）",
  "page": {"size": "A4", "margins_cm": 2.2},
  "font": {"body": "宋体", "heading": "黑体", "size": 11, "title_size": 22, "line_spacing": 1.5},
  "blocks": [
    {"type": "heading", "level": 1, "text": "一、核心结论"},
    {"type": "paragraph", "text": "2025 年营业收入 187.45 亿元（+12.34%），归母净利润 26.81 亿元（+9.87%）。（第 18 页）"},
    {"type": "bullets", "items": ["智能装备业务收入 96.20 亿元，同比增长 18.40%。（第 22 页）", "海外业务收入 41.36 亿元，同比增长 6.75%。（第 27 页）"]},
    {"type": "heading", "level": 1, "text": "二、营收 / 净利润 / 毛利率三年趋势"},
    {"type": "table", "caption": "表 1 三年主要经营指标",
     "headers": ["指标", "2023 年", "2024 年", "2025 年"],
     "rows": [
       ["营业收入（亿元）", "142.36（第18页）", "165.02（第18页）", "187.45（第18页）"],
       ["归母净利润（亿元）", "20.15（第18页）", "23.76（第18页）", "26.81（第18页）"],
       ["毛利率", "未披露", "未披露", "31.20%（测算，第19页）"]
     ],
     "widths_cm": [4.2, 3.6, 3.6, 4.0]},
    {"type": "heading", "level": 1, "text": "三、主要风险点"},
    {"type": "paragraph", "text": "原材料价格波动：钢材成本占营业成本约 34.5%，价格上行会压缩毛利。（第 31、38 页）"},
    {"type": "note", "text": "注：毛利率为（营业收入−营业支出）/营业收入测算值；公司未直接披露合并口径毛利率。"}
  ]
}
```

```bash
python .agent/skills/docx-report/word_tool.py build "inbox/年报摘要_20260101.docx" report.json
```

可用块：`title`、`subtitle`、`heading`（level 1—3）、`paragraph`、`bullets`、`table`、`note`、`image`（`path`/`width_cm`/`caption`）、`page_break`。`paragraph` 和 `bullets` 里的 `[文字](https://...)` 会写成可点击超链接，适合调研报告的来源。

## 填充模板

### 情况 A：模板带 `{{占位符}}`

模板里用 `{{公司}}`、`{{年份}}` 这类占位符时：

```json
{
  "replace": {"公司": "星河智造", "年份": "2025"},
  "tables": [{"index": 0, "start_row": 1, "rows": [["营业收入", "187.45", "第18页"]]}],
  "blocks": [{"type": "note", "text": "补充说明"}]
}
```

```bash
python .agent/skills/docx-report/word_tool.py fill "inbox/模板.docx" "inbox/成品.docx" fill.json
```

### 情况 B：模板是说明文档 / 方括号占位符（必须用 fill-template）

如果模板里有 “This section should…”“Please provide…”、`[Role]`、`[Project title]` 这类说明或方括号，**不要用 build 重建文档**；用 `fill-template` 打开模板原地填充，才能保留表格、合并单元格、页眉页脚和页面设置：

```json
{
  "replace": {"Role": "项目经理", "Project title": "AEMaCS 生命周期管理"},
  "table_cells": [
    {"table": 2, "row": 1, "col": 1, "value": "待补充"},
    {"table": 5, "label": "注册地址", "value": "待补充", "keep_label": true}
  ],
  "delete_tables": ["This section should be removed"],
  "delete_paragraphs": ["This section should be removed"],
  "append_pending": true,
  "pending_text": "待补充"
}
```

```bash
python .agent/skills/docx-report/word_tool.py fill-template "inbox/模板.docx" "inbox/成品.docx" fill.json
```

输出会报告 `tables_before / tables_after / replaced / table_cells / deleted_tables / pending_added`；`tables_after` 应等于模板表数减去明确删除的说明表。填充后再跑 `python .agent/skills/docx-report/word_tool.py validate` 或 `office_verify_docx`。

JSON 规格里不要写 `\xa0` 这类 `\xNN` 转义（JSON 不允许）；需要非断行空格写 `\u00a0` 或直接写字符。规格文件不存在或 JSON 不合法时，工具会返回一行错误（含行/列），按提示修，不要重复原样重跑。

### 表格内容分析与填充

先用 `python .agent/skills/docx-report/word_tool.py inspect "inbox/模板.docx"` 看 `tables`：每张表的 `index`、行数、列数、表头。**table / row / col 都从 0 开始**。

需要全文或完整表格文本时，用 `python .agent/skills/docx-report/word_tool.py extract "inbox/模板.docx" template.txt`，比逐段 `read_file` 更省调用。

- 键值表（左标签右值）：用 `{"table": n, "label": "注册地址", "value": "待补充", "keep_label": true}`，会写成“注册地址：待补充”，不改标签列；同标签出现多次时只命中第一处，位置不唯一时改用 row/col。
- 矩阵表（行=项目、列=期间/维度）：先用 inspect 的表头对齐列，再用 `{"table": n, "row": r, "col": c, "value": "..."}` 逐格写；不要按视觉猜测列号。
- 合并单元格：同一合并区域在 `row.cells` 里会重复出现，按 row/col 写时确认落点；不要为了填值拆合并。
- 不增删行列、不改表头：只删除明确标注为说明/示例的整表或整段（`delete_tables` / `delete_paragraphs`）。
- 缺失值统一写“待补充”；`append_pending` 只处理“标签：”结尾的空标签段落，表格里的空格子要显式填写。
- 填完核对返回的 `tables_before / tables_after / table_cells / pending_added`，再跑 validate 或 `office_verify_docx`；行列数或表数量变化必须对应明确的删除操作。

```json
{
  "table_cells": [
    {"table": 2, "label": "注册地址", "value": "待补充", "keep_label": true},
    {"table": 5, "row": 1, "col": 3, "value": "2,345.67"},
    {"table": 7, "row": 2, "col": 2, "value": "2026-07-31"}
  ],
  "delete_tables": ["This section should be removed"],
  "append_pending": true,
  "pending_text": "待补充"
}
```

KYC、招标书这类真实业务模板：Summary 表逐行填 Observations 不能留空；Instructions/说明部分保留；除模板明确要求外不改行列。

### 占位符速查

`replace` 覆盖正文、表格、页眉页脚，但读不到 Word 文本框（python-docx 限制，必要时解包 XML 检查）。通用类型与判断规则见 office-delivery 的“固定模板与占位符处理规范”。

- `{{占位符}}` 和 `[方括号]` 都可以用 `replace` 或 `fill-template`；能唯一确定才替换，否则写“待补充”。
- 替换后不要保留原括号；模板自带的示例值、旧年份、旧公司名不是真实数据。
- 交付前确认可解析的占位符残留为 0（模板明确要求保留的除外）。

## 校验

```bash
python .agent/skills/docx-report/word_tool.py validate "inbox/年报摘要_20260101.docx" \
  --min-chars 800 --min-headings 3 --min-tables 1 --min-table-rows 4 \
  --min-citations 6 --required "核心结论,风险" --no-placeholders \
  --max-pages 2 --require-pages
```

调研报告可加 `--min-links 5` 检查来源链接数量。

校验项：字数、章节数、真表格及行数、页码引用数量、必需内容、模板占位符、Word 实际页数（Windows 下用 Word 统计）。

## 注意

- 表格必须是 Word 真表格，不要把表格做成图片或制表符文本。
- 每个数字尽量带来源页码；PDF 页码与 PDF 页序可能相差 1 页，先确认报告页脚口径。
- 公司未披露的数据写“未披露”，不要编造；测算值要注明“测算”。
- 会议纪要的争议点写双方观点，不要替用户下结论；待办必须有责任人、截止时间和前置依赖。
- 成品保存到工作区根目录（任务另有指定时以任务为准），不要写到工作区外。

## 复杂编辑（工具覆盖不到时）

- 优先用 `fill` / `fill-template`。只有修订、批注、域代码、跨文档搬运等 `word_tool.py` 不覆盖的操作才走 OOXML：用 Python `zipfile` 解包（外部 docx 不可信，不要用外部 unzip），只改 `word/document.xml` 等目标部件，再原样打包；不要格式化或重排 XML 的结构。
- 用 python-docx 时不要用 `doc.paragraphs.index(p)` 定位段落：修改后列表会变，容易 `ValueError`；用 `enumerate` 保存下标，或先复制一份段落引用列表。
- Windows 下多行 Python 写成 `.py` 文件再执行；`python -c` 的多行命令在 cmd 下可能退出码 0 但实际没执行完整代码。
- Word 会把一句话拆进多个 `<w:r>`，直接字符串替换经常找不到。先按段落聚合相邻 `<w:t>` 文本再定位，或合并同格式 run 后替换。
- 修订痕迹：插入用 `<w:ins>`、删除用 `<w:del>`，删除的文本元素是 `<w:delText>`；删除整段还要在段落标记的 rPr 里放 `<w:del/>`，否则“接受修订”后会留下空段。
- 批注涉及 comments.xml、commentsExtended.xml 等六个关联部件和正文锚点，平台工具暂不支持；需要批注时明确告知用户用 Word 处理，不要伪造可见批注。
- 改完 XML 必须重新跑 validate / office_verify_docx 并渲染检查；XML 能解析不等于 Word 能正常打开。

## 排版避坑

- 目录（TOC）依赖内置标题样式或大纲级别；自定义样式不设 outline level 不会进目录。
- 表格要同时设置表格列宽与单元格宽度且保持一致；不要用表格画分隔线，用段落边框。
- 列表用编号/项目符号定义，不要插入字面 “•”；分页符放在段落内；图片必须声明类型（png/jpg）。
- 字号层级要拉开（正文 11–12pt、一级标题 16–18pt、报告标题 22pt 左右），不要用小字号硬塞内容。

> 部分经验吸收自 Anthropic document skills（Apache-2.0，github.com/anthropics/skills）。
