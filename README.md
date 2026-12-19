<div align="center">

# 🧭 Triad · 办公 Harness

**会话、上下文、记忆、技能、工具与 MCP、Hook、权限审批、沙箱隔离与评测治理**

<p>
  <a href="https://github.com/Jiangxi1226/triad-harness/actions/workflows/product.yml"><img alt="tests" src="https://github.com/Jiangxi1226/triad-harness/actions/workflows/product.yml/badge.svg"></a>
  <img alt="Python" src="https://img.shields.io/badge/Python-3.12+-ffd43b?style=flat-square&logo=python&logoColor=white">
  <img alt="FastAPI" src="https://img.shields.io/badge/FastAPI-0.165-009688?style=flat-square&logo=fastapi&logoColor=white">
  <img alt="React" src="https://img.shields.io/badge/React-18-61dafb?style=flat-square&logo=react&logoColor=white">
  <img alt="TypeScript" src="https://img.shields.io/badge/TypeScript-5.6-3178c6?style=flat-square&logo=typescript&logoColor=white">
  <img alt="Vite" src="https://img.shields.io/badge/Vite-5-646cff?style=flat-square&logo=vite&logoColor=white">
</p>

<p>
  <img alt="PostgreSQL" src="https://img.shields.io/badge/PostgreSQL-16-4169e1?style=flat-square&logo=postgresql&logoColor=white">
  <img alt="OpenHands" src="https://img.shields.io/badge/Runtime-OpenHands-6b7280?style=flat-square">
  <img alt="MCP" src="https://img.shields.io/badge/Protocol-MCP-7c3aed?style=flat-square">
  <img alt="Docker" src="https://img.shields.io/badge/Deploy-Docker%20Compose-2496ed?style=flat-square&logo=docker&logoColor=white">
  <img alt="License" src="https://img.shields.io/badge/License-MIT-green?style=flat-square">
</p>

**本机或服务器部署 · 控制面与执行面分离 · 能力统一接入治理链路**

</div>

---

## 📖 项目简介

Triad 是一个可以运行在自己电脑或服务器上的办公 Harness，面向办公与审计优化。登录后可以创建对话或定时任务，让智能体读写工作区文件、执行命令、处理办公文档、调用 MCP 工具。执行过程会被完整记录，高风险操作会先进入审批，运行记录、用量和审计都可以事后查看。

底层执行使用 OpenHands，模型通过 OpenAI 或 Anthropic 兼容接口接入，业务数据保存在本机 PostgreSQL，产物和会话文件保存在本地目录或 S3 兼容对象存储。Windows、Linux、WSL 均可用原生进程运行；需要单机部署时也提供了 Docker Compose 配置。

直接把模型接到工具上，往往缺少边界和抓手：提示词约束不稳定，长任务容易跑偏，高风险操作没有审批，出问题后也难以回放。Triad 把上下文、技能、记忆、工具、Hook、权限、沙箱与评测做成可配置、可观测的服务端能力，尽量减少对提示词的依赖。

---

## ✨ 核心特性

### 执行与任务编排

- 控制面和执行面分离，API 负责鉴权、查询和入队，长耗时任务在 Worker 中执行。
- 会话、运行、暂停、取消、事件流和产物归档都在 PostgreSQL 中维护。
- 运行过程保存 Harness 检查点，支持状态查看、差异对比、恢复和事件回放。
- 支持主代理规划、子代理并行处理独立子任务，可配置上下文隔离、并发和超时。
- 支持 cron 定时执行，也可以通过 Webhook 由外部系统触发任务。
- 对话页可在已启用的模型配置之间随时切换，未选择时跟随组织默认模型；配置被停用或删除后自动回退。

### Hook 与权限

- Hook 规则可以在提示词提交、工具调用前后、上下文压缩、运行结束等节点检查、改写或记录。
- 决策结果包括放行、拒绝、转人工审批，以及参数或结果改写、额外上下文注入。
- Policy 按主体、动作、资源和环境给出 `allow / deny / ask`；支持规则管理和在线校验。
- 需要确认的工具调用会进入「待我审批」，可以批准、修改后执行、拒绝或回复后继续。
- 能力令牌可以绑定到具体主体、工具和资源，并带有效期和消费记录。
- 工具调用、审批、Hook 决策和策略变更都会写入审计日志。

### 技能与 MCP

- 技能包按渐进式方式加载：先提供目录描述，再按需读取 `SKILL.md` 和资源，脚本在沙箱中执行。
- 支持技能启停、编辑、导入、版本回滚和 lockfile。
- 内置 `docx-report`、`xlsx-report`、`pptx-report`、`pdf-report`、`office-delivery`、`visual-check` 六个技能包。
- 内置工具、技能脚本、MCP Tool 和子代理都通过 Tool Router 分发，并经过同一套 Hook 与权限检查。
- MCP 网关支持管理多个 MCP Server，兼容 stdio 与 Streamable HTTP，支持 Tools、Resources、Prompts，统一处理鉴权、授权范围、结果截断和调用审计。
- 支持查看工具列表和模拟调用，方便检查参数、权限和返回结果。

### 上下文与记忆

- System Prompt、上下文预算和压缩策略可以在界面中配置并预览。
- 会话支持手动或按预算触发压缩，用于控制上下文窗口占用。
- 长期记忆库维护语义、情节、程序类条目，支持搜索、导出、编辑和遗忘。
- 会话与工作区绑定，文件、产物和上下文统一管理。

### 沙箱与工作区

- dev 档使用 local 进程沙箱，single 档使用 Docker 沙箱。
- 每个会话对应独立 workspace，产物会归档并可在会话「文件」中下载。
- 写操作和高风险操作可由 Policy 判定为 `ask` 或 `deny`，审批通过后才执行。

### 可观测与评估

- 运行分析页展示每次运行的成功率、耗时、成本和失败原因。
- 运行轨迹、工具调用记录、指标和预算数据可查询。
- 提供评测用例管理、采集、执行、回放、人工反馈和回归门禁。
- 用量统计按日、周、月展示 token 与费用趋势，以及各模型的调用排名。
- 模型费用按人民币官方目录价计算：支持按单次请求输入 token 阶梯计价、缓存命中输入折扣（qwen3.7-flash、qwen4-max 按百炼官方规则），未收录模型回退配置单价；模拟测试产生的用量不计入统计。

### 工程实现

- dev 档在 Windows、Linux、WSL 上使用原生进程启动，不依赖 Docker。
- Windows 下启动前会检测端口：如果首选端口被 Hyper-V 或 WSL 开机保留段占用，会切换到相邻可用端口，并同步 PostgreSQL、API、Web、MCP 网关、Worker 和前端代理。
- GitHub Actions 在 Ubuntu 和 Windows 上执行构建、引导启动、单元测试和端到端测试，并验证 single 档 Docker Compose。
- 各服务日志统一写入 `.runtime/logs/`，启动器按顺序检查就绪状态。

---

## 🏗️ 系统架构

```mermaid
flowchart LR
    U[浏览器<br/>React 前端] -->|REST + SSE| API[API 控制面<br/>FastAPI]
    API -->|入队 / 事件落库| DB[(PostgreSQL<br/>业务数据 · 队列 · 事件 · 检查点)]
    DB --> W[Worker 执行面<br/>OpenHands + Hook + 权限 + 沙箱]
    W -->|模型调用| LLM[OpenAI / Anthropic<br/>兼容模型服务]
    W -->|MCP JSON-RPC| MCP[MCP 网关<br/>工具 · 资源 · 权限 · 审计]
    W --> SB[沙箱<br/>local 进程 / Docker]
    MCP --> EXT[外部系统<br/>办公套件 · 数据源 · SaaS]
    W -->|流式事件| DB
    API -->|SSE 订阅| U
```

API 只处理鉴权、查询和任务入队，长耗时任务交给 Worker。PostgreSQL 是唯一状态源，进程重启后会话、运行和审批状态不会丢失。

---

## 🔄 核心流程

1. 在浏览器提交目标后，API 创建会话和运行，并把任务写入 PostgreSQL 队列。
2. Worker 取到任务后装配 Harness：加载 System Prompt、上下文、技能和记忆，读取 Hook 规则与权限策略，然后启动 OpenHands 会话。
3. 智能体在推理和工具调用之间循环。内置工具、技能脚本、MCP Tool 和子代理先统一成 Tool，再经过 Hook 与权限检查。权限由服务端执行，不依赖提示词。
4. 需要人工确认的操作进入审批收件箱，任务暂停等待处理，处理后继续执行。
5. 模型输出、工具调用、审批和状态变化写入 PostgreSQL，前端通过 SSE 实时显示；运行结束后可以回放事件流。
6. 最终产物写入对象存储，在会话「文件」中下载；token 消耗和评测结果写入对应记录，供「用量统计」和「运行分析」使用。

治理链路概览：

| 阶段 | 经过什么 | 说明 |
| --- | --- | --- |
| 接入 | 会话 / 自动化 / Webhook | 鉴权、限流、会话路由，任务入队 PostgreSQL |
| 装配 | Context Builder | 组装 System Prompt、上下文、技能目录、记忆和工具定义，超过预算时触发压缩 |
| 推理 | 模型调用 | 流式解析、结构化输出、错误重试和预算检查 |
| 工具 | Tool Router → Hook → Policy | 统一校验与参数改写，给出 `allow / deny / ask`，必要时进入人工审批 |
| 执行 | 内置工具 / Skill 脚本 / MCP / 子代理 | 沙箱执行、超时与配额控制、取消传播 |
| 回灌 | Observation → 下一轮 | 结果清洗、截断、脱敏后写回上下文；最终回复经过输出校验与记忆写入 |
| 收尾 | 事件、Trace、评测与审计 | 全过程事件落库，支持回放、用量统计和回归评估 |

---

## 🖥️ 功能页面

左侧菜单按四个分组排列：

| 分组 | 页面 | 说明 |
| --- | --- | --- |
| 常用 | 首页 | 最近运行、待处理事项和系统状态概览 |
|  | 对话 | 新建或继续会话，显示回答、思考过程和工具调用，可随时中断 |
|  | 待我审批 | 收集需要人工确认的工具调用，支持批准、修改后执行、拒绝或回复后继续 |
|  | 定时任务 | 按 cron 定时触发，或通过 Webhook 由外部系统触发 |
|  | 用量统计 | 按日、周、月查看 token 与费用趋势，以及各模型调用排名 |
| 安全与权限 | 事件规则 | 管理 Hook，在提示词提交、工具调用前后、上下文压缩、运行结束等节点检查、改写或记录 |
|  | 权限管理 | 配置 Policy，按主体、动作、资源、环境决定放行、拒绝或转人工审批 |
|  | 沙箱环境 | 查看和配置 local 与 Docker 沙箱的可用能力和执行策略 |
|  | 工具与 MCP | 管理内置工具和 MCP Server，启停、测试并查看调用情况 |
| 内容管理 | 技能库 | 管理 `SKILL.md` 技能包，支持启停和编辑 |
|  | 记忆库 | 查看、添加和维护长期记忆条目 |
|  | 上下文配置 | 配置 System Prompt、上下文预算与压缩策略 |
|  | 多代理协作 | 配置子代理如何拆分和并行处理任务 |
| 系统管理 | 运行分析 | 查看运行成功率、耗时、成本和失败原因 |
|  | 系统配置 | 查看和编辑平台配置，管理消息通道与入站触发 |
|  | 操作日志 | 查看和回放审计事件 |
|  | 成员管理 | 配置模型，管理成员账号与角色 |

角色分为管理员、审批人、成员、只读四类。会话、运行、产物、用量和工具调用记录默认按账号隔离，管理员可以切换到「全部成员」查看；审批待办由管理员和审批人共享。

---

## 📦 技术栈

| 层 | 技术 |
| --- | --- |
| 前端 | React 18、TypeScript 5.6、Vite 5、Ant Design 5、TanStack Query、Zustand、ECharts |
| 控制面 | FastAPI、SQLAlchemy 2、Alembic、Pydantic 2 |
| 执行面 | OpenHands、PostgreSQL 队列、SSE 事件流 |
| 工具协议 | MCP（Tools / Resources / Prompts，支持 stdio 与 Streamable HTTP） |
| 模型 | OpenAI / Anthropic 兼容接口，可保存多个模型配置并切换 |
| 存储 | PostgreSQL 16（唯一状态源）；对象存储：本地目录（dev）/ S3 兼容存储（single） |
| 运行方式 | 原生进程（dev，Windows / Linux / WSL）；Docker Compose（single） |
| 持续集成 | GitHub Actions（Ubuntu / Windows 矩阵 + Compose 单机档） |

---

## 🚀 快速开始

### 环境要求

- Python 3.12 以上（推荐 3.13）
- Node.js 22 以上和 npm
- 首次启动需要联网下载依赖和便携版 PostgreSQL；只有 single 档部署需要 Docker
- 任意 OpenAI / Anthropic 兼容的模型接口，在界面中配置后即可对话

### Windows

在仓库根目录打开 PowerShell：

```powershell
.\bootstrap.ps1
```

脚本会创建 `.venv` 并安装依赖、启动用户态 PostgreSQL、执行数据库迁移、写入演示数据，然后依次启动 mcp-gateway、Worker、API 和前端开发服务器。重复执行是安全的。之后日常启动可以直接双击 `start-dev.cmd`，不要以管理员身份运行，PostgreSQL 拒绝在管理员权限下启动。

Windows 每次开机后，Hyper-V 或 WSL 会随机保留一段 TCP 端口，固定端口可能刚好被划进去导致绑定失败。启动器每次启动前都会统一检查端口：首选端口可用就固定使用；被系统保留或占用时切换到相邻可用端口，并写入 `.runtime/ports.json`。PostgreSQL、API、Web、MCP 网关、Worker 和前端代理会使用同一组端口，实际端口可用 `python tools/services.py status` 查看。

可用参数：

- `-Down`：停止服务进程，保留数据库和对象目录
- `-Stop`：连同 PostgreSQL 一起停止
- `-NoWeb`：只启动后端，不启动前端
- `-E2E`：启动后运行端到端测试
- `-Fresh`：删除并重建虚拟环境

如果系统禁止执行本地脚本，改用 `powershell -ExecutionPolicy Bypass -File .\bootstrap.ps1`。

### Linux / WSL

```bash
chmod +x bootstrap.sh
./bootstrap.sh
```

参数与 Windows 相同：`--down`、`--stop`、`--no-web`、`--e2e`、`--fresh`。

### 访问与账号

启动完成后访问：

| 服务 | 地址 |
| --- | --- |
| Web 界面 | http://127.0.0.1:5173 |
| API 文档 | http://127.0.0.1:8000/v1/docs |
| 健康检查 | http://127.0.0.1:8000/v1/readyz |

以上为默认端口；如果首选端口被系统保留或占用，启动器会自动切换，实际地址以 `.runtime/ports.json` 或 `tools/services.py status` 输出为准。

演示账号在首次启动时自动创建，口令均为 `ChangeMe!2026`：

| 账号 | 角色 |
| --- | --- |
| `admin@example.com` | 管理员 |
| `approver@example.com` | 审批人 |
| `member@example.com` | 成员 |
| `viewer@example.com` | 只读 |

首次使用时，用管理员账号登录，在「系统管理 → 成员管理」顶部添加模型配置（协议、接口地址、模型 ID、密钥），设为默认后即可在对话页发起任务。模型密钥加密后保存在本机数据库，模型请求由后端直接发往填写的接口地址。

### 单机档部署

`deploy/` 下提供 Docker Compose 配置：

```bash
cd deploy
cp .env.example .env
# 按需修改口令与 PLATFORM_WORKSPACE_DIR
./compose-up.sh            # 构建并启动
./compose-up.sh --logs     # 查看日志
./compose-up.sh --test     # 在容器内运行端到端测试
./compose-up.sh --down     # 停止并移除容器（保留数据卷）
```

single 档默认由 nginx 同源反代前端和 `/v1` 接口，Web 端口为 8080。

---

## 📡 API 参考

完整接口文档在启动后的 `/v1/docs` 中，可以交互查看和调试。主要分组如下：

| 分组 | 路径前缀 | 说明 |
| --- | --- | --- |
| 认证与成员 | `/v1/auth/*`、`/v1/members` | 登录 / 登出、当前用户、切换租户、成员与角色管理 |
| 会话与运行 | `/v1/sessions`、`/v1/runs` | 创建会话与运行、流式事件、暂停 / 取消、检查点与恢复 |
| 审批 | `/v1/approvals` | 待审批列表与决定（批准 / 修改后执行 / 拒绝 / 回复继续） |
| Harness 配置 | `/v1/harness/*` | Hook、Policy、Skill、MCP、Context、Memory、Sandbox、Swarm 配置与调试 |
| 模型与用量 | `/v1/models`、`/v1/usage`、`/v1/budget` | 模型配置与连通性测试、用量统计、预算查询 |
| 评测与可观测 | `/v1/harness/eval/*`、`/v1/harness/trace`、`/v1/audit` | 评测用例 / 执行 / 回放 / 门禁、运行轨迹、审计日志 |
| 自动化 | `/v1/automations`、`/v1/hooks/automations/{token}` | 定时任务管理与外部 Webhook 触发 |
| 健康检查 | `/v1/healthz`、`/v1/readyz` | 存活与就绪检查（包含数据库与依赖状态） |

---

## 🗂️ 目录结构

```text
.
├── apps/
│   ├── api/                  # FastAPI 控制面：鉴权、会话、运行、审批、模型、自动化和系统管理
│   ├── web/                  # React 前端：办公 Harness 与各配置页面
│   └── worker/               # 执行面：OpenHands 适配、沙箱后端、工具审计、队列任务
├── packages/core/agentplatform/
│   ├── blueprint.py          # Harness 配置核心：Hook、Policy、Skill、Memory、Context、Swarm、Eval
│   ├── harness.py            # 运行期 Harness 装配与事件桥
│   ├── billing.py            # 模型计费规则：阶梯价、缓存命中折扣与费用计算
│   ├── models.py / db.py     # 数据模型、行级安全与账号隔离
│   ├── queue.py / storage.py # PostgreSQL 队列、本地目录与 S3 对象存储
│   ├── migrations/           # Alembic 迁移
│   └── ...
├── agent-arena/              # 执行层公共模块：OpenHands 运行时封装、办公工具与场景定义
├── services/mcp-gateway/     # MCP 网关：工具注册、鉴权、授权范围、结果截断与调用审计
├── skills/                   # 内置技能包（SKILL.md 与资源）
├── config/                   # 质量档案配置
├── tools/                    # 置备、进程管理、端口解析、自检与验收脚本
├── tests/                    # 单元测试（unit）与端到端测试（e2e）
├── deploy/                   # single 档 Docker Compose 配置
├── .github/workflows/        # GitHub Actions：product（双平台 dev + Compose 单机档）
├── bootstrap.ps1 / bootstrap.sh
├── start-dev.cmd
├── requirements.lock / requirements-product.txt
└── .env.example
```

---

## 🧪 开发与测试

常用命令（Windows 下把 `.venv/bin/python` 换成 `.\.venv\Scripts\python.exe`）：

```bash
# 控制面依赖与配置自检
.venv/bin/python -m apps.api check

# 后端单元测试
.venv/bin/python -m pytest tests/unit -q

# 端到端测试（自动启动服务并在结束后清理）
./bootstrap.sh --e2e

# 沙箱自检
.venv/bin/python -m tools.sandbox_check

# 前端类型检查与生产构建
cd apps/web
npm run typecheck
npm run build
```

配置项集中在 `packages/core/agentplatform/config.py` 的 `Settings`，读取 `.env` 和 `.env.<profile>`，默认值见 `.env.example` 与 `deploy/.env.example`。

CI 配置在 `.github/workflows/product.yml`：`dev-ubuntu` 和 `dev-windows` 任务按与本地相同的引导脚本启动并运行单测和端到端测试；`single-ubuntu` 构建并启动 Compose 栈后，在容器内执行端到端测试。

---

## 🛡️ 安全设计与边界

- Hook 与 Policy 决策在服务端生效，不依赖提示词，客户端无法绕过。
- 模型密钥加密后保存在本机数据库，不会下发给模型；会话、运行、产物、用量和工具调用记录默认按账号隔离，管理员可以切换到「全部成员」查看。
- 工具调用、审批结果、策略与 Hook 变更全程记录，可以按时间和对象检索回放。
- 会话文件与产物保存在独立工作区或对象存储中，通过受控接口访问和下载。

几点说明：

- dev 档的沙箱是 local，agent 命令直接以当前系统账号执行且可以联网，不提供隔离保证，只适合本机开发与测试。
- single 档使用 Docker 沙箱；OpenHands 运行时对话目前只在 local 档提供，端到端测试在 single 档会自动跳过这类用例。
- 本地运行时的数据都在 `.runtime/` 下，包括 PostgreSQL 数据、对象存储、工作区和日志；备份或迁移时需要同时保留数据库和对象存储。
- 项目没有内置演示模型或假数据，未配置真实模型时无法发起对话。

---

## 🛣️ Roadmap

- [ ] single 档补齐 OpenHands 运行时对话能力
- [ ] 扩展更多内置办公技能与行业模板
- [ ] 增加评测集版本管理和回归结果可视化面板
- [ ] 增加更细的团队预算、配额与成本告警策略

---

## 🤝 贡献

欢迎提 Issue 或 PR。请保持现有代码风格，提交前尽量跑通单元测试与前端构建，主分支为 `main`。

## 📄 License

本项目基于 [MIT License](LICENSE) 开源，© 2026 Jiangxi1226。

---

<div align="center">

如果这个项目对你有帮助，欢迎点个 Star。

</div>
