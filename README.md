<div align="center">

# 🧭 Triad Harness

**把 DeepAgents / OpenHands / Pi 三套异构 Agent SDK 收敛到同一条执行与评测链路** · 统一事件流 · 检查点恢复 · 产物验收 · 可复现评分

<p>
  <a href="https://github.com/Jiangxi1226/triad-harness/actions/workflows/verify.yml"><img alt="verify" src="https://github.com/Jiangxi1226/triad-harness/actions/workflows/verify.yml/badge.svg"></a>
  <img alt="Python" src="https://img.shields.io/badge/Python-3.13-ffd43b?style=flat-square&logo=python&logoColor=white">
  <img alt="FastAPI" src="https://img.shields.io/badge/FastAPI-0.100+-009688?style=flat-square&logo=fastapi&logoColor=white">
  <img alt="MCP" src="https://img.shields.io/badge/MCP-tool--gateway-6f42c1?style=flat-square">
  <img alt="PostgreSQL" src="https://img.shields.io/badge/PostgreSQL-checkpoint-336791?style=flat-square&logo=postgresql&logoColor=white">
  <img alt="Docker" src="https://img.shields.io/badge/Docker-compose-2496ed?style=flat-square&logo=docker&logoColor=white">
  <img alt="License" src="https://img.shields.io/badge/License-MIT-green?style=flat-square">
</p>

**同一份任务 · 同一套事件 · 同一组工具 · 同一套验收标准**

</div>

---

## 📖 项目简介

一个面向 **Agent 框架选型与优化归因** 的执行与评测 Harness。DeepAgents、OpenHands、Pi 三套 SDK 的执行模型差异很大：DeepAgents 是 LangGraph 图 + 中间件，OpenHands 是事件溯源 + 工作区，Pi 是极简四工具内核。直接对比会出现“任务一样、口径不一样”的问题。

`Triad Harness` 把差异收敛到适配层，向上提供统一的任务、运行、审批、产物和审计事件，让同一场景可以在三个运行时之间切换，前端和评测脚本不需要感知 SDK 差异。

> **为什么做**：框架对比最容易失真——日志格式不同、工具契约不同、验收标准也不同。只有先把执行链路归一化，能力分、耗时和合规率才有可比性。

**三条设计底线**
1. **事件先归一，再做比较**：不直接比较 SDK 原始日志，先映射成统一事件，避免把术语差异当成能力差异；
2. **Mock 优先，离线可复现**：内置确定性 Mock LLM 与企业/办公 MCP，同一用例重复运行结果一致，不需要 API Key；
3. **证据可追溯**：每次运行保留事件、工具调用、产物和错误，评分能回到具体证据，没有证据的项记 0 分。

---

## ✨ 核心特性

### 🧩 三框架运行时

| 运行时 | 接入方式 | 特点 |
|--------|----------|------|
| **DeepAgents** | LangGraph 图 + 中间件 | 子 Agent、检查点、MCP 适配 |
| **OpenHands** | 事件溯源 + 工作区 | 原生 MCP、暂停/恢复、工作区抽象 |
| **Pi** | 四工具内核 | 原生 MCP、Skills、JSON/RPC；兼容 `omp`、`oh-my-pi`、`jamwil` 等变体 |

### 🔄 统一事件流与会话
- 线程安全的追加式事件总线，支持多个 SSE 订阅者
- 事件包含序号、时间、类型、Agent、标题、正文和结构化数据，共 **17 类事件**
- 会话支持创建、流式订阅、历史回放、暂停、恢复、批准、拒绝和状态导出

### 🛠️ 工具与 MCP 网关
内置两类 MCP 服务，全部使用合成数据：

| 服务 | 能力 |
|------|------|
| **企业系统** | 客户查询、工单创建、薪资查询、大结果返回 |
| **办公 QA** | xlsx / docx / pptx 结构检查、清洗前后核对、预算产物核对 |

覆盖工具发现、参数校验、鉴权范围、幂等键、5xx/429/超时故障注入、大结果截断和审计记录。

### 🧪 场景与评测
- **任务闭环**：写计划、实现 todo CLI、自检、子 Agent 补测试、产物复核
- **人工审批**：受保护文件写入前暂停，批准、修改后执行、拒绝、回复后继续
- **办公任务**：销售明细清洗、预算分析、汇报 PPT、文件整理归档
- **企业工具**：通过 MCP 查询客户
- **多轮对话**：会话上下文延续
- **故障与边界**：坏参数、未知工具、空结果、超时、重试、工具循环

验证套件共 **124 个用例**，覆盖三个运行时的能力矩阵、环境边界、故障恢复、非功能指标和工具集成；评测口径与证据字段固定，结果可复现。

### 🔒 运行与安全
- 每次运行建独立 git 快照做检查点、差异和恢复，改动的文件路径逐条校验
- 命令按三档权限隔离，越界和破坏性命令直接拦截
- 自动识别 **10+ 语言** 的测试 / 构建命令
- LangGraph 检查点存到 PostgreSQL，任务重新投递可断点续跑，取消时立即停止

### 📊 产物验收与评分
- 产物先做只读检查，不通过就发回 Agent 继续改（限轮次），能识别“表面完成但产物不达标”
- 能力分按 **70/20/10** 加权，运行分看五个维度，没有证据的项记 0 分
- 多次运行结果做 **2 万次重采样**，给出 95% 置信区间

---

## 🚀 快速开始

### 环境要求
- Python 3.13
- Node.js 22（Pi CLI 与前端探针需要）
- Windows 或 Linux

### 安装依赖

```bash
python -m pip install --upgrade pip
python -m pip install --no-deps -r requirements.lock
```

安装 Pi CLI（可选，跑 Pi 运行时需要）：

```bash
npm i -g @earendil-works/pi-coding-agent@1.7.0
```

### 启动竞技场

```bash
cd agent-arena
python app.py
```

打开 `http://127.0.0.1:8787`，选择运行时和场景，创建会话即可看到三栏事件流、对话和审批收件箱。

`app.py` 会自动拉起 Mock LLM、企业 MCP 和办公 MCP，默认端口：

| 服务 | 端口 |
|------|------|
| Web / API | 8787 |
| Mock LLM | 8799 |
| 办公 MCP | 8801 |
| 企业 HTTP | 8802 |
| 企业 MCP | 8803 |

端口均可通过环境变量覆盖。

### 跑测试

```bash
python tools/verify.py --suite tests --out artifacts/verify
```

或者直接跑 pytest：

```bash
cd agent-arena
python -m pytest -q
```

验证入口会生成证据包，包含测试日志、环境信息和结果摘要；仓库中的 **124 个用例** 在本地 Mock 环境下全部通过。

---

## 📁 目录结构

```text
agent-arena/           统一执行与评测服务
  app.py               FastAPI + SSE + 竞技场页面
  core.py              事件总线、会话、状态
  runtimes.py          DeepAgents / OpenHands 适配器
  pi_runtime.py        Pi 及变体适配器
  scenarios.py         场景脚本与工具调用
  mock_llm.py          确定性 Mock LLM
  corp_system.py       企业系统合成数据与故障注入
  corp_mcp.py          企业 MCP 服务
  office_tools.py      办公产物校验
  office_mcp.py        办公 QA MCP 服务
  static/              竞技场前端
  tests/               124 个验证用例
derivative-arena/      Pi 变体与衍生能力 demo
deploy/                Docker Compose、Dockerfile、K8s 验证 Job
tools/                统一验证、真实模型 smoke、Pi smoke
requirements.lock     固定依赖闭包
```

---

## ⚖️ 设计取舍

| 取舍 | 说明 |
|------|------|
| **事件先归一** | 不直接比较 SDK 原始日志，避免把不同框架的术语差异当成能力差异 |
| **Mock 优先** | 评测默认走确定性 Mock，保证同一用例重复运行结果一致；真实模型只做补充 smoke |
| **工具契约独立** | 企业工具和办公工具通过 MCP 暴露，运行时只依赖协议，不依赖某个 SDK 的私有工具格式 |
| **证据可追溯** | 每次运行保留事件、工具调用、产物和错误信息，评分可以回到具体证据 |

## 🔐 隐私与边界

- 仓库内的企业数据、客户、工单、薪资和办公文件全部为合成测试夹具，不包含真实业务数据
- 真实模型密钥不进入仓库，真实模型 smoke 使用本地环境变量单独开启
- 这是评测与研究向的 Harness，不是生产级多租户平台；没有做组织、计费、配额和完整运维体系
- Pi 的原生审批能力弱于 DeepAgents / OpenHands，审批场景在结果中会标注为不适用
- OpenHands 的 5xx 重试依赖其自身配置，默认 `num_retries=0` 时会直接中止，评测结果会如实体现

## 📄 License

MIT
