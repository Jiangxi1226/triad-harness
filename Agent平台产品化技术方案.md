# Triad 技术方案

Triad 是一个自托管、单机可运行、面向办公与审计优化的办公 Harness：在浏览器里完成会话、任务执行、工具接入、权限审批、记忆与技能管理、评测分析等全部工作；执行内核基于 OpenHands，模型走 OpenAI / Anthropic 兼容接口，数据保存在本地 PostgreSQL 与对象存储中。

## 1. 范围

- **控制面**：账号与角色、会话、运行、审批、自动化、模型配置、用量统计、操作日志、Harness 配置（Hook、Policy、Skill、Memory、Context、Swarm、Eval）。
- **执行面**：Worker 运行 OpenHands 智能体，订阅任务、装配 Harness、执行工具与沙箱操作，并把过程事件写入事件流。
- **工具接入**：mcp-gateway 统一接入内置工具、办公工具与企业 MCP 服务，提供服务端鉴权、授权范围、结果截断与调用审计。
- **前端**：React 办公 Harness，覆盖对话、审批、自动化、用量、运行分析与各类配置页面。

## 2. 架构原则

1. **控制面与执行面分离**：API 负责鉴权与查询、任务入队，Worker 负责执行；两者通过 PostgreSQL 队列解耦，长耗时任务不阻塞页面。
2. **PostgreSQL 是唯一状态源**：会话、运行、事件、审批、任务队列、用量与检查点全部落库，进程重启不丢状态。
3. **事件驱动**：模型输出、工具调用、审批与状态变化统一为事件流；流式渲染、审计、回放、成本归因与评测共用同一条事件流。

## 3. 技术栈

| 层 | 选型 |
|---|---|
| 前端 | React 18 · TypeScript · Vite · Ant Design 5 · TanStack Query · Zustand · ECharts |
| 控制面 | FastAPI · SQLAlchemy · Alembic |
| 执行面 | OpenHands · PostgreSQL 队列 · SSE 事件流 |
| 工具协议 | MCP（stdio 与 Streamable HTTP） |
| 模型 | OpenAI / Anthropic 兼容接口，支持多模型配置与切换 |
| 存储 | PostgreSQL · 本地目录（dev）/ S3 兼容对象存储（single） |
| 部署 | 原生进程（Windows / Linux / WSL） · Docker Compose（single） |

## 4. 模块划分

```text
apps/web                  Web 前端（办公 Harness）
apps/api                  控制面：鉴权、会话、运行、审批、模型、自动化、管理
apps/worker               执行面：OpenHands 适配、沙箱后端、工具审计与队列任务
packages/core/agentplatform
  blueprint.py            Harness 配置核心（Hook / Policy / Skill / Memory / Context / Swarm / Eval）
  harness.py              运行期 Harness 装配与事件桥
  models.py / db.py       数据模型、行级安全与租户隔离
  queue.py / storage.py   PostgreSQL 队列、本地目录与 S3 对象存储
  migrations/             Alembic 迁移
services/mcp-gateway      MCP 工具网关
skills/                   内置 SKILL.md 技能包
deploy/                   单机 Docker Compose 部署
tools/                    置备、进程管理、自检与验收脚本
```

一次典型任务：

1. 用户在 Web 端提交目标，API 创建会话与运行并写入队列。
2. Worker 取到任务后装配 Harness（系统提示词、上下文、技能、记忆、Hook 与权限策略），启动 OpenHands 会话。
3. 模型推理与工具调用迭代进行；高风险操作先进入审批收件箱，等待批准、修改后执行、拒绝或回复后继续。
4. 所有过程以事件流写入 PostgreSQL，前端通过 SSE 实时展示；最终产物写入对象存储并在会话文件中可下载。
5. 运行结束后记录用量与评测结果，可在「运行分析」和「操作日志」中回放与查看。

## 5. Harness 能力

| 能力 | 说明 |
|---|---|
| Hook 事件规则 | 在提示词提交、工具调用前后、上下文压缩、运行结束等节点拦截、改写、校验与审计 |
| Policy 权限策略 | 按主体、动作、资源、环境判定放行、拒绝或转人工审批，由服务端代码强制 |
| Skill 技能库 | 以 `SKILL.md` 组织的技能包，按需渐进加载 |
| Memory 记忆库 | 维护可复用的长期记忆条目 |
| Context 上下文配置 | 配置 System Prompt、上下文预算与压缩策略 |
| Swarm 多代理协作 | 配置子代理分工与协作方式 |
| Eval 运行分析 | 查看运行记录、成功率、耗时、成本与失败原因 |

## 6. 安全与隔离

- 本地账号体系与四类角色（管理员、审批人、成员、只读）；数据按账号隔离，审批待办共享。
- 权限策略由服务端代码执行，不依赖提示词约束。
- 沙箱两档：local（dev，无隔离）与 docker（single，容器隔离）；OpenHands 运行时在 local 档可用。
- 模型密钥加密存储；工具调用结果在进入上下文前统一截断与凭据遮蔽。

## 7. 部署形态

- **dev**：`bootstrap.ps1` / `bootstrap.sh` 一键创建虚拟环境、启动便携 PostgreSQL、迁移与写入种子数据，并拉起 mcp-gateway、worker、api、web。
- **single**：`deploy/compose-single.yml` 通过 Docker Compose 运行 PostgreSQL、对象存储、API、Worker、MCP 网关与 nginx 前端，一条命令启动与停止。

更细的设计决策见 [docs/adr](docs/adr)，架构图见 [docs/diagrams](docs/diagrams)。
