---
name: visual-check
description: 检查 PDF/PPTX 的渲染结果、空白页与版式问题；需要时做 OCR 或语音转写。
---

# 视觉校验

当任务要求“检查排版”“确认没有空白页”“看看 PPT 渲染是否正常”，或需要从图片/音频取文字时使用。

## 1. 先做结构校验

- Excel：`skills/xlsx-report/sheet_tool.py validate`
- Word：`skills/docx-report/word_tool.py validate`
- PDF：`skills/pdf-report/pdf_tool.py validate`
- PPT：`skills/pptx-report/template_pptx.py validate`

结构校验通过后再做视觉渲染；不要只凭文件能打开就判断合格。

## 2. 渲染并检查空白页

在运行工作区里执行（技能脚本会被平台注入到 `.agent/skills/visual-check/`）：

```bash
python .agent/skills/visual-check/media.py validate path/to/deck.pptx
python .agent/skills/visual-check/media.py validate path/to/report.pdf
```

返回 JSON 里的 `blank_slides` / `blank_pages` 必须为空；`ok=false` 时回到源文件修正，不要直接交付。

需要逐页图片时：

```bash
python .agent/skills/visual-check/media.py render-pdf report.pdf --out .runtime/render --dpi 110
python .agent/skills/visual-check/media.py render-pptx deck.pptx --out .runtime/render
```

## 3. OCR 与语音转写（可选）

```bash
python .agent/skills/visual-check/media.py ocr scan.png --lang chi_sim+eng
python .agent/skills/visual-check/media.py transcribe meeting.mp3 --model small --language zh
```

这两个命令依赖可选组件（tesseract / pytesseract、faster-whisper 或 openai-whisper）。返回 `available=false` 表示本机未安装，不要把它当成文件损坏；改用结构校验或请用户提供文本。

## 4. 判断标准

- PDF/PPTX 无空白页；关键页的图表、表格和文字都在页面范围内。
- 渲染图和源文件页数一致；导出 PNG 数量与页数一致。
- OCR 结果只作为辅助，关键数字必须回到源 PDF/表格核对。
- 交付前把渲染目录留在 `.runtime/render`，不要放进工作区产物。
