---
name: sheetmind
description: SheetMind 式表格多 Agent 反思：Manager 把自然语言目标规划为 BNF 结构化命令，Executor 修改工作簿副本，Reflection 验收失败指纹并自动重试或止损，适合空值填充、去重、空白规范化、数值取整等表格清洗任务。
version: 1.0.0
---

# SheetMind 表格多 Agent 反思

把「表格清洗/整理」拆成 Manager（规划）、Executor（执行）、Reflection（反思）三个角色，
用受限的 BNF 命令而非自由脚本修改工作簿，避免 LLM 直接生成任意 Python 带来的不可控改动。

## 命令语法（BNF）

```
plan     := command (";" command)*
command  := "FILL_NULLS" sheet column strategy
          | "NORMALIZE_WHITESPACE" sheet column
          | "DEDUP" sheet column
          | "ROUND_NUMBERS" sheet column digits
          | "CHECK" sheet column
strategy := zero | mean | mode | forward_fill | text
```

- `sheet`：工作表名；`column`：首行表头列名（支持包含匹配）。
- 规划阶段先用「定位」证据（表名/表头匹配）确定目标，再选择动作；推理与定位解耦。
- 反思阶段：每轮执行后校验目标列（空值、重复键、行数），失败指纹相同或超过重试预算立即止损并上报，不原地空转。

## 使用方式

```bash
# 仅规划
python skills/sheetmind/sheetmind_agent.py plan --input data.xlsx --goal "清洗销售表：金额列空值用均值填充；订单号去重；四舍五入保留2位"

# 执行（输出到副本，不覆盖原件）
python skills/sheetmind/sheetmind_agent.py run --input data.xlsx --output cleaned.xlsx --goal "清洗销售表：金额列空值用均值填充；订单号去重"

# 显式命令
python skills/sheetmind/sheetmind_agent.py run --input data.xlsx --output cleaned.xlsx --plan "FILL_NULLS Sheet1 金额 mean; DEDUP Sheet1 订单号"
```

## 约束

- 只读写工作区内的输入/输出文件；输出默认另存，不修改原始底稿。
- 不做公式求值、不访问外部网络；复杂脚本类清洗请回退到 `xlsx-report` 技能与 `run_skill_script`。
- 返回 JSON 中包含 `ok`、`plan`、`iterations`、`reflection`，验收失败时 `ok=false` 并给出原因。
