---
name: xlsx-report
description: 处理 Excel 表格：检查结构、清洗脏数据、生成带 SUMIFS 公式和原生图表的汇总看板、写入单元格，并在交付前校验原始表未被改动、无重复、图表绑定数据区。
---

# Excel 表格分析

任务涉及 `.xlsx/.xlsm` 的清洗、汇总、图表、写入或核对时，按本技能执行。原文件只读，产物另存。

## 先分析表格内容

- 先 `inspect` 确认 `header_row`、合并单元格、每列含义、单位、期间；多级表头先展开再统计。
- 检查合计/小计行是否与明细一致，空值是“未知、未发生还是汇总行”；不同 sheet 的同一指标先统一口径再汇总。
- 结论要能追溯到明细：客户数、订单数、金额分别对应哪个口径，Top N 占比的分母是什么。

## 固定模板工作簿

- 只写输入单元格（模板常用颜色、批注或黄底标记输入区），不覆盖表头、公式、图表数据源和既有样式；模板的输入色/假设色约定沿用。
- 保持合并单元格、冻结窗格、筛选、打印区域；新增 sheet 不打乱原有顺序（任务另有要求除外）。
- openpyxl 保存会丢文本框、形状、切片器：先检查 `xl/drawings`、`xl/slicers`，必要时改 XML 或告知用户。
- 模板已有公式时遵守“公式无缓存值”规则，交付说明中注明需用 Excel 打开重算；新公式必须设置 number_format。

## 步骤

1. 先看结构，确认表头行、列名、空值、重复、日期格式和已有图表：

   ```bash
   python .agent/skills/xlsx-report/sheet_tool.py inspect "inbox/销售明细.xlsx" --json
   ```

   注意 `header_row`：很多导出表第 1 行是合并标题，第 2 行才是表头。

2. 清洗并生成分析表。输出必须是新文件，不能覆盖原文件。**脏数据清洗必须优先使用本工具，不要自己手写清洗脚本**；否则空值、日期和去重口径容易遗漏，交付验收会直接失败：

   ```bash
   python .agent/skills/xlsx-report/sheet_tool.py clean \
     "inbox/销售明细.xlsx" "inbox/销售明细_清洗结果.xlsx" \
     --key-cols "订单号" --date-cols "销售日期" \
     --detail-sheet "清洗后明细" --rules-sheet "清洗规则说明"
   ```

   工具会：
   - 展开合并单元格、跳过标题行、去掉空行；
   - 统一日期为 `yyyy-mm-dd`，数字去掉千分位和货币符号；
   - 按订单号去重，保留字段最完整的一条；
   - 缺失文本填“未知/未知客户/未分配”，数量、单价、销售额可互相反推；
   - 新增“校验标记”和“原始行号”列，不静默改数；
   - 生成“清洗规则说明”；
   - 生成“汇总数据”和“分析看板”：KPI、月度、区域、Top N 全部用 `SUMIFS/COUNTIFS` 公式，3 张原生图表绑定汇总区。

   常用参数：`--top 10`、`--amount-col 销售额`、`--qty-col 数量`、`--price-col 单价`、`--no-summary`。

3. 写结论。用 `write` 往工作簿里写一个结论 sheet，或写入目标空表：

   ```json
   {"sheet": "分析结论", "start": "A1", "rows": [
     ["2025 年度销售分析结论"],
     ["清洗后共 512 条有效记录，销售额 1,236.80 万元。"],
     ["月度峰谷相差约 1.6 倍，8 月最高、2 月最低。"],
     ["Top10 客户贡献 41.0%，客户集中度可控。"]
   ]}
   ```

   ```bash
   python .agent/skills/xlsx-report/sheet_tool.py write "inbox/销售明细_清洗结果.xlsx" conclusion.json
   ```

   抓取网页数据写入目标表时，把 `start` 设为 `A2`，`rows` 放数据行，不要覆盖表头。

4. 交付前校验：

   ```bash
   python .agent/skills/xlsx-report/sheet_tool.py validate "inbox/销售明细_清洗结果.xlsx" \
     --original "inbox/销售明细.xlsx" --original-sheet "销售明细" \
     --detail-sheet "清洗后明细" --rules-sheet "清洗规则说明" \
     --conclusion-sheet "分析结论" --min-conclusion-chars 200 \
     --key-col "订单号" --date-col "销售日期" \
     --required-cols "订单号,客户名称,销售额" --max-date-missing 20 \
     --min-charts 3 --min-formulas 10 --min-rules 6
   ```

   还必须调用 MCP 的 `office_verify_cleaning(before, after)`（MCP 调用名为 `mcp__office__verify_cleaning`）。返回 `ok=false` 时按 `failures / nulls_by_column` 修复后重跑，不能因为 `sheet_tool validate` 通过就跳过。

   校验项：原始工作表逐格未变、明细无重复键、必填列无空值、日期可解析、图表是原生对象且绑定数据区、汇总区有公式、规则和结论齐全。

5. 成品保存到工作区根目录（任务另有指定时以任务为准），不要写到工作区外。

## 注意

- 不要用静态值代替汇总公式；修改明细后图表应能自动更新。
- 图表必须是 Excel 原生图表，不要把截图贴进表格。
- 数据缺失就标记，不要编造；无法反推的数量/单价/金额保留空值并写入“校验标记”。
- 清洗前后行数、去重数、补值数要写进规则说明，保证可复核。

## 公式与文件完整性

- openpyxl/xlsxwriter 写出的公式没有缓存值：`data_only=True`、pandas 和多数预览器会读回 `None`。交付物若要求“打开即见数值”，要么在 Python 里算好写值，要么安装 LibreOffice 后重算（当前机器未装）；不要用静态值冒充公式，也不要期待写公式后自动带出结果。
- 重算通过只证明公式能算，不证明引用正确。先写 2–3 个关键公式核对取数范围，再铺满整表；假设值放独立单元格并被公式引用，不要写进公式字面量（`=B5*(1+$B$6)` 而不是 `=B5*1.05`）；分母要有零值保护。
- 兼容性：优先 `SUMIFS / INDEX / MATCH / IFERROR / SUMPRODUCT`。`XLOOKUP / XMATCH / SORT / FILTER / UNIQUE / SEQUENCE` 在多数重算环境不可用；`TEXTJOIN / IFS / MAXIFS / MINIFS` 要写成 `_xlfn.` 前缀。
- openpyxl 坑：合并单元格只能写左上角；`.xlsm` 需 `keep_vba=True`；表名含空格时跨表引用要加单引号；保存会丢文本框、形状和切片器；每个新公式要单独设 number_format；新建图表设 `roundedCorners=False`、图例和标题 `overlay=False`、坐标轴 `delete=False`。
- 财务模型约定（用户未另行指定时）：蓝字=手工输入/情景假设，黑字=公式，绿字=跨表链接，红字=跨文件链接，黄底=关键假设；百分比存成小数（0.15 显示 15.0%）；负数用括号；单位写在表头。

> 部分经验吸收自 Anthropic document skills（Apache-2.0，github.com/anthropics/skills）。
