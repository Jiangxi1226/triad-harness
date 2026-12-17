<p align="center">
  <img src="apps/web/public/logo.svg" width="72" alt="Triad" />
</p>

<h1 align="center">Triad</h1>

Triad 是一个可以放在自己电脑或服务器上运行的 Agent 工作台（Agent Harness）。在浏览器里登录后，你可以新建对话或定时任务，让智能体读写工作区文件、执行命令、处理办公文档、调用 MCP 工具；执行过程会完整记录下来，高风险操作会先停下来进入审批，运行记录、用量与审计都能之后回看。

底层执行使用 OpenHands，模型通过 OpenAI 或 Anthropic 兼容接口接入，业务数据保存在本机 PostgreSQL，产物与会话文件保存在本地目录或 S3 兼容对象存储。Windows、Linux、WSL 都可以用原生进程运行；需要单机部署时也提供了一套 Docker Compose 配置。

## 功能

界面左侧菜单按四个分组排列：

| 分组 | 页面 | 说明 |
| --- | --- | --- |
| 常用 | 首页 | 最近运行、待处理事项和系统状态概览 |
|  | 对话 | 新建或继续会话，实时显示回答、思考过程和工具调用，可随时中断 |
|  | 待我审批 | 收集需要人工确认的工具调用，支持批准、修改后执行、拒绝或回复后继续 |
|  | 定时任务 | 按 cron 定时触发，或通过 Webhook 由外部系统触发任务 |
|  | 用量统计 | 按日、周、月查看 token 与费用趋势，以及各模型的调用排名 |
| 安全与权限 | 事件规则 | 管理 Hook，在提示词提交、工具调用前后、上下文压缩、运行结束等节点检查、改写或记录 |
|  | 权限管理 | 配置 Policy，按主体、动作、资源、环境决定放行、拒绝或转人工审批 |
|  | 沙箱环境 | 查看和配置 local 与 Docker 沙箱的可用能力和执行策略 |
|  | 工具与 MCP | 管理内置工具和 MCP Server，启停、测试并查看调用情况 |
| 内容管理 | 技能库 | 管理 `SKILL.md` 技能包，按需渐进加载，支持启停和编辑 |
|  | 记忆库 | 查看、添加和维护长期记忆条目 |
|  | 上下文配置 | 配置 System Prompt、上下文预算与压缩策略 |
|  | 多代理协作 | 配置子代理如何拆分和并行处理任务 |
| 系统管理 | 运行分析 | 查看每次运行的成功率、耗时、成本和失败原因 |
|  | 系统配置 | 查看和编辑平台配置，管理消息通道与入站触发 |
|  | 操作日志 | 查看和回放审计事件 |
|  | 成员管理 | 配置模型，管理成员账号与角色 |

成员角色分为管理员、审批人、成员、只读四类。会话、运行、产物、用量和工具调用记录默认按账号隔离，管理员可以切换到「全部成员」查看；审批待办由管理员和审批人共享。

## 一次任务是怎么执行的

1. 在浏览器提交目标后，API 创建会话与运行，并把任务写入 PostgreSQL 队列。
2. Worker 取到任务，先装配 Harness：加载 System Prompt、上下文、技能、记忆，读取 Hook 规则和权限策略，然后启动 OpenHands 会话。
3. 智能体在推理和工具调用之间循环。所有能力（内置工具、技能脚本、MCP Tool、子代理）先收敛成统一 Tool，再依次经过 Hook 和权限决策。权限由服务端代码执行，不依赖提示词约束。
4. 需要人工确认的操作会进入审批收件箱；等待期间任务暂停，处理完成后继续执行。
5. 模型输出、工具调用、审批和状态变化都作为事件写入 PostgreSQL，前端通过 SSE 实时展示；运行结束后可以回放整条事件流。
6. 最终产物写入对象存储，在会话的「文件」里可以下载；token 消耗和评测结果写入对应记录，供「用量统计」和「运行分析」使用。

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

控制面和执行面分开运行，API 只负责鉴权、查询和入队，长耗时任务全部在 Worker 里执行。PostgreSQL 是唯一状态源，进程重启不会丢会话、运行和审批状态。

## 技术栈

| 层次 | 选型 |
| --- | --- |
| 前端 | React 18、TypeScript、Vite、Ant Design 5、TanStack Query、Zustand、ECharts |
| 控制面 | FastAPI、SQLAlchemy、Alembic |
| 执行面 | OpenHands、PostgreSQL 队列、SSE 事件流 |
| 工具协议 | MCP（Tools / Resources / Prompts，支持 stdio 与 Streamable HTTP） |
| 模型 | OpenAI / Anthropic 兼容接口，可保存多个模型配置并切换 |
| 存储 | PostgreSQL（唯一状态源）；对象存储：本地目录（dev）/ S3 兼容存储（single） |
| 运行方式 | 原生进程（dev，Windows / Linux / WSL）；Docker Compose（single） |

## 快速开始

运行前需要准备：

- Python 3.12 以上（推荐 3.13）
- Node.js 22 以上和 npm
- 首次启动时需要联网下载依赖和便携版 PostgreSQL；只有 single 档部署才需要 Docker

### Windows

在仓库根目录打开 PowerShell：

```powershell
.\bootstrap.ps1
```

脚本会创建 `.venv` 并安装依赖、启动用户态 PostgreSQL、执行数据库迁移、写入演示数据，然后依次启动 mcp-gateway、Worker、API 和前端开发服务器。重复执行是安全的。之后日常启动可以直接双击 `start-dev.cmd`（不要以管理员身份运行，PostgreSQL 拒绝在管理员权限下启动）。

Windows 每次开机后，Hyper-V / WSL 会随机保留一段 TCP 端口，固定端口可能刚好被划进去而绑定失败。启动器每次启动前都会统一探测端口：首选端口可用就固定使用；被系统保留或占用时自动切换到相邻可用端口，并写入 `.runtime/ports.json`，PostgreSQL、API、Web、MCP 网关、Worker 与前端代理会同步使用同一组端口。实际端口可用 `python tools/services.py status` 查看。

可用参数：

- `-Down`：停止服务进程，保留数据库与对象目录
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

以上为默认端口；若首选端口被系统保留或占用，启动器会自动切换，实际地址以 `.runtime/ports.json` 或 `tools/services.py status` 输出的端口为准。

演示账号在首次启动时自动创建，口令均为 `ChangeMe!2026`：

| 账号 | 角色 |
| --- | --- |
| `admin@example.com` | 管理员 |
| `approver@example.com` | 审批人 |
| `member@example.com` | 成员 |
| `viewer@example.com` | 只读 |

首次使用时，用管理员账号登录，在「系统管理 → 成员管理」顶部添加一个模型配置（协议、接口地址、模型 ID、密钥），设为默认后就能在对话页发起任务。模型密钥加密后保存在本机数据库，模型请求由后端直接发往你填写的接口地址。

### 单机档部署

`deploy/` 下提供了 Docker Compose 配置：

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

## 项目结构

```text
.
├── apps/
│   ├── api/                  # FastAPI 控制面：鉴权、会话、运行、审批、模型、自动化和系统管理
│   ├── web/                  # React 前端：工作台与各 Harness 配置页面
│   └── worker/               # 执行面：OpenHands 适配、沙箱后端、工具审计、队列任务
├── packages/core/agentplatform/
│   ├── blueprint.py          # Harness 配置核心：Hook、Policy、Skill、Memory、Context、Swarm、Eval
│   ├── harness.py            # 运行期 Harness 装配与事件桥
│   ├── models.py / db.py     # 数据模型、行级安全与账号隔离
│   ├── queue.py / storage.py # PostgreSQL 队列、本地目录与 S3 对象存储
│   ├── migrations/           # Alembic 迁移
│   └── ...
├── agent-arena/              # 执行层公共模块：OpenHands 运行时封装、办公工具与场景定义
├── services/mcp-gateway/     # MCP 网关：工具注册、鉴权、授权范围、结果截断与调用审计
├── skills/                   # 内置技能包（SKILL.md 与资源）
├── config/                   # 质量档案配置
├── tools/                    # 置备、进程管理、端口解析、自检与验收脚本
├── tests/                    # 单元测试与端到端测试
├── deploy/                   # single 档 Docker Compose 配置
├── bootstrap.ps1 / bootstrap.sh
├── start-dev.cmd
├── requirements.lock / requirements-product.txt
└── .env.example
```

## 开发与测试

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

## 几点说明

- dev 档的沙箱是 local，agent 命令直接以当前系统账号执行且可以联网，不提供隔离保证，只适合本机开发与测试。
- single 档使用 Docker 沙箱；OpenHands 运行时对话目前只在 local 档提供，端到端测试在 single 档会自动跳过这类用例。
- 本地运行时的数据都在 `.runtime/` 下，包括 PostgreSQL 数据、对象存储、工作区与日志；备份或迁移时需要同时保留数据库和对象存储。
- 项目没有内置的演示模型或假数据，未配置真实模型时无法发起对话。

## License

[MIT](LICENSE) © 2026 Jiangxi1226
