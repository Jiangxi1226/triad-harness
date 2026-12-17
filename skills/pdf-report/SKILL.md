---
name: pdf-report
description: 处理 PDF：检查与检索、按页提取、表格抽取、扫描件 OCR、表单读写、页面操作（旋转/删除/重排/裁剪/压缩/水印）、图片导入导出、元数据与书签、加密解密与敏感信息扫描/脱敏、Word 互转与交付校验。
---

# PDF 处理

任务涉及 `.pdf` 的阅读、摘要、数据核对、表格抽取、扫描件、表单、页面整理、加密脱敏或成品 PDF 时，按本技能执行。原 PDF 只读，产物另存；输出路径不能和原文件相同。

## 读取与定位

1. 先看文件结构，确认页数、空白页、是否扫描件、页尺寸：

   ```bash
   python .agent/skills/pdf-report/pdf_tool.py inspect "inbox/年报.pdf" --table-pages 0 --json
   ```

2. 用关键词定位页码。年报里的数字、章节名、风险点都可以搜：

   ```bash
   python .agent/skills/pdf-report/pdf_tool.py search "inbox/年报.pdf" --query "营业收入" --max 20
   python .agent/skills/pdf-report/pdf_tool.py search "inbox/年报.pdf" --query "249,971,732,131.98" --max 10
   ```

   返回 `page` 是 PDF 页序（从 1 开始）。很多年报的页脚印刷页码比 PDF 页序少 1 页，引用前先用正文页脚核对，并在报告里写清口径。

   找营业收入、归母净利润、总资产、归母净资产、经营现金流、净资产收益率、净负债比率等核心指标时，先用 `metrics` 一次检索，返回页码、上下文和候选数字：

   ```bash
   python .agent/skills/pdf-report/pdf_tool.py metrics "inbox/年报.pdf" --max-per-metric 3
   ```

   `metrics` 只给候选命中，不判断期间和口径；引用前仍要核对上下文，必要时用 `search` 精确复核。

3. 按页提取正文，输出带页码的 Markdown 或 JSON：

   ```bash
   python .agent/skills/pdf-report/pdf_tool.py extract "inbox/年报.pdf" \
     --pages 24-27,44-46 --out "inbox/年报_摘录.md" --tables
   ```

4. 列出所有可点击链接（核对来源、检查外链）：

   ```bash
   python .agent/skills/pdf-report/pdf_tool.py links "inbox/年报.pdf"
   ```

## 扫描件 OCR

扫描件 text_chars 很低、extract 正文为空时，用 OCR：

```bash
python .agent/skills/pdf-report/pdf_tool.py ocr "inbox/扫描件.pdf" \
  --out "inbox/扫描件_ocr.md" --pages all --dpi 200
```

- 默认引擎 RapidOCR（中英文，随项目安装）；如需 tesseract，用 `--engine tesseract`（要求系统已装 tesseract）。
- 输出 .md（按页）或 .json；返回 `chars` 和 `empty_pages`，空页多说明扫描质量差或页面确实空白。
- OCR 结果可能有错字和数字空格，关键数字必须回到原图核对；引用时注明“OCR 识别”。
- OCR 只输出文本，不回写文字层；需要可搜索 PDF 时告知用户。

## 表格与页面拆分

```bash
python .agent/skills/pdf-report/pdf_tool.py tables "inbox/年报.pdf" \
  --pages 24-30 --out "inbox/年报_表格.xlsx"

python .agent/skills/pdf-report/pdf_tool.py merge --out "inbox/合并.pdf" "inbox/a.pdf" "inbox/b.pdf"
python .agent/skills/pdf-report/pdf_tool.py split "inbox/年报.pdf" --out "inbox/年报_前10页.pdf" --pages 1-10
python .agent/skills/pdf-report/pdf_tool.py split "inbox/年报.pdf" --out "inbox/单页.pdf" --pages 25 --each --out-dir "inbox/单页"
```

表格抽取可能把跨页表拆开；交付前核对表头、合计行和页码。

## 页面整理

```bash
# 旋转（90/180/270）
python .agent/skills/pdf-report/pdf_tool.py rotate "inbox/a.pdf" "inbox/a_旋转.pdf" --pages all --angle 90
# 删除页
python .agent/skills/pdf-report/pdf_tool.py delete-pages "inbox/a.pdf" "inbox/a_删页.pdf" --pages 2,5-6
# 重排（按新顺序列全部页号）
python .agent/skills/pdf-report/pdf_tool.py reorder "inbox/a.pdf" "inbox/a_重排.pdf" --order 3,1,2,5-7
# 裁剪（单位 pt）
python .agent/skills/pdf-report/pdf_tool.py crop "inbox/a.pdf" "inbox/a_裁剪.pdf" --pages 1 --box 50,50,545,790
# 压缩
python .agent/skills/pdf-report/pdf_tool.py compress "inbox/a.pdf" "inbox/a_压缩.pdf"
# 文字水印（支持中文，可调大小/角度/颜色/透明度）
python .agent/skills/pdf-report/pdf_tool.py watermark "inbox/a.pdf" "inbox/a_水印.pdf" \
  --text "内部资料" --size 48 --angle 35 --color 666666 --opacity 0.15
```

## 图片

```bash
# 页面渲染成图片（视觉检查、配图）
python .agent/skills/pdf-report/pdf_tool.py to-images "inbox/a.pdf" --out-dir "inbox/页面图" --pages 1-3 --dpi 150
# 图片合成 PDF
python .agent/skills/pdf-report/pdf_tool.py from-images "inbox/合并.pdf" "inbox/1.png" "inbox/2.jpg"
# 抽取 PDF 内嵌图片（跳过短边小于 min-px 的图标）
python .agent/skills/pdf-report/pdf_tool.py extract-images "inbox/a.pdf" --out-dir "inbox/原图" --min-px 100
```

## 表单

```bash
# 查看字段（名称、类型、当前值、可选状态、只读/必填）
python .agent/skills/pdf-report/pdf_tool.py forms list "inbox/申请表.pdf"

# 按 JSON 填写；--flatten 把值压平进页面内容（适合定稿）
python .agent/skills/pdf-report/pdf_tool.py forms fill "inbox/申请表.pdf" "inbox/申请表_已填.pdf" \
  --data "inbox/表单数据.json" --flatten
```

`表单数据.json` 的键用 `forms list` 返回的字段名；复选框用 `true/false`，单选/下拉用状态名。填写后重新 `forms list` 或打开渲染核对。无 AcroForm 的扫描表单不能直接填，需要先 OCR/手工定位后走“文字层 + 水印/注释”方案或告知用户。

填写规范：
- 能唯一确定才填；文本域没有信息时按模板要求写“待补充”或留空，并在填充说明中列出。
- 复选框、单选、下拉按字段语义和 `states` 选择，不要凭字段名猜。
- 定稿交付再加 `--flatten`；填写后必须用 `forms list` 复核字段值确实写入。

## 加密、权限与脱敏

```bash
# 查看是否加密、打开密码是否正确、允许哪些操作
python .agent/skills/pdf-report/pdf_tool.py security info "inbox/a.pdf"
python .agent/skills/pdf-report/pdf_tool.py security info "inbox/a.pdf" --password "******"

# 解密 / 加密（AES-256；--allow 控制 print,copy,modify,annotate）
python .agent/skills/pdf-report/pdf_tool.py security decrypt "inbox/加密.pdf" "inbox/解密.pdf" --password "******"
python .agent/skills/pdf-report/pdf_tool.py security encrypt "inbox/a.pdf" "inbox/a_加密.pdf" \
  --user-password "123456" --owner-password "owner" --algorithm AES-256 --allow print

# 扫描敏感信息（身份证/手机号/银行卡/邮箱，可追加 --pattern 正则）
python .agent/skills/pdf-report/pdf_tool.py security scan "inbox/合同.pdf"
python .agent/skills/pdf-report/pdf_tool.py security scan "inbox/合同.pdf" --pattern "项目代号[A-Z0-9]+"

# 真脱敏：按文本命中删除底层内容并涂黑（不是盖图）
python .agent/skills/pdf-report/pdf_tool.py security redact "inbox/合同.pdf" "inbox/合同_脱敏.pdf" \
  --terms "110101199001011234,张三" --pages all --overlay "[已脱敏]"
```

- `redact` 依赖文字层；扫描件要先 OCR，但 OCR 结果不能直接用于按文本脱敏（没有文字层无法精确命中），这种情况按坐标/人工处理并说明。
- 脱敏后必须重新提取文本确认目标已消失；只涂黑不删除底层文本不算脱敏。

## 元数据与书签

```bash
python .agent/skills/pdf-report/pdf_tool.py meta get "inbox/a.pdf"
python .agent/skills/pdf-report/pdf_tool.py meta set "inbox/a.pdf" "inbox/a_元数据.pdf" \
  --title "2025 年报摘要" --author "星河智造" --subject "年度报告" --keywords "年报,财务"

python .agent/skills/pdf-report/pdf_tool.py toc get "inbox/a.pdf"
python .agent/skills/pdf-report/pdf_tool.py toc set "inbox/a.pdf" "inbox/a_书签.pdf" --data "inbox/toc.json"
```

`toc.json` 格式：`[[1, "第一章", 1], [2, "1.1 小节", 2]]`，层级从 1 开始且不能跳级。

## 生成与转换

需要交付 PDF 时，先用 `docx-report` 技能生成 Word（标题、真表格、页码、来源链接都在 Word 里做好），再转 PDF：

```bash
python .agent/skills/pdf-report/pdf_tool.py from-docx "inbox/市场格局报告.docx" "inbox/市场格局报告.pdf"
```

只有用户明确要可编辑 Word 时才做 PDF→Word（需要本机 Word，属于重排转换）：

```bash
python .agent/skills/pdf-report/pdf_tool.py to-docx "inbox/资料.pdf" "inbox/资料.docx"
```

转换后必须检查页数、表格与公式，提示用户“复杂版式可能失真，需人工复核”。

## 校验

```bash
python .agent/skills/pdf-report/pdf_tool.py validate "inbox/市场格局报告.pdf" \
  --min-pages 3 --max-pages 5 --min-chars 1500 \
  --max-blank-pages 0 --required "核心结论,来源" --max-size-mb 20 --min-links 5
```

校验项：页数范围、可提取文字量、空白页、必需内容、可点击来源链接数量、文件大小。

## 注意

- 扫描件没有文字层时，`extract` 会得到空文本；用 `ocr` 并注明识别来源，不要凭空补内容。
- 引用页码必须来自 `search` / `extract` 的真实结果，不要按目录猜页码。
- 加密 PDF 的读取、拆分、转图等命令都支持 `--password`；密码错误会返回明确错误。
- 所有写操作都不会覆盖原文件；`forms fill` 未加 `--flatten` 时值仍可编辑，定稿交付用 `--flatten`。
- 成品保存到工作区根目录（任务另有指定时以任务为准），不要写到工作区外。
- OCR（RapidOCR）随项目 Python 环境安装，本地沙箱可用；docker 沙箱镜像如未装依赖，`ocr` 会明确报错。
